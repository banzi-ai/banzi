import json
import mimetypes
import re
import secrets
import shutil
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socketserver import ThreadingMixIn
from urllib.parse import quote, unquote, urlsplit
from textwrap import dedent

import settings
import dialogs
import sidebar
from bridge import Bridge
from login import DesktopLogin
from messages import Dispatcher, file_ok, ticket
from native import Rejected, Unknown, key, session_member
from settings import language, project_links, is_guest_enabled, tr
from team import BASE, MANAGEMENT, Team, allowed, ensure, group_record, sender_name, teammate_name


# Tabs opened before a desktop upgrade still hold the old avatar URLs.
# Keep only the original 64 names, in desktop ID order. These are lookup
# keys only. The file served must still be in the current avatar catalog.
_OLD_AVATAR_NAMES = """
horse-n01 ox-n02 horse-n03 ox-n04 horse-n05 ox-n06 horse-n07 horse-n08
ox-n09 horse-n10 ox-n11 horse-n12 ox-n13 horse-n14 horse-n15 ox-n16
horse-n17 ox-n18 ox-n19 horse-n20 horse-n21 ox-n22 ox-n23 ox-n24
ox-n25 horse-n26 ox-n27 ox-n28 ox-n29 ox-n30 horse-n31 horse-n32
horse-n33 horse-n34 horse-n35 ox-n36 ox-n37 ox-n38 horse-n39 ox-n40
horse-n41 ox-n42 horse-n43 ox-n44 horse-n45 ox-n46 horse-n47 horse-n48
horse-n49 ox-n50 horse-n51 ox-bay ox-black ox-blue ox-detective ox-gold
ox-milk ox-pink horse-bay horse-black horse-blue horse-gold horse-milk horse-pink
""".split()
_DESKTOP_AVATAR_ALIASES = {
    f"avatars/{name}.png": "avatars/" + settings.DESKTOP_AVATARS[f"{i:02}"] + ".png"
    for i, name in enumerate(_OLD_AVATAR_NAMES, 1)
}


def _skill_text(path):
    # Only read regular files in the registered skill directory.
    try:
        if not path.is_file() or path.resolve() != path or path.stat().st_nlink != 1:
            return ""
        with path.open(encoding="utf-8-sig") as stream:
            return stream.read(16384)
    except (OSError, UnicodeError, RuntimeError):
        return ""


def _display_fields(text, section=""):
    """Only the plain, quoted and block scalars used by Codex display fields."""
    if section:
        block = re.search(rf"(?m)^{section}:[ \t]*\n((?:[ \t]+[^\n]*\n?)+)", text)
        if not block:
            return {}
        text = dedent(block[1])
    fields = {}
    for match in re.finditer(
        r"(?m)^(display[-_]name|short[-_]description|display[-_]description|description):[ \t]*(.*)$",
        text,
    ):
        value = match[2].strip()
        if re.fullmatch(r"[|>][-+]?", value):
            lines = re.match(r"\n((?:[ \t]+[^\n]*\n?)+)", text[match.end():])
            value = dedent(lines[1]).strip() if lines else ""
        elif value.startswith('"'):
            try:
                value, _ = json.JSONDecoder().raw_decode(value)
            except ValueError:
                continue
        elif value.startswith("'"):
            quoted = re.fullmatch(r"'((?:[^']|'')*)'(?:\s+#.*)?", value)
            if not quoted:
                continue
            value = quoted[1].replace("''", "'")
        else:
            value = re.split(r"\s+#", value, 1)[0]
        fields[match[1].replace("-", "_")] = " ".join(value.split())
    return fields


