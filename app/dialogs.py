"""Conversation selection inside an existing user/member binding.

Groups have a single user-facing thread. Private conversations keep the user's explicit
selection until they choose a different thread, e.g. by replying to a message.
The original chat is always key "". A child changes only the Codex thread,
never the identity, workspace, granted tools, Feishu destination or Ego space.
"""

import re
import sys
import time
import uuid
from collections import Counter

import banzi_inference
import settings
from native import Busy, key, Rejected, Unknown
from settings import tr
from team import ensure


def _slot(base):
    return "dialogs:" + key(base["cid"], base["thread"])


def _data(team, base):
    default = {"": dict(thread=base["thread"], title="", updated=0)}
    if base.get("group"):
        return default
    return team.s.get(_slot(base), default)


def _chat(base, ident, entry, *, helping=False):
    if not ident:
        return base
    chat = dict(base, dialog=ident, thread=entry["thread"])
    if helping and sys.platform == "darwin":
        # An in-memory routing flag derived from the internal store only.
        # Never persist it in existing bindings or infer it from message text.
        chat["internalHelp"] = True
    return chat


def _help_slot(base):
    # Even an older build must never present a helper thread in the chat picker.
    return "help-" + _slot(base)


def _binding(base):
    return key(_slot(base), base["uid"], base["member"], base.get("project"),
               base.get("verifiedProfile"), base.get("cwd"), bool(base.get("group")))


def _continuations(team, chat):
    # Routing, permissions, files, group provenance and receipts remain keyed
    # by the logical conversation. Only native I/O uses the verified successor.
    if (not chat.get("member") or not chat.get("uid") or not chat.get("project")
            or chat.get("cid") != chat["uid"] + ":" + chat["member"]):
        return None, []
    slot = "writer-lineage:" + key(_binding(chat), chat.get("dialog", ""))
    chain = team.s.get(slot, [])
    ensure(isinstance(chain, list) and all(isinstance(t, str) and t.strip() for t in chain)
           and len(set(chain)) == len(chain) and chat["thread"] not in chain)
    return slot, chain


# Only facts verified at the transition. A rejected steer and a confirmed
# queue withdrawal have no reliable RPC error code. Never save exception text.
_CAUSES = {
    "idle_writer_conflict": ("idle", -32600),
    "idle_queue_withdrawn": ("idle", -32600),
    "steer_declined": ("active", None),
    "queue_withdrawn": ("active", None),
    "context_window_exceeded": ("failed", "contextWindowExceeded"),
    "http_413": ("failed", 413),
    "media_history": ("idle", None),
    "summary_requested": ("idle", None),
}


def _audit_key(slot, parent, child):
    return "continuation-audit:" + key(slot, parent, child)


def _advance(slot, chain, source, tid, reason):
    """Write the edge, diagnosis and jobs together via the caller's put_many."""
    changes = {slot: [*chain, tid]}
    if reason is not None:
        ensure(reason in _CAUSES)
        state, code = _CAUSES[reason]
        changes[_audit_key(slot, source["thread"], tid)] = dict(
            reason=reason, at=int(time.time()), parentState=state, code=code
        )
    return changes


def _with_archived(team, slot, chain):
    # Keep the live index compatible with hosts that rename or revoke every
    # listed thread. A separate predecessor map preserves the receipt history.
    archived = team.s.get("archived-writers:" + slot, {}) if slot else {}
    if not archived:
        return chain
    result = []
    seen = set()
    for tid in reversed(chain):
        while tid:
            ensure(isinstance(tid, str) and tid not in seen)
            seen.add(tid)
            result.append(tid)
            tid = archived.get(tid)
    ensure(len(result) == len(chain) + len(archived))
    return result[::-1]


