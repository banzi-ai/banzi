"""Conversation selection inside an existing user/member binding.

The original chat is always key "". A child changes only the Codex thread,
never the identity, workspace, granted tools, Feishu destination or Ego space.
"""

import re
import time
import uuid
from collections import Counter

import banzi_inference
from native import key, Rejected, Unknown
from settings import tr
from team import ensure


def _slot(base):
    return "dialogs:" + key(base["cid"], base["thread"])


def _data(team, base):
    return team.s.get(
        _slot(base), {"": dict(thread=base["thread"], title="", updated=0)}
    )


def _chat(base, ident, entry):
    return dict(base, dialog=ident, thread=entry["thread"]) if ident else base


def all_chats(team, base):
    return [_chat(base, k, e) for k, e in _data(team, base).items()]


def select(team, base, ident):
    if ident == "":
        return base
    ensure(
        isinstance(ident, str)
        and re.fullmatch("[0-9a-f]{32}", ident)
        and not base.get("dialog"),
        "对话不存在或已变更",
    )
    entry = _data(team, base).get(ident)
    ensure(entry and entry["thread"] != base["thread"], "对话不存在或已变更")
    return _chat(base, ident, entry)


def matches(team, base, c):
    if not base:
        return False
    try:
        return select(team, base, c.get("dialog", "")) == c
    except Rejected:
        return False


def _title(text):
    if banzi_inference.redact(text) != text or re.search(
        r"(?i)https?://|[\\/@]|密钥|密码|令牌|token|password|secret|[0-9]{8}|[\w-]{24}",
        text,
        re.ASCII,
    ):
        return ""
    line = re.sub(
        r"^(请|麻烦|帮我|请帮我|帮忙|麻烦你|麻烦帮我|帮我查一下|查一下|查下|查查|看看|分析一下)+",
        "",
        text.strip().split("\n")[0],
    )
    return re.sub(r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]", "", line).strip(
        "。， ！？?!,."
    )[:24]


def delivery_hint(c):
    return "[Banzi dialog] " + tr(
        "本对话文件只放在交付/{0}/ 下，回传写“交付文件：{0}/文件名”。",
        "Save outputs only under 交付/{0}/ and use “Output file: {0}/filename”.",
    ).format(c["dialog"])


def _name(m, ident, title):
    return m["name"] + " · " + (title or tr("新对话", "New chat")) + " · " + ident[:5]


def codex_name(team, member, c):
    if not c.get("dialog"):
        return member["name"]
    base = team.get()["chats"][c["cid"]]
    entry = _data(team, base)[c["dialog"]]
    return _name(member, c["dialog"], entry["nativeTitle"])


def named(team, member, c):
    return dict(member, name=codex_name(team, member, c)) if c.get("dialog") else member


def _titles(data):
    result = {}
    counts = Counter()
    seen = set()
    for ident, entry in data.items():
        label = entry["title"] or (
            tr("新对话", "New chat") if ident else tr("原对话", "Original chat")
        )
        value = label
        while value in seen:
            counts[label] += 1
            value = f"{label} ({counts[label]+1})"
        seen.add(value)
        result[ident] = value
    return result


def create(team, base, title="", *, request=None):
    """Create and verify a fresh thread. Lost responses never start a second one."""
    ensure(not base.get("dialog"))
    with team.lock:
        t = team.get()
        ensure(t["chats"].get(base["cid"]) == base and base["cid"] not in t["revoked"])
        m = team.member(t, base["member"])
        ensure(m.get("ready") and base.get("thread"))
        team.check_path(base)
        ident = uuid.uuid4().hex
        if request:
            slot = "dialog-create:" + key(_slot(base), request)
            prev = team.s.get(slot)
            if prev:
                ensure(prev in _data(team, base), "新对话尚未核实，请查看已有对话")
                return select(team, base, prev)
            team.s.put(slot, ident)
        api = team.client(base)
    # No team/store lock during an RPC. Check again before saving.
    display = _name(m, ident, title)
    target = dict(base, dialog=ident)
    target.pop("thread")
    tid = api.create(dict(m, name=display), target)
    ensure(isinstance(tid, str) and tid and tid != base["thread"])
    target["thread"] = tid
    row = api.read(target, False)
    ensure(row["id"] == tid and row.get("name") == display and not row.get("turns"))
    with team.lock:
        t = team.get()
        ensure(
            t["chats"].get(base["cid"]) == base
            and base["cid"] not in t["revoked"]
            and team.member(t, base["member"]) == m
        )
        data = _data(team, base)
        ensure(not any(e["thread"] == tid for e in data.values()))
        data[ident] = dict(
            thread=tid, title=title, updated=time.time(), nativeTitle=title
        )
        team.s.put(_slot(base), data)
        if base.get("uid") == "owner" and getattr(team, "local_sidebar", None):
            team.local_sidebar.wake.set()
    return target