def skill_hint(path):
    """Return literal Chinese display text only, never instructions or inferred copy."""
    text = _skill_text(path)
    header = re.match(r"\A---[ \t]*\n(.*?)\n---[ \t]*(?:\n|$)", text, re.S)
    if not header:
        return ""
    ui = _display_fields(_skill_text(path.parent / "agents/openai.yaml"), "interface")
    meta = _display_fields(header[1], "metadata")
    fields = _display_fields(header[1])
    title = re.match(
        r"(?:#[ \t]+([^\n]+)|\*\*名称[：:][ \t]*(.+?)\*\*)",
        text[header.end():].lstrip(),
    )
    heading = (title[1] or title[2]).strip() if title else ""

    def chinese(*values):
        return next((v for v in values if v and re.search(r"[\u3400-\u9fff]", v)), "")

    parts = re.split(r"\s+·\s+", heading)
    if len(parts) == 2 and any(not chinese(part) for part in parts):
        heading = chinese(*parts)
    name = chinese(
        ui.get("display_name"), meta.get("display_name"), fields.get("display_name"), heading
    )
    description = chinese(
        ui.get("short_description"), meta.get("short_description"),
        meta.get("display_description"), fields.get("short_description"),
        fields.get("description"),
    )
    if description:
        # A bilingual description can contain a separate English sentence.
        first, _, rest = description.partition("。 ")
        if rest and chinese(first) and not chinese(rest):
            description = first + "。"
    return "\n".join(dict.fromkeys(v for v in (name, description) if v))


def owner_chat_key(mid, chat):
    if not chat.get("thread") or not chat.get("cid"):
        return ""
    return key("owner-history", mid, chat["cid"], chat["thread"])


_ACTIVITY_STATES = {
    "已提交": "running", "插话": "running", "排队": "queued", "提交中": "queued",
    "核实中": "checking", "交付中": "delivering", "完成": "done", "飞书已接受": "done",
    "明确失败": "failed", "附件无法访问": "failed", "回执不明": "checking", "已停止": "stopped",
}
_THREAD_ID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")


def activity(team, dispatcher, t):
    """Read the existing routing index. Never resume a writer or load a transcript."""
    rows = {mid: dict(id=mid, name=m["name"], role=m["role"], avatar=m["avatar"], items=[])
            for mid, m in t["members"].items()
            if isinstance(m, dict) and m.get("id") == mid and m.get("ready") and not m.get("retired")
            and all(field in m for field in ("name", "role", "avatar"))}
    active, last = {}, {}
    with team.s.lock:
        # Replacements move to the end of this ordered index. Read just the
        # outstanding jobs and the last terminal record per current member.
        for k, route in reversed(dispatcher._index_jobs().items()):
            cid, tid, _, _, status, _ = route
            chat = t["chats"].get(cid)
            if not chat or cid in t["revoked"] or status not in _ACTIVITY_STATES:
                continue
            mid = chat["member"]
            live = status in dispatcher.IN_FLIGHT
            if mid not in rows or (not live and (mid in last or mid in active)):
                continue
            job = team.s.get(k)
            if (not job or not chat.get("thread")
                    or job.get("baseThread", tid) != chat["thread"]):
                continue
            writer = job.get("executionThread") or tid
            at = job.get("created")
            item = dict(state=_ACTIVITY_STATES[status],
                        source={"飞书": "feishu", "web": "web", "协作": "help"}.get(job.get("via"), "other"),
                        at=int(at) if isinstance(at, (int, float)) and 0 < at < 1e11 else 0,
                        thread=writer if isinstance(writer, str) and _THREAD_ID.fullmatch(writer) else "")
            if not live:
                last[mid] = item
                continue
            transport = job.get("transport") or {}
            if status in ("已提交", "插话") and transport.get("phase") in ("running", "waiting", "retrying"):
                item.update(phase=transport["phase"], retries=transport["retries"],
                            progressAt=transport["at"])
            if job.get("mediaBytes"):
                item["mediaBytes"] = job["mediaBytes"]
            if job.get("summaryReason") and not job.get("summaryPreparing"):
                item["summary"] = True
            # Steering a working thread is not a second running conversation.
            # Unassigned collaborations have no thread yet and remain distinct.
            running = active.setdefault(mid, {})
            old = running.setdefault(item["thread"] or k, item)
            old["at"] = min(old["at"], item["at"])
            if item["state"] == "running" or old["state"] == "queued":
                old.update(state=item["state"], source=item["source"])
            if item.get("progressAt", 0) > old.get("progressAt", 0):
                old.update({k: item[k] for k in ("phase", "retries", "progressAt")})
            if item.get("mediaBytes"):
                old["mediaBytes"] = item["mediaBytes"]
            if item.get("summary"):
                old["summary"] = True
    for mid, row in rows.items():
        if mid in active:
            row["items"] = sorted(active[mid].values(), key=lambda i: i["at"])
        elif mid in last:
            row["items"] = [last[mid]]
    return dict(now=int(time.time()), rows=list(rows.values()))