def continuation_audit(team, chat):
    """Read the original logical chat's chain in order, without message data."""
    with team.s.lock:
        slot, chain = _continuations(team, chat)
        rows = []
        parent = chat["thread"]
        for child in _with_archived(team, slot, chain):
            event = team.s.get(_audit_key(slot, parent, child))
            reason = event.get("reason") if isinstance(event, dict) else None
            if (not isinstance(reason, str) or reason not in _CAUSES
                    or type(event.get("at")) is not int or event["at"] <= 0
                    or _CAUSES[reason] != (event.get("parentState"), event.get("code"))):
                # No backfill from titles, message content or timing.
                event = dict(reason="unknown", at=None, parentState=None, code=None)
            rows.append(dict(source=parent[-6:], target=child[-6:], reason=event["reason"],
                             at=event["at"], parentState=event["parentState"], code=event.get("code")))
            parent = child
        return rows


def _successor(chat, tid):
    return dict(chat, thread=tid, continuedFrom=chat["thread"])


def execution(team, chat):
    _, chain = _continuations(team, chat)
    return _successor(chat, chain[-1]) if chain else chat


def execution_for_receipt(team, chat, tid):
    """An earlier writer keeps its own answer even after the next input moves."""
    if tid == chat["thread"]:
        return chat
    slot, chain = _continuations(team, chat)
    ensure(tid in _with_archived(team, slot, chain))
    return _successor(chat, tid)


def managed_project(team, c):
    if settings.desktop():
        return c.get("project")
    import local_sidebar
    placement = team.s.get(local_sidebar._slot(c))
    if (isinstance(placement, dict) and not placement.get("flat")
            and placement.get("section")
            and placement["section"] == team.s.get(local_sidebar.SECTION, {}).get("id")):
        return placement.get("project")


def archive_one(team, chat, member, api, delivered):
    """One reversible cleanup per successful delivery. Never archive the root or head."""
    with team.s.lock:
        slot, chain = _continuations(team, chat)
        if len(chain) < 2 or chain[-1] not in delivered:
            return False
        history = "archived-writers:" + slot
        previous = team.s.get(history, {})
        for old, new in zip(chain, chain[1:]):
            if old not in delivered or new not in delivered or new in previous:
                continue
            event = team.s.get(_audit_key(slot, old, new), {})
            if (not isinstance(event, dict)
                    or event.get("reason") not in ("idle_writer_conflict", "idle_queue_withdrawn")
                    or event.get("parentState") != "idle" or event.get("code") != -32600
                    or type(event.get("at")) is not int or event["at"] <= 0):
                continue
            source, child = _successor(chat, old), _successor(chat, new)
            project = managed_project(team, source)
            if not project or managed_project(team, child) != project:
                continue
            guard = "archive-intent:" + key(slot, old, new)
            if team.s.get(guard):
                continue
            args = dict(member, name=codex_name(team, member, chat), archiveProject=project)
            team.s.put(guard, True)
            break
        else:
            return False
    try:
        confirmed = api.archive_duplicate(args, source, child)
    except Unknown:
        # A timeout may mean the archive already happened. Do not reissue it.
        return False
    with team.s.lock:
        if confirmed is False:
            team.s.put(guard, False)
            return False
        current = _continuations(team, chat)[1]
        if (confirmed is not True or current[:len(chain)] != chain or team.s.get(history, {}) != previous):
            return False
        team.s.put_many({slot: [tid for tid in current if tid != old], history: {**previous, new: old}})
        return True


def sidebar_chats(team, base):
    """Ordinary conversations and their current writers, never internal help jobs."""
    with team.s.lock:
        chats = []
        for ident in _data(team, base):
            original = select(team, base, ident)
            chats.append(original)
            target = execution(team, original)
            if target != original:
                chats.append(target)
        return chats


def _wake_sidebar(team):
    if getattr(team, "local_sidebar", None):
        team.local_sidebar.wake.set()