NEW = re.compile(
    r"^(?:请|麻烦|帮我|请帮我)?(?:另开|新开|新建|再开|另外开|重新开)(?:一?个|一?段)?(?:新的?)?(?:对话|会话|聊天)|^(?:/new\b|(?:start |open )?(?:a )?new (?:chat|conversation)\b)",
    re.I,
)
SWITCH = re.compile(
    r"^(?:请|帮我)?(?:切回|切换到|回到|切到|switch to |go back to )(.+?)[。！!]*$", re.I
)
LIST = re.compile(
    r"^(?:(?:查看|看看|列出|显示)?(?:我|我们)?(?:最近|现在|当前)?(?:有)?(?:哪些|所有|历史|全部)?(?:会话|对话)(?:列表|有哪些)?|list (?:chats|conversations))[？?。！!]*$",
    re.I,
)
# Explicit references or corrections are strong evidence of continuity.
FOLLOW = re.compile(
    r"^(?:[0-9]{1,3}[。.!！]?|好的?|收到|行|可以|继续|不用了?|确认|取消|暂停|停|是的?|对|不对|yes|no|ok|stop|continue)[。！! ]*$|^(?:刚才|刚刚|前面|上面|还是|改成|我说的|我的意思|前一|再加上|补充|更正|先别|别发|不要|接着|继续|你说的|那就|把这个|把那个|重来|重试|再试|actually\b|change that\b)",
    re.I,
)
WRITE = re.compile(
    r"发布|下单|付款|转账|充值|删除|移除|撤回|发给|发送|上传|提交|覆盖|改价|调价|预约|投放设置|改预算|解绑|取消|停掉|\b(?:publish|send|delete|pay|charge|upload|cancel|replace|submit)\b",
    re.I,
)
KEY = re.compile(r"^om_[\w-]{1,128}$")

# Only strip links for routing. The original, including the link, goes to Codex.
URL = re.compile(
    r"https?://[^\s，。！？、；<>]+?(?=另外这(?:是|个是|份是)|[\s，。！？、；<>]|$)",
    re.I,
)
SEPARATE = re.compile(
    r"^(?:另(?:外)?(?:一件事|一个项目|一个问题|一个话题)|换个话题|"
    r"(?:another|separate|different|new) (?:project|topic|request|question))"
    r"[\s,，.。:：!！-]+(.{3,})$",
    re.I | re.S,
)
BRIEF = re.compile(
    r"^(?:另外|还有|另有)[，,\s]*(?:这(?:个|份|里)?是|这里有)\s*"
    r"(?P<subject>[^，。！？、,：:\s]{2,40}?)的(?P<material>[\u4e00-\u9fff]{2,8})"
    r"[\s，。,:：]+(?P<request>.+)$",
    re.S,
)
DEPENDENT = re.compile(
    r"刚才|上面|前面|之前|上一|前一个|原来|原稿|补充|纠正|更正|改成|改一下|"
    r"这个项目|那个项目|同一个|同一份|上次|别做|暂停|先别|不要|"
    r"完了[吗没]|好了[吗没]|怎么样了|进度如何|到哪了|"
    r"\b(?:previous|earlier|instead|correction|stop)\b",
    re.I,
)


def _documents(text):
    # Ignore share tracking, but keep query parameters that identify the resource.
    result = []
    for url in URL.findall(text)[:4]:
        path, _, query = url.rstrip(".,;!?").split("#", 1)[0].partition("?")
        params = [
            p for p in query.split("&") if p and not p.startswith(("from=", "utm_"))
        ]
        result.append(key(path, *params))
    return result