class App:
    def __init__(self, team, port):
        self.t = team
        self.port = port
        self.demo = getattr(team, "demo", False)
        # Management remains limited to the original launcher.
        self.desktop = settings.desktop() and not self.demo
        self.roles = ("owner", "management") if self.desktop else ("owner",)
        self.d = Dispatcher(team)
        self.f = team.bridge(team, self.d) if self.demo else Bridge(team, self.d)
        self.login = team.demo_login if self.demo else DesktopLogin()
        for k in self.roles:
            if not team.s.get("token:" + k):
                team.s.put("token:" + k, secrets.token_urlsafe(40))

    def role(self, token):
        for k in self.roles:
            if (
                token
                and token.isascii()
                and secrets.compare_digest(self.t.s.get("token:" + k), token)
            ):
                return k
        return None

    def upload(self, x, r, n):
        ensure(x.get("conversation", "") == "", "班友和群聊的会话仅供查看")
        c = dialogs.select(self.t, self.owner(x["mid"]), x.get("dialog", ""))
        name = Path(x["name"]).name
        ensure(
            name not in (".", "..", "")
            and name == x["name"]
            and not re.search(r"[:/\\\x00-\x1f]", name)
            and n > 0,
            "文件名或内容不可用",
        )
        home = Path(c["cwd"]) / "附件"
        p = home / ticket() / name
        ensure(p.resolve() == p)
        p.parent.mkdir()
        ensure(
            p.parent.resolve() == p.parent
            and not name.endswith((" ", "."))
            and not Path(name).is_reserved()
        )
        ensure(
            shutil.disk_usage(home).free >= n,
            tr("附件存储空间不足。", "Not enough free space for this file."),
        )
        with p.open("xb") as f:
            try:
                while n:
                    block = r.read(min(n, 1024 * 512))
                    ensure(block, "上传中断")
                    f.write(block)
                    n -= len(block)
                f.flush()
            except Exception:
                f.close()
                p.unlink(missing_ok=True)
                raise
        return {"file": p.relative_to(home).as_posix()}

    def owner(self, mid):
        t = self.t.get()
        m = self.t.member(t, mid)
        ensure(m.get("ready"), "成员创建尚未完成")
        c = t["chats"]["owner:" + mid]
        ensure(
            c.get("uid", "owner") == "owner" and c.get("member", mid) == mid
            and c.get("cid", "owner:" + mid) == "owner:" + mid and not c.get("group")
        )
        return c

    def conversations(self, t, mid):
        # List identity labels only. An opaque selector is scoped to one member
        # and one immutable thread, even for archived or re-created chats.
        m = self.t.member(t, mid)
        ensure(m.get("ready"), "成员创建尚未完成")
        owner = t["chats"]["owner:" + mid]
        ensure(owner["uid"] == "owner" and owner["member"] == mid and not owner.get("group"))
        rows = {"": (owner, dict(key="", name="班长", mine=True, state="",
                                  ownerChatKey=owner_chat_key(mid, owner)))}
        for saved, c in [
            *t["chats"].items(),
            *((None, c) for c in t.get("archived", [])),
        ]:
            uid = c.get("uid", "")
            if c.get("member") != mid or uid == "owner" or not c.get("thread"):
                continue
            if (
                not re.fullmatch("[0-9a-f]{64}", uid)
                or c.get("cid") != uid + ":" + mid
                or saved not in (None, c["cid"])
                or not c.get("project")
                or Path(c["cwd"]) != self.t.root / "项目" / uid / mid
            ):
                continue
            # A helper may share a group's workspace identity but is not the
            # recipient of that group's messages. Only show the original bot.
            group = c.get("group") is True
            if group or t.get("people", {}).get(uid, {}).get("group"):
                record = group_record(t, uid)
                if not group or not record or record["member"] != mid:
                    continue
            ident = key("owner-history", mid, c["cid"], c["thread"])
            if ident in rows:
                continue
            alias = t.get("viewNames", {}).get(uid, "")
            name = teammate_name(t, uid)
            state = (
                "已归档"
                if saved is None
                else "已停止分享"
                if saved in t["revoked"]
                else ""
            )
            rows[ident] = (
                c,
                dict(key=ident, name=name, alias=alias, mine=False, state=state, group=group),
            )
        return rows

    def summary_users(self, t):
        # Group by the verified conversation owner, never by a display name.
        # The shared owner workspace cannot distinguish multiple bound identities.
        owners = set(t["owners"])
        owner_name = (
            sender_name(self.t.s.get("owner-name:" + next(iter(owners))))
            if len(owners) == 1
            else ""
        )
        labels = {"owner": owner_name + "（班长）" if owner_name else "班长"}
        for c in t["chats"].values():
            uid = c["uid"]
            if uid in labels:
                continue
            if not re.fullmatch("[0-9a-f]{64}", uid) or uid not in t["people"]:
                continue
            if c.get("group") or t["people"][uid].get("group"):
                if c.get("group") is not True or not group_record(t, uid):
                    continue
            labels[uid] = teammate_name(t, uid)
        users = {}
        counts = {}
        for label in labels.values():
            counts[label] = counts.get(label, 0) + 1
        seen = {}
        for uid, label in labels.items():
            seen[label] = seen.get(label, 0) + 1
            if counts[label] > 1:
                label += " · " + str(seen[label])
            users[uid] = dict(key=key("summary-user", uid), name=label)
            if uid != "owner" and t["people"][uid].get("group"):
                users[uid]["group"] = True
            if uid != "owner" and t.get("viewNames", {}).get(uid):
                users[uid]["custom"] = True
        return users

    def handle(self, role, act, x):
        team = self.t
        s = team.s
        if act == "login":
            ensure(
                isinstance(x.get("digits"), str)
                and re.fullmatch(r"[0-9]{6}", x["digits"])
            )
            ensure(
                self.login.approve(self.port, x["digits"].encode()), "未确认本机登录"
            )
            return dict(token=s.get("token:owner"))
        if act == "check":
            return dict(
                version=settings.VERSION,
                liveUpdates=getattr(self.d, "units", None) is not None,
                role=role,
                language=language(),
                links=project_links(),
                demo=self.demo,
                desktop=self.desktop,
            )
        ensure(role in self.roles, "请先登录")
        preference = (
            getattr(self, "update_preference", None)
            if role == "owner" and not self.demo else None
        )
        if act == "auto-update":
            ensure(preference is not None and not preference.locked)
            ensure(set(x) == {"enabled"} and type(x["enabled"]) is bool)
            return dict(autoUpdate=preference.set(x["enabled"]))
        return self._handle_action(role, act, x, preference)

    def _handle_action(self, role, act, x, preference):
        import horse_plans

        team = self.t
        t = team.get()
        mid = x.get("mid", "")
        if act == "activity":
            ensure(role == "owner" and not self.demo and not x)
            return activity(team, self.d, t)
        if act in ("room-settings", "room-check", "room-grants"):
            from bridge import room_settings
            fields = {"mid", "ownerChatKey"}
            if act == "room-grants":
                fields.update(("revision", "enabled"))
            ensure(role == "owner" and not self.demo and set(x) == fields)
            with team.lock:
                ensure(x["ownerChatKey"] == owner_chat_key(mid, self.owner(mid)))
                if act != "room-check":
                    return room_settings(self.f, mid, act, x)
            return room_settings(self.f, mid, act, x)
        if act == "autonomy":
            ensure(role == "owner" and not self.demo and set(x) == {"enabled","mid","ownerChatKey"})
            with team.lock:
                c = self.owner(mid)
                ensure(x["ownerChatKey"] == owner_chat_key(mid, c))
                return dict(autonomy=horse_plans.toggle(team, c, x["enabled"]))
        if act == "members":
            rows = []
            catalog = team.available_skills()
            # Keep paths server-side when looking up a bound entry. A different
            # installation with the same slug may have entirely different text.
            hints = {path: skill_hint(Path(path)) for path in catalog}
            if self.desktop:
                for name in MANAGEMENT:
                    path = BASE / "skills" / name / "SKILL.md"
                    hints[str(path)] = skill_hint(path)
            for m in t["members"].values():
                if m.get("retired") or not m.get("ready"):
                    continue
                m = session_member(m)
                c = self.owner(m["id"])
                info = self.f.info(m["id"])
                if role != "owner":
                    # Only the owner sees QR codes and identity confirmations.
                    info = {k: info[k] for k in ("bound", "state") if k in info}
                if self.demo:
                    permissions = "仅使用演示数据。"
                elif self.desktop:
                    permissions = m.get(
                        "environment",
                        "沿用班长的 Codex 工作环境，每位班友使用独立的工作环境。",
                    )
                else:
                    permissions = "使用社区版独立的 Codex 工作区。"
                # Existing installations manage these as actual Skill
                # bindings. Only a new team receives them as built-ins.
                management = (
                    list(MANAGEMENT) if m["id"] == "deputy" and not self.desktop else []
                )
                rows.append(
                    dict(
                        {
                            k: m[k]
                            for k in [
                                "id",
                                "name",
                                "role",
                                "kind",
                                "avatar",
                                "model",
                                "effort",
                                "duty",
                            ]
                        },
                        business=list(m["business"]),
                        businessHints={
                            slug: hints[path]
                            for slug, path in m["business"].items()
                            if hints.get(path)
                        },
                        management=management,
                        feishu=info,
                        **({"ownerChatKey": owner_chat_key(m["id"], c)}
                           if role == "owner" else {}),
                        **({"autonomy": horse_plans.info(team,c)}
                           if role == "owner" and not self.demo and horse_plans.binding(t,c) else {}),
                        cwd="Demo / " + m["name"] if self.demo else c["cwd"],
                        permissions=permissions,
                    )
                )
            return dict(
                rows=rows,
                avatars=team.avatars,
                role=role,
                models=team.model_options(),
                guests=is_guest_enabled() and not self.demo,
                skills=catalog,
                skillHints={slug: hints[path] for path, slug in catalog.items() if hints[path]},
                **({"autoUpdate": preference.info()} if preference else {}),
                links=project_links(),
                language=language(),
                demo=self.demo,
                desktop=self.desktop,
            )
        if act == "summary":
            args = (mid, x.get("day", ""), x.get("kind", ""))
            paging = {}
            if "page" in x or "pageSize" in x:
                page, size = x.get("page", 1), x.get("pageSize", 40)
                ensure(type(page) is int and type(size) is int and 1 <= size <= 100)
                paging = dict(page=page, page_size=size)

            def results(**filters):
                data = team.summary(*args, **filters, **paging)
                return data if paging else dict(items=data)

            user = x.get("user", "")
            if role != "owner":
                ensure(user == "", "仅班长可按委托人筛选")
                return results()
            users = self.summary_users(t)
            ensure(
                isinstance(user, str)
                and (not user or any(p["key"] == user for p in users.values())),
                "委托人已变更，请刷新",
            )
            for member, binding in t["apps"].items():
                if not t["members"][member].get("retired"):
                    self.f.request_names(member, binding)
            return dict(users=list(users.values()), **results(users=users, user=user))
        if self.demo:
            ensure(
                act not in ("bind", "confirm", "disconnect", "external", "cancel"),
                tr(
                    "演示模式不连接外部账号",
                    "External accounts are disabled in demo mode.",
                ),
            )
        if act == "edit":
            team.edit(mid, x)
            return {}
        if act in ("local", "external", "unbind"):
            team.bind(mid, act, x["skill"])
            return {}
        if act == "maintain":
            ensure(self.desktop and role == "management")
            from operations import maintain

            return maintain(self, x)
        ensure(role == "owner", "该操作仅限班长本人")
        if act in ("referral-preview", "referral-read", "referral-export"):
            import referral
            return referral.handle(self, role, act, x)
        if act == "new-dialog":
            ensure(x.get("conversation", "") == "", "班友和群聊的会话仅供查看")
            c = dialogs.create(team, self.owner(mid))
            return dict(key=c["dialog"], title="")
        if act == "hire":
            skills = x.get("skills", [])
            ensure(
                isinstance(skills, list)
                and all(isinstance(slug, str) for slug in skills)
                and len(set(skills)) == len(skills),
                tr("请重新选择可用的业务 Skill。", "Select currently available business skills."),
            )
            if "referralData" in x or "referralReview" in x:
                import referral
                ensure(not x.get("conversation"))
                result = referral.hire_from_package(team,x,skills)
            else:
                result = team.hire(x, skills=skills)
            if self.demo:
                self.f.link(result)
            return dict(mid=result)
        if act == "conversations":
            rows = self.conversations(t, mid)
            if len(rows) > 1:
                self.f.request_names(mid, t["apps"].get(mid))
            # The current picker only needs people and groups. Keep the full
            # response for older tabs that still have a thread selected.
            if x.get("includeDialogs") is False:
                return dict(items=[row for _, row in rows.values()])
            for base, row in rows.values():
                if row.get("group"):
                    continue
                local = (getattr(team, "local_sidebar", None)
                         if row.get("mine") and not self.demo and not self.desktop else None)
                row["dialogs"] = self.d.dialogs.listing(base, local=local)
            return dict(items=[row for _, row in rows.values()])
        selection = x.get("conversation", "")
        if act == "view-name":
            name = x.get("name")
            ensure(
                isinstance(name, str)
                and len(name.strip()) <= 32
                and not re.search(r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]", name),
                "请填写不超过 32 个字的备注",
            )
            with team.lock:
                latest = team.get()
                ensure(isinstance(selection, str) and selection, "请先选择班友或群聊")
                found = self.conversations(latest, mid).get(selection)
                ensure(found and not found[1]["mine"], "会话不存在或已变更")
                uid = found[0]["uid"]
                names = latest.setdefault("viewNames", {})
                if name.strip():
                    names[uid] = name.strip()
                else:
                    names.pop(uid, None)
                team.save(latest)
                if getattr(team, "local_sidebar", None):
                    team.local_sidebar.wake.set()
            if self.desktop and not team.mockapi:
                # Do not hold up incoming messages during a desktop RPC.
                from sidebar import repair_saved_labels

                linked = [cid for cid, c in latest["chats"].items() if c["uid"] == uid]
                try:
                    missing = repair_saved_labels(team, linked)
                    if missing:
                        team.sidebar(missing)
                except Exception:
                    team.s.put("sidebar:pending", True)
            return {}
        def history(chat, owner_view=False):
            if "pageSize" not in x:
                return dict(items=self.d.history(chat, owner_view=True) if owner_view else self.d.history(chat))
            size = x["pageSize"]
            before, known = x.get("before", ""), x.get("known", "")
            ensure(type(size) is int and 1 <= size <= 100)
            ensure(all(isinstance(v, str) and len(v) <= 512 for v in (before, known)))
            ensure(not (before and known))
            page = self.d.history_page(
                chat, owner_view=owner_view, page_size=size, before=before, known=known
            )
            if not owner_view and role == "owner":
                return dict(page, ownerChatKey=owner_chat_key(mid, self.owner(mid)))
            return page

        if act == "history" and selection != "":
            ensure(
                isinstance(selection, str) and re.fullmatch("[a-f0-9]{64}", selection),
                "会话不存在或已变更",
            )
            found = self.conversations(t, mid).get(selection)
            ensure(found, "会话不存在或已变更")
            chat, info = found
            ensure(
                not info["mine"] and Path(chat["cwd"]).resolve() == Path(chat["cwd"])
            )
            if info.get("group"):
                ensure(x.get("dialog", "") == "", "会话不存在或已变更")
                return history(chat, owner_view=True)
            return history(dialogs.select(team, chat, x.get("dialog", "")), owner_view=True)
        ensure(selection == "", "班友和群聊的会话仅供查看")
        c = dialogs.select(team, self.owner(mid), x.get("dialog", ""))
        if act == "history":
            return history(c)
        if act == "post":
            return dict(status=self.d.accept(c, x["id"], x["text"], x["files"]))
        if act == "bind":
            self.f.start_pair(mid)
        elif act == "confirm":
            self.f.confirm(mid, x["token"], role)
        elif act == "cancel":
            self.f.cancel(mid)
        elif act == "disconnect":
            self.f.unbind(mid)
        else:
            raise Rejected("未知请求")
        return {}