def handoff(team, chat, source, tid, records, *, idle=False):
    """Advance only the verified unsent batch. Never move the original active turn."""
    with team.s.lock:
        slot, chain = _continuations(team, chat)
        ensure(slot and execution(team, chat) == source and isinstance(tid, str) and tid.strip()
               and tid not in chain and tid != chat["thread"])
        ensure(records and all(b["cid"] == chat["cid"] and b["thread"] == chat["thread"]
                               and b["status"] == "核实中" and b.get("handoff") == "creating"
                               and not b.get("turn") and b.get("client") == records[0]["client"]
                               and team.s.get(b["id"]) == b for b in records))
        changes = _advance(slot, chain, source, tid, "idle_queue_withdrawn" if idle else "queue_withdrawn")
        for job in records:
            row = dict(job, status="排队", executionThread=tid, continuedInput=job["queue_text"])
            if "text" in job:
                row["continuedDigest"] = job.get("offerDigest", key(job["text"]))
            for field in ("client", "queue_id", "queue_text", "targetTurn", "handoff", "idleOffer",
                          "guideAfter", "guideReason", "guideAttempts", "guideRequested"):
                row.pop(field, None)
            changes[row["id"]] = row
        team.s.put_many(changes)
        _wake_sidebar(team)


def recover_failed(team, chat, source, tid, job, note, marker, *, reason=None):
    """Publish a verified empty writer and its one retry as a single update."""
    with team.s.lock:
        slot, chain = _continuations(team, chat)
        ensure(slot and execution(team, chat) == source and isinstance(tid, str) and tid.strip()
               and tid not in chain and tid != chat["thread"])
        ensure(job["cid"] == chat["cid"] and job["thread"] == chat["thread"]
               and job.get("executionThread", job["thread"]) == source["thread"]
               and job["status"] == "已提交" and job.get("recovery") == "creating"
               and job.get("client") and job.get("turn") and team.s.get(job["id"]) == job)
        row = dict(job, status="排队", recovery="moved", recoveredFrom=job["turn"],
                   recoveryMarker=key(marker), recoveryText=key(job["text"]),
                   executionThread=tid, continuedInput=note+"\n"+marker)
        for field in ("turn", "client", "queue_id", "queue_text", "targetTurn", "handoff",
                      "guideAfter", "guideReason", "guideAttempts", "guideRequested",
                      "guided", "requestStartNs"):
            row.pop(field, None)
        ensure(reason in (None, "context_window_exceeded", "http_413"))
        changes = _advance(slot, chain, source, tid, reason)
        changes[row["id"]] = row
        team.s.put_many(changes)
        _wake_sidebar(team)


def idle_revision(api, chat):
    """Check the original thread and queue without loading a long transcript."""
    try:
        reader = api.reader
        meta = reader.read(chat, False)  # verifies thread, project and cwd
        reader._require_idle(chat, meta)
        page = reader.call("thread/turns/list", threadId=chat["thread"], cursor=None,
                           limit=1, sortDirection="desc", itemsView="notLoaded")
        rows = page["data"]
        if not isinstance(rows, list) or len(rows) > 1:
            raise Busy()
        if not rows:
            if page.get("nextCursor") not in (None, ""):
                raise Busy()
            return meta.get("updatedAt"), None
        latest = rows[0]
        if (not latest.get("id") or not latest.get("completedAt")
                or latest.get("status") not in ("completed", "failed", "interrupted")):
            raise Busy()
        return meta.get("updatedAt"), latest["id"], latest["completedAt"], latest["status"]
    except (Rejected, Unknown, KeyError, TypeError, AttributeError, ValueError, OSError) as exc:
        # These were reads only. Never infer idleness from a missing response.
        raise Busy() from exc