def _new_topic(text):
    """Strong local evidence, independent of classifier availability or turn timing."""
    body = URL.sub(" ", text).strip(" \t\r\n，。,:：")
    if DEPENDENT.search(body) or WRITE.search(body):
        return ""
    change = SEPARATE.match(body)
    if change and not (
        FOLLOW.search(change[1]) or re.match(r"^(?:这个|那个|它)", change[1])
    ):
        return _title(change[1])
    brief = BRIEF.match(body)
    if brief and re.search(
        r"做|制作|写|生成|完成|整理|分析|核对|检查|设计|起草|准备|规划|处理|总结|翻译",
        brief["request"],
    ):
        subject = brief["subject"].strip("《》「」“”")
        if subject and not re.match(r"^(?:这|那|原|当前|同样|本次|你|我)", subject):
            return _title(subject)
    return ""


def write_target(text):
    """Only serialize overlapping edits/posts, never stats requests about them."""
    match = re.match(
        r"^(?:(?:新开个对话|新建对话|另开一个对话)[，,：: ]*)?(?:(?:请|帮我|请帮我|立即|现在|直接|再|麻烦你)\s*)*"
        r"(发布|上传|投稿|预约发布|删除|覆盖|修改|编辑|publish|upload|delete|edit|overwrite)\s*(.+)$",
        text.strip(),
        re.I,
    )
    if not match:
        return ""
    return re.sub(r"[\s，。！？,.!？?]+", "", match[2].casefold())[:100]


def _scope(base, b):
    o = b.get("origin") or {}
    return key(
        _slot(base), *(o.get(k, "") for k in ("version", "person", "chat", "from"))
    )


def _link(scope, message):
    return "dialog-message:" + key(scope, message)