WEB_PROTOCOL = 1
STATIC_FILES = {
    "/": "index.html",
    "/ui.js": "ui.js",
    "/i18n.js": "i18n.js",
    "/style.css": "style.css",
    "/banzi.png": "banzi.png",
    "/chat_format.js": "chat_format.js",
}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, n, data, kind="application/json", filename=None):
        if kind == "application/json" and not filename:
            data = json.dumps(data, ensure_ascii=False).encode("utf8")
        self.send_response(n)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Type", kind)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; frame-ancestors 'none'; img-src 'self' data:; object-src 'none'; base-uri 'none'",
        )
        if filename:
            self.send_header(
                "Content-Disposition", "attachment; filename*=UTF-8''" + quote(filename)
            )
        self.send_header(
            "Content-Length",
            str(data.stat().st_size if isinstance(data, Path) else len(data)),
        )
        self.end_headers()
        if isinstance(data, Path):
            with data.open("rb") as f:
                shutil.copyfileobj(f, self.wfile)
        else:
            self.wfile.write(data)

    def handle_call(self, write):
        host = "127.0.0.1:" + str(self.server.server_port)
        ensure(self.headers.get_all("Host") == [host])
        route = urlsplit(self.path).path
        app = self.server.app
        if not write:
            path = STATIC_FILES.get(route)
            if route.startswith("/avatars/"):
                path = route[1:]
                if app.desktop:
                    path = _DESKTOP_AVATAR_ALIASES.get(path, path)
                ensure(path in {a["file"] for a in app.t.avatars})
            ensure(path)
            assets = getattr(self.server, "assets", None)
            f = allowed(BASE, path) if assets is None else assets[path]
            self.reply(
                200,
                f,
                "text/javascript; charset=utf-8"
                if path.endswith(".js")
                else mimetypes.guess_type(path)[0] or "application/octet-stream",
            )
            return
        ensure(
            self.headers.get_all("Origin") == ["http://" + host]
            and not self.headers.get("Transfer-Encoding")
            and self.headers.get("Sec-Fetch-Site", "same-origin") == "same-origin"
        )
        role = app.role(self.headers.get("X-Banzi", ""))
        ensure(len(self.headers.get_all("Content-Length", [])) == 1)
        n = int(self.headers["Content-Length"])
        ensure(n >= 0)
        ensure(
            route == "/upload" or n <= 2 * 1024 * 1024,
            tr("请求过大", "Request too large."),
        )
        if route == "/upload":
            ensure(role == "owner" and not self.headers.get("X-Conversation"))
            ensure(
                not getattr(app.t, "demo", False),
                tr("演示模式不接收真实文件", "Demo mode does not accept real files."),
            )
            result = app.upload(
                dict(
                    mid=self.headers.get("X-Member", ""),
                    dialog=self.headers.get("X-Dialog", ""),
                    name=unquote(self.headers.get("X-Name", "")),
                ),
                self.rfile,
                n,
            )
        else:
            ensure(
                self.headers.get_content_type() == "application/json"
                and route.startswith("/api/")
            )
            x = json.loads(self.rfile.read(n))
            ensure(isinstance(x, dict))
            if route == "/api/file":
                ensure(role == "owner" and x.get("conversation", "") == "")
                chat = dialogs.select(app.t, app.owner(x["mid"]), x.get("dialog", ""))
                f = file_ok(chat, x["bucket"], x["file"])
                self.reply(200, f, "application/octet-stream", f.name)
                return
            result = app.handle(role, route[5:], x)
        self.reply(200, result)

    def safe(self, write):
        gate = getattr(self.server.app, "update_gate", None)
        if gate and not gate.enter():
            self.close_connection = True
            self.reply(503, dict(error=tr("正在更新，请稍后重试。", "Updating. Please retry shortly.")))
            return
        try:
            self.handle_call(write)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except (Unknown, Rejected) as e:
            self.reply(403, dict(error=str(e)))
        except Exception:
            self.reply(400, dict(error="操作未完成，请核对文件、连接及配置。"))
        finally:
            if gate:
                gate.leave()

    def do_POST(self):
        self.safe(True)

    def do_GET(self):
        self.safe(False)