def continue_idle(team, chat, source, tid, records, *, reason=None):
    """Compare and advance the native head and its unsent jobs in one transaction."""
    with team.s.lock:
        slot, chain = _continuations(team, chat)
        ensure(slot and execution(team, chat) == source and isinstance(tid, str) and tid.strip()
               and tid not in chain and tid != chat["thread"])
        ensure(records and all(b["status"] == "提交中" and b["cid"] == chat["cid"]
                               and b["thread"] == chat["thread"] and b.get("client")
                               and not b.get("queue_id") and not b.get("turn")
                               and team.s.get(b["id"]) == b for b in records))
        ensure(reason in (None, "idle_writer_conflict", "steer_declined", "media_history", "summary_requested"))
        changes = _advance(slot, chain, source, tid, reason)
        changes.update({b["id"]: dict(b, executionThread=tid) for b in records})
        for b in records:
            changes[b["id"]].pop("summaryPreparing", None)
        team.s.put_many(changes)
        for b in records:
            b["executionThread"] = tid
            b.pop("summaryPreparing", None)
        _wake_sidebar(team)
        return _successor(chat, tid)


def _reservation(request):
    ensure(isinstance(request, str) and re.fullmatch(r"msg:[0-9a-f]{64}", request))
    # One reservation per request, even if the destination has since changed.
    return "help-dialog-create:" + key(request)


def all_chats(team, base):
    # Lifecycle operations such as archiving run *after* access was revoked.
    with team.s.lock:
        chats = [_chat(base, k, e) for k, e in _data(team, base).items()]
        chats.extend(_chat(base, k, e, helping=True) for k, e in team.s.get(_help_slot(base), {}).items())
        return chats + [_successor(c, tid) for c in chats for tid in _continuations(team, c)[1]]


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


def select_help(team, base, dialog, request):
    """Resolve one original collaboration, never a user-supplied dialog key."""
    ensure(not base.get("dialog") and isinstance(dialog, str)
           and re.fullmatch("[0-9a-f]{32}", dialog))
    with team.lock:
        state = team.get()
        ensure(state["chats"].get(base["cid"]) == base and base["cid"] not in state["revoked"])
        ensure(team.member(state, base["member"]).get("ready"))
        slot = _reservation(request)
        entry = team.s.get(_help_slot(base), {}).get(dialog)
        ensure(
            entry and entry.get("request") == request and entry.get("binding") == _binding(base)
            and entry.get("thread") and entry["thread"] != base["thread"]
            and team.s.get(slot) == dict(dialog=dialog, thread=entry["thread"]),
            "协作对话尚未核实或已变更",
        )
        return _chat(base, dialog, entry, helping=True)


def matches(team, base, c, *, include_help=False):
    if not base:
        return False
    try:
        ident = c.get("dialog", "")
        if include_help and c.get("continuedFrom"):
            # The sidebar may link the active successor only after reading
            # back its exact logical binding. It is never a new intake target.
            return execution(team, select(team, base, ident)) == c
        if include_help and isinstance(ident, str) and ident:
            entry = team.s.get(_help_slot(base), {}).get(ident)
            if entry:
                return select_help(team, base, ident, entry.get("request")) == c
        return select(team, base, ident) == c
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
    if c.get("continuedFrom"):
        logical = dict(c)
        logical["thread"] = logical.pop("continuedFrom")
        ensure(c["thread"] in _continuations(team, logical)[1])
        return continued_name(codex_name(team, member, logical), c["thread"])
    if not c.get("dialog"):
        return member["name"]
    base = team.get()["chats"][c["cid"]]
    entry = _data(team, base).get(c["dialog"])
    if entry is None:
        entry = team.s.get(_help_slot(base), {}).get(c["dialog"])
    ensure(entry and entry["thread"] == c["thread"])
    return _name(member, c["dialog"], entry["nativeTitle"])


def named(team, member, c):
    return (dict(member, name=codex_name(team, member, c))
            if c.get("dialog") or c.get("continuedFrom") else member)


def continued_name(name, tid):
    return name + tr(" · 接续 ", " · Continued ") + tid[-6:]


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
    return _create(team, base, title, request, helping=False)