class Router:
    def __init__(self, dispatcher):
        self.d = dispatcher
        self.team = dispatcher.team
        self.s = dispatcher.s

    def listing(self, base, *, local=None):
        with self.s.lock:
            live = {
                v[1]
                for v in self.d._index_jobs().values()
                if v[0] == base["cid"] and v[4] in self.d.IN_FLIGHT
            }
            data = _data(self.team, base)
        titles = _titles(data)
        items = sorted(
            [
                dict(
                    key=k,
                    title=titles[k],
                    updated=e["updated"],
                    busy=e["thread"] in live,
                )
                for k, e in data.items()
            ],
            key=lambda r: -r["updated"],
        )
        if local and base.get("uid") == "owner":
            for item in items:
                ident = item["key"]
                if tid := local.link(_chat(base, ident, data[ident])):
                    item["codexThread"] = tid
                    item["busy"] |= tid in self.team.api.writers
        return items

    def web_state(self, base):
        return self.s.get("web:" + _slot(base), {})

    def label(self, c, body):
        base = self.team.get()["chats"].get(c["cid"])
        if base and body:
            data = _data(self.team, base)
            title = _titles(data).get(c.get("dialog", ""), "")
            if len(data) > 1 and title:
                return "【" + title + "】\n" + body
        return body

    def remember(self, b, receipts):
        if not receipts or not b.get("origin"):
            return
        base = self.team.get()["chats"].get(b["cid"])
        if base and self.d.valid(self.team.get(), b):
            scope = _scope(base, b)
            self.s.put_many(
                {
                    _link(scope, r): b.get("dialog", "")
                    for r in receipts
                    if isinstance(r, str) and KEY.fullmatch(r)
                }
            )

    def _reply(self, base, b, text, **changes):
        if not self.d.sender or not self.d.check_access(b):
            return
        self.d.change(b, "交付中", control=True, routed=False)
        try:
            state, receipts = self.d.sender(b, text, [])
        except Exception:
            self.d.change(b, "回执不明")
            return
        self.d.change(b, state, receipts=receipts, routed=True, **changes)
        self.remember(b, receipts)

    def _choose(self, details, b, current, rows):
        text = b["text"].strip()
        if not b.get("autoRoute") or b.get("plan"):
            return current
        busy = [r for r in rows if r["busy"]]
        if not text or b.get("files"):
            return "ask" if len(busy) > 1 else current
        if len(busy) > 1 and re.match(
            r"^(?:另外|再|也|顺便|再帮我)?(?:按|分|加上|导出|发给|发我|改成)", text
        ):
            return "ask"
        if (
            len(text) < 3
            or len(text) > 4096
            or b.get("editedDM")
            or FOLLOW.search(text)
        ):
            return current
        if WRITE.search(text):
            return "ask" if len(busy) > 1 else current
        if topic := _new_topic(text):
            entry = details[current]
            recent = entry.get("recent", [])
            if not recent and not any(r["key"] == current for r in busy):
                return current
            docs = set(_documents(text))
            # Older entries only have the recent previews, without fingerprints.
            known = entry.get("documents", []) or _documents("\n".join(recent))
            history = "\n".join([entry["title"], *recent])
            if docs.intersection(known) or topic.casefold() in history.casefold():
                return current
            return "new"
        if not busy or len(text) > 1200:
            return current

        options = sorted(rows, key=lambda r: (r["key"] != current, not r["busy"]))[:12]
        payload = dict(
            text=text,
            current=0,
            dialogs=[
                dict(
                    index=i,
                    title=r["title"],
                    busy=r["busy"],
                    recent=details[r["key"]].get("recent", []),
                )
                for i, r in enumerate(options)
            ],
        )
        try:
            result = banzi_inference.infer(self.team, "route", payload) or {}
        except (OSError, ValueError, Rejected, Unknown, TimeoutError):
            result = {}
        if result.get("action") == "new":
            return "new"
        if result.get("action") == "ask":
            return "ask"
        idx = result.get("index")
        if (
            result.get("action") == "continue"
            and type(idx) is int
            and 0 <= idx < len(options)
        ):
            return options[idx]["key"]
        return "ask" if len(busy) > 1 else current

    def _commit(self, base, b, ident, scope, *, selected=None, control=False):
        with self.s.lock:
            t = self.team.get()
            if (
                self.s.get(b["id"]) != b
                or t["chats"].get(base["cid"]) != base
                or not self.d.valid(t, b)
            ):
                return False
            rows = _data(self.team, base)
            entry = rows[ident]
            updates = {}

            def assign(job):
                job.update(
                    dialog=ident,
                    thread=entry["thread"],
                    baseThread=base["thread"],
                    routed=True,
                )
                o = job.get("origin")
                if o:
                    for msg in (o["message"], job.get("ackReceipt")):
                        if msg:
                            updates[_link(scope, msg)] = ident
                updates[job["id"]] = job

            if selected:
                if (
                    self.s.get(selected["id"]) != selected
                    or not self.d.valid(t, selected)
                    or _scope(base, selected) != scope
                ):
                    return False
                selected.update(status="排队", control=False)
                assign(selected)
                b.update(status="完成", control=True)
                updates["clarify:" + scope] = None
            assign(b)
            if not control:
                text = (selected or b)["text"]
                if text.strip():
                    preview = banzi_inference.redact(text.strip())[:140]
                    entry["recent"] = (entry.get("recent", []) + [preview])[-2:]
                    docs = _documents(text)
                    if docs:
                        entry["documents"] = (entry.get("documents", []) + docs)[-4:]
                    if not entry["title"]:
                        entry["title"] = _new_topic(text) or _title(text)
            entry["updated"] = time.time()
            updates[_slot(base)] = rows
            if b["via"] == "飞书":
                updates["current:" + scope] = ident
            elif b.get("autoRoute"):
                updates["web:" + _slot(base)] = dict(
                    webDialog=ident, webRequest=b["request"]
                )
            self.s.put_many(updates)
        return True

    def route(self, base, b, active):
        data = _data(self.team, base)
        dm = b["via"] == "飞书"
        scope = _scope(base, b)
        current = self.s.get("current:" + scope, "") if dm else b.get("dialog", "")
        if current not in data:
            current = ""
        text = b["text"].strip()
        o = b.get("origin") or {}
        quote = None
        for field in ("parent_id", "root_id"):
            if o.get(field):
                quote = self.s.get(_link(scope, o[field]))
                if quote in data:
                    break
        if dm:
            waiting = self.s.get("clarify:" + scope)
            if (
                waiting
                and not b["files"]
                and time.time() < waiting["expires"]
                and (
                    (not waiting.get("quoteOnly") and not o.get("parent_id"))
                    or o.get("parent_id") in waiting.get("receipts", [])
                )
            ):
                choices = waiting["choices"]
                answer = self.s.get(waiting["job"])
                n = int(text) if re.fullmatch("[0-9]{1,2}", text) else 0
                if (
                    answer
                    and answer.get("control")
                    and not b.get("plan")
                    and (1 <= n <= len(choices) or text in choices.values())
                ):
                    picked = (
                        list(choices)[n - 1]
                        if n
                        else next(k for k, v in choices.items() if v == text)
                    )
                    self._commit(base, b, picked, scope, selected=answer)
                    return
            # A bare number can be an answer to an agent. After an unrelated
            # message, only a direct quote of the clarification can select it.
            if waiting and not waiting.get("quoteOnly"):
                self.s.put("clarify:" + scope, dict(waiting, quoteOnly=True))
        titles = _titles(data)
        rows = [
            dict(
                key=k, title=titles[k], busy=e["thread"] in active, updated=e["updated"]
            )
            for k, e in data.items()
        ]
        rows.sort(key=lambda r: -r["updated"])
        if dm and not b["files"] and not b.get("plan"):
            switch = SWITCH.fullmatch(text)
            if LIST.fullmatch(text) or switch:
                target = switch[1].strip(" 「」“”") if switch else ""
                if target not in titles.values():
                    target = re.sub(r"的?(?:对话|会话)$", "", target).strip(" 「」“”")
                match = [r["key"] for r in rows if target == r["title"]]
                if len(match) == 1:
                    if self._commit(base, b, match[0], scope, control=True):
                        self._reply(
                            base, b, tr("已切回", "Switched to ") + titles[match[0]]
                        )
                else:
                    names = [
                        r["title"] or tr("原对话" if not r["key"] else "新对话", "Chat")
                        for r in rows[:12]
                    ]
                    self._reply(
                        base,
                        b,
                        tr(
                            "最近对话（回复「切回」加标题）",
                            "Recent chats (reply “switch to” and a title)",
                        )
                        + "\n"
                        + "\n".join("· " + name for name in names),
                    )
                return
        explicit = (
            NEW.match(text)
            if (dm or b.get("autoRoute")) and not b.get("plan")
            else None
        )
        if explicit:
            ident = "new"
            content = text[explicit.end() :].lstrip("，,。!！：: \n")
        elif dm and (b.get("plan") or {}).get("referral"):
            ident = ""
        elif quote in data:
            ident = quote
        elif b.get("plan"):
            ident = "" if dm else current
        else:
            ident = self._choose(data, b, current, rows)
        if ident == "ask":
            if not dm:
                ident = current
            else:
                choices = {
                    r["key"]: r["title"]
                    for r in [r for r in rows if r["busy"] or r["key"] == current][:12]
                }
                if len(choices) > 1:
                    self._reply(
                        base,
                        b,
                        tr(
                            "请选这条消息要补充到哪段对话，回复序号即可。",
                            "Which chat is this for? Reply with its number.",
                        )
                        + "\n"
                        + "\n".join(
                            f"{i}. {s}" for i, s in enumerate(choices.values(), 1)
                        ),
                    )
                    if b.get("status") == "飞书已接受":
                        self.s.put(
                            "clarify:" + scope,
                            dict(
                                job=b["id"],
                                choices=choices,
                                receipts=b.get("receipts", []),
                                expires=time.time() + 1800,
                            ),
                        )
                    return
                ident = current
        if ident == "new":
            try:
                chat = create(
                    self.team,
                    base,
                    _title(content) if explicit else _new_topic(text) or _title(text),
                    request=b["id"],
                )
            except (Rejected, Unknown, OSError, ValueError, KeyError):
                if dm:
                    self._reply(
                        base,
                        b,
                        tr(
                            "新对话创建未核实，原对话未受影响，请先查看对话列表。",
                            "Could not verify the new chat. Check your chat list.",
                        ),
                    )
                else:
                    self.d.change(b, "明确失败")
                return
            ident = chat["dialog"]
            if explicit and not content and not b.get("files"):
                if self._commit(base, b, ident, scope, control=True):
                    if dm:
                        self._reply(
                            base,
                            b,
                            tr("已新建对话，直接发消息即可。", "New chat ready."),
                        )
                    else:
                        self.d.change(b, "完成")
                return
        self._commit(base, b, ident, scope)