class _WebUnit(ThreadingMixIn):
    """Per-release handler and resources. The listener owns the socket."""

    daemon_threads = True
    block_on_close = False

    def __init__(self, http, module, base):
        self.server_port = http.server_port
        self.handle_error = http.handle_error
        self.shutdown_request = http.shutdown_request
        self.handler = module.Handler
        # Use the candidate's HTTP methods, but do not construct a second
        # dispatcher, bridge, login or set of credentials. Keep later changes
        # to the shared gate and preferences visible to all request views.
        self.app = object.__new__(module.App)
        self.app.__dict__ = vars(http.app)
        # A slow request may still be reading headers when the updater retires
        # the files of a previous release. Pin bytes before exposing the unit.
        paths = set(module.STATIC_FILES.values())
        paths.update(item["file"] for item in self.app.t.avatars)
        self.assets = {path: allowed(base, path).read_bytes() for path in paths}

    def finish_request(self, request, client_address):
        self.handler(request, client_address, self)


def web_unit(http, module, base):
    """Build a candidate from a verified release without changing admission."""
    ensure(module.WEB_PROTOCOL == WEB_PROTOCOL)
    ensure(issubclass(module.Handler, BaseHTTPRequestHandler))
    ensure(
        all(
            callable(getattr(module.App, method, None))
            for method in ("handle", "upload", "owner", "role")
        )
    )
    ensure(STATIC_FILES.keys() <= module.STATIC_FILES.keys())
    ensure(base.is_absolute() and base.resolve(strict=True) == base and base.is_dir())
    return _WebUnit(http, module, base)