def create_help(team, base, request):
    """One internal thread per collaboration, including in a group workspace."""
    return _create(team, base, tr("协作", "Team help"), request, helping=True)


def _create(team, base, title, request, *, helping):
    ensure(not base.get("dialog") and (helping or not base.get("group")))
    with team.lock:
        t = team.get()
        ensure(t["chats"].get(base["cid"]) == base and base["cid"] not in t["revoked"])
        m = team.member(t, base["member"])
        ensure(m.get("ready") and base.get("thread"))
        team.check_path(base)
        ident = uuid.uuid4().hex
        if helping or request:
            slot = (_reservation(request) if helping
                    else "dialog-create:" + key(_slot(base), request))
            prev = team.s.get(slot)
            if prev is not None:
                if helping:
                    ensure(isinstance(prev, dict) and prev.get("thread"),
                           "协作对话创建结果待核，不重复创建")
                    return select_help(team, base, prev.get("dialog"), request)
                ensure(prev in _data(team, base), "新对话尚未核实，请查看已有对话")
                return select(team, base, prev)
            team.s.put(slot, dict(dialog=ident, thread=None) if helping else ident)
        api = team.client(base)
    # No team/store lock during an RPC. Check again before saving.
    display = _name(m, ident, title)
    target = dict(base, dialog=ident)
    target.pop("thread")
    tid = api.create(dict(m, name=display), target)
    ensure(isinstance(tid, str) and tid and tid != base["thread"])
    target["thread"] = tid
    # Read actual turns for a helper. A metadata-only read hides old messages.
    row = api.read(target, helping)
    ensure(row["id"] == tid and row.get("name") == display and not row.get("turns"))
    if helping:
        ensure(row.get("turns") == [] and not row.get("forkedFromId"))
    with team.lock:
        t = team.get()
        ensure(
            t["chats"].get(base["cid"]) == base
            and base["cid"] not in t["revoked"]
            and team.member(t, base["member"]) == m
        )
        normal, internal = _data(team, base), team.s.get(_help_slot(base), {})
        for data in (normal, internal):
            ensure(ident not in data and not any(e["thread"] == tid for e in data.values()))
        if helping:
            ensure(team.s.get(slot) == dict(dialog=ident, thread=None))
            internal[ident] = dict(thread=tid, nativeTitle=title,
                                   request=request, binding=_binding(base))
            team.s.put_many({
                _help_slot(base): internal,
                slot: dict(dialog=ident, thread=tid),
            })
        else:
            normal[ident] = dict(
                thread=tid, title=title, updated=time.time(), nativeTitle=title
            )
            team.s.put(_slot(base), normal)
        _wake_sidebar(team)
    return _chat(base, ident, target, helping=helping)