class _WebServer(ThreadingHTTPServer):
    units = None

    def process_request(self, request, client_address):
        # Capture exactly one generation before starting the request thread.
        # A subsequent switch can neither replay it nor change its implementation.
        units = self.units
        web = getattr(units.current, "web", None) if units is not None else None
        if web is None:
            return super().process_request(request, client_address)
        return web.process_request(request, client_address)


def listen(team, port=None):
    if port is None:
        port = settings.runtime_port()
    http = _WebServer(("127.0.0.1", port), Handler)
    try:
        http.app = App(team, http.server_port)
    except Exception:
        http.server_close()
        raise
    return http


def main():
    ensure(
        settings.desktop(),
        tr("新安装请使用 launch.py。", "Run launch.py for a new installation."),
    )
    import space_service
    import horse_plans
    from extensions import refresh_guest_connectors, start_recovery
    from updater import Preference, private

    team = Team(BASE / "工作区")
    try:
        ensure(team.get()["members"], "尚未初始化")
        team.verify_workspace(team.get())
        with listen(team, settings.DESKTOP_PORT) as http:
            refresh_guest_connectors(team)
            team.refresh_collaboration()
            server = http.app
            # The installed desktop uses its existing deployment controller.
            # Never start a second launcher on this workspace.
            try:
                server.update_preference = Preference(private(team.root / ".private" / "updates"))
            except (OSError, RuntimeError):
                server.update_preference = None
            import live_units
            import local_units

            stop = threading.Event()
            units = live_units.attach(http)
            updates = local_units.start(units, stop) if units else None
            for func in (server.d.service, server.f.listener, team.watch_records):
                threading.Thread(target=func, daemon=True).start()
            watcher = threading.Thread(
                target=sidebar.watch_owner, args=(team, stop), daemon=True
            )
            watcher.start()
            recovery = start_recovery(team, stop)
            on_demand = threading.Thread(
                target=space_service.serve, args=(team, stop), daemon=True
            )
            on_demand.start()
            progress = threading.Thread(target=horse_plans.serve, args=(server.d, stop), daemon=True)
            progress.start()
            try:
                http.serve_forever()
            finally:
                stop.set()
                # Stop taking requests and finish the in-flight guard before
                # its shared store is closed, even if a probe is still running.
                on_demand.join()
                progress.join()
                if updates:
                    updates.join()
                watcher.join(timeout=3)
                if recovery is not None:
                    recovery.join(timeout=3)
                for pipe in list(server.f.pipes.values()):
                    pipe.close()
    finally:
        team.api.close()
        for api in team.visitors.values():
            api.close()
        team.s.db.close()


if __name__ == "__main__":
    main()