NEW = re.compile(
    r"^(?:请|麻烦|帮我|请帮我)?(?:另开|新开|新建|再开|另外开|重新开)(?:一?个|一?段)?(?:新的?)?(?:对话|会话|聊天)(?=$|[，,。!！：:\s])|^(?:/new\b|(?:start |open )?(?:a )?new (?:chat|conversation)\b)",
    re.I,
)
SWITCH = re.compile(
    r"^(?:请|帮我)?(?:切回|切换到|回到|切到|switch to |go back to )(.+?)[。！!]*$", re.I
)
LIST = re.compile(
    r"^(?:(?:查看|看看|列出|显示)?(?:我|我们)?(?:最近|现在|当前)?(?:有)?(?:哪些|所有|历史|全部)?(?:会话|对话)(?:列表|有哪些)?|list (?:chats|conversations))[？?。！!]*$",
    re.I,
)
KEY = re.compile(r"^om_[\w-]{1,128}$")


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
                if tid := local.link(execution(self.team, _chat(base, ident, data[ident]))):
                    item["codexThread"] = tid
                    item["busy"] |= tid in self.team.api.writers
        return items

    def remember(self, b, receipts):
        if not receipts or not b.get("origin") or b["origin"].get("group"):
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

    def _commit(self, base, b, ident, scope, *, control=False):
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
            b.update(
                dialog=ident,
                thread=entry["thread"],
                baseThread=base["thread"],
                routed=True,
            )
            if base.get("group"):
                self.s.put(b["id"], b)
                return True
            updates = {b["id"]: b}
            if origin := b.get("origin"):
                for msg in (origin["message"], b.get("ackReceipt")):
                    if msg:
                        updates[_link(scope, msg)] = ident
            if not control and not entry["title"] and b["text"].strip():
                entry["title"] = _title(b["text"])
            entry["updated"] = time.time()
            updates[_slot(base)] = rows
            if b["via"] == "飞书":
                updates["current:" + scope] = ident
            self.s.put_many(updates)
        return True

    def route(self, base, b):
        o = b.get("origin") or {}
        if base.get("group") or o.get("group"):
            # A group is already its own context. Commands and quoted IDs in
            # its messages never select a private chat or change the subject.
            if base.get("group") is True and o.get("group") is True:
                self._commit(base, b, "", None)
            else:
                self.d.change(b, "已停止")
            return
        if b["via"] != "飞书":
            # The web picker is authoritative, even for legacy auto requests.
            self._commit(base, b, b.get("dialog", ""), None)
            return
        data = _data(self.team, base)
        scope = _scope(base, b)
        current = self.s.get("current:" + scope, "")
        if current not in data:
            current = ""
        text = b["text"].strip()
        quote = None
        for field in ("parent_id", "root_id"):
            if o.get(field):
                quote = self.s.get(_link(scope, o[field]))
                if quote in data:
                    break
        if not b["files"] and not b.get("plan"):
            switch = SWITCH.fullmatch(text)
            if LIST.fullmatch(text) or switch:
                titles = _titles(data)
                target = switch[1].strip(" 「」“”") if switch else ""
                if target not in titles.values():
                    target = re.sub(r"的?(?:对话|会话)$", "", target).strip(" 「」“”")
                match = [k for k, title in titles.items() if title == target]
                if len(match) == 1:
                    if self._commit(base, b, match[0], scope, control=True):
                        self._reply(
                            base, b, tr("已切回", "Switched to ") + titles[match[0]]
                        )
                    return
                if not switch or re.search(
                    r"(会话|对话|chat|conversation)$", switch[1], re.I
                ):
                    recent = sorted(data, key=lambda k: -data[k]["updated"])[:12]
                    self._reply(
                        base,
                        b,
                        tr(
                            "最近对话（回复「切回」加标题）",
                            "Recent chats (reply “switch to” and a title)",
                        )
                        + "\n"
                        + "\n".join("· " + titles[k] for k in recent),
                    )
                    return
        explicit = NEW.match(text) if not b.get("plan") else None
        if explicit:
            content = text[explicit.end() :].lstrip("，,。!！：: \n")
            try:
                chat = create(
                    self.team,
                    base,
                    _title(content),
                    request=b["id"],
                )
            except (Rejected, Unknown, OSError, ValueError, KeyError):
                self._reply(
                    base,
                    b,
                    tr(
                        "新对话创建未核实，原对话未受影响，请先查看对话列表。",
                        "Could not verify the new chat. Check your chat list.",
                    ),
                )
                return
            ident = chat["dialog"]
            if not content and not b.get("files"):
                if self._commit(base, b, ident, scope, control=True):
                    self._reply(
                        base,
                        b,
                        tr("已新建对话，直接发消息即可。", "New chat ready."),
                    )
                return
        elif (b.get("plan") or {}).get("referral"):
            ident = ""
        elif quote in data:
            ident = quote
        elif b.get("plan"):
            ident = ""
        else:
            ident = current
        self._commit(base, b, ident, scope)
