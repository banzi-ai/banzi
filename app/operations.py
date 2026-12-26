"""在副班长自己的班长对话内使用。写操作由本机网站执行，复盘可在网站离线时完成。"""

from team import *
from reviews import review_jobs
from horse_plans import managed
import settings
import argparse, urllib.request, urllib.error, sys

ROOT = BASE / "工作区"


def pending(team, today):
    t = team.get()
    out = []
    for cid, c in t["chats"].items():
        m = t["members"][c["member"]]
        if cid in t["revoked"] or m.get("retired"):
            continue
        folder = Path(c["cwd"]) / "工作记录"
        ensure(folder.is_dir(), "记录位置不可用")
        dates = {a["date"] for a in digest(folder, m["id"], "", "任务")}
        start = date.fromisoformat(c.get("since", m["created"]))
        done = team.s.get("review:" + cid, {})
        for a in review_jobs(m, start, today, done, dates):
            if managed(team, c, a):
                continue
            out.append(dict(member=m["name"], cid=cid, record=str(folder), **a))
    return out


def review(team, cid, k, text):
    now = date.today()
    item = next(
        (r for r in pending(team, now) if r["cid"] == cid and r["key"] == k), None
    )
    ensure(item, "复盘已登记或任务不可用")
    if text:
        ensure(
            item["review"] and not re.search(r"[\r\n\d/@<>\\]|[。！？].+", text),
            "复盘只写一句总结和优化，不含原始数据",
        )
        span = item["start"] + " 至 " + item["end"] if k[0] == "周" else None
        label = "复盘" + ("（" + span + "）" if span else "") + "："
        p = Path(item["record"]) / (item["end"] + ".md")
        ensure(p.resolve() == p)
        # The log can already contain a manual review or a write that preceded
        # a crash. A different role or wording does not start a second period.
        existing = p.exists() and any(
            row["kind"] == "复盘" and row["range"] == span
            for row in log_entries(allowed(p.parent, p), cid.rsplit(":", 1)[-1], metadata=True)
        )
        if not existing:
            content = allowed(p.parent, p).read_text("utf-8-sig") if p.exists() else ""
            atomic(p, content.rstrip() + "\n" + label + text + "\n")
            # Scheduled reviews can run while the website is offline.
            row = dict(kind="复盘", range=span, text=text.strip())
            record_times(
                team.s, cid, item["end"], [row], p.stat().st_mtime_ns // 1000000
            )
    else:
        ensure(not item["review"] and item["plan"], "缺少复盘总结")
    done = team.s.get("review:" + cid, {})
    done[k] = now.isoformat()
    team.s.put("review:" + cid, done)


def maintain(server, x):
    t = server.t
    with t.lock:
        data = t.get()
        cmd = x["cmd"]
        mid = x.get("member")
        if cmd == "hire":
            return dict(member=t.hire(x["card"]))
        if cmd == "retry-held":
            t.member(data, mid)
            return server.f.recover_direct(mid, x["handle"])
        if cmd == "sync-browsers":
            from extensions import sync_access
            from extensions import browser_registration as registration

            repaired = checked = 0
            for k, m in data["members"].items():
                if m.get("retired") or not m.get("ready"):
                    continue
                old = m["space"]
                slot = "space-recovery:" + k + ":" + str(old)
                r = t.s.get(slot)
                if r and r.get("status") == "created":
                    # A replacement must have been provisioned by local maintenance.
                    # Never accept a space ID, name or tool command from a request.
                    new = r["new"]
                    ensure(
                        r["old"] == old and type(new) == int and new >= 0 and new != old
                    )
                    ensure(all(z.get("space") != new for z in data["members"].values()))
                    ensure(t.ego(m["spaceName"], new) == new)
                    m["space"] = new
                    t.save(data)
                    t.s.put(slot, dict(r, status="linked"))
                    repaired += 1
                for c in data["chats"].values():
                    if (
                        c["member"] != k
                        or c["cid"] in data["revoked"]
                        or not c.get("thread")
                    ):
                        continue
                    if c["uid"] == "owner":
                        if m["space"] != old:
                            t.guide(m, c)
                        continue
                    if k not in data["apps"] or c.get("group"):
                        continue
                    pipe = server.f.pipes.get(k)
                    ensure(
                        pipe
                        and pipe.call(
                            "access", timeout=8, **sender_context(t.s, data, c)
                        )["ok"]
                        is True
                    )
                    sync_access(t, c)
                    ensure(registration(t, c))
                    checked += 1
            return dict(repaired=repaired, guests=checked)
        if cmd == "list":
            return dict(
                members=[
                    dict(
                        id=m["id"],
                        name=m["name"],
                        space=m.get("space"),
                        ready=m.get("ready"),
                    )
                    for m in data["members"].values()
                    if not m.get("retired")
                ],
                conversations=[
                    {k: v for k, v in c.items() if k in ("thread", "cid", "cwd")}
                    for c in data["chats"].values()
                ],
            )
        if cmd == "owner":
            m = t.member(data, mid)
            a = data["apps"].get(mid)
            if not a:
                return dict(thread=server.owner(mid)["thread"])
            ensure(principal_id(a) in data["owners"])
            rid = "owner-receipt:" + key(mid, x["task"])
            existing = server.t.s.get(rid)
            if existing:
                return dict(status=existing["state"])
            ensure(mid in server.f.pipes and x["task"] and x["text"])
            server.t.s.put(rid, dict(state="回执不明"))
            r = server.f.pipes[mid].call(
                "send",
                to=a["app"]["user_info"]["open_id"],
                token=key(mid, x["task"])[:32],
                text=x["text"],
            )
            server.t.s.put(rid, r)
            return dict(status=r["state"])
        if cmd == "environment":
            m = t.member(data, mid)
            paths = [Path(p).resolve(strict=True) for p in x["paths"]]
            ensure(
                all(
                    p.is_dir()
                    and not p.is_relative_to(t.root)
                    and not t.root.is_relative_to(p)
                    and p != Path.home()
                    and p.parent != p
                    for p in paths
                )
            )
            m["tools"] = [str(p) for p in paths]
            m["environment"] = x["note"]
            t.save(data)
            for c in data["chats"].values():
                if c["member"] == mid and c["uid"] != "owner":
                    old = t.visitors.pop(c["cid"], None)
                    if old:
                        old.close()
                    t.isolate(m, c)
                    t.save(data)
            t.sync()
            return {}
        if cmd in ("revoke", "restore"):
            cid = x["cid"]
            c = data["chats"][cid]
            ensure(c["uid"] != "owner")
            if cmd == "revoke":
                server.f.revoke(data, cid)
            else:
                ensure(cid in data["revoked"])
                if c.get("group"):
                    # Restoring only allows a new verified mention. It does not
                    # revive the revoked job, a connector grant or a DM.
                    ensure(recipient_id(data, c) == c["uid"] and is_guest_enabled())
                else:
                    ensure(server.f.pipes[c["member"]].call(
                        "access", **{"from": data["people"][c["uid"]][c["member"]]}
                    )["ok"] is True)
                data["revoked"].remove(cid)
                c["since"] = date.today().isoformat()
                t.save(data)
            return dict(
                thread=c["thread"], previousTasks="已停止，另核对对应 Codex 定时任务"
            )
        if cmd == "retire":
            m = t.member(data, mid)
            ensure(
                x.get("handover") and x.get("confirmed") and mid != "deputy",
                "需先确认接手或停止安排",
            )
            for c in data["chats"].values():
                if c["member"] == mid:
                    server.f.revoke(data, c["cid"])
                    import dialogs
                    for chat in dialogs.all_chats(t, c):
                        t.client(c).call("thread/archive", threadId=chat["thread"])
            m["retired"] = True
            t.save(data)
            t.sync()
            if mid in data["apps"]:
                server.f.unbind(mid)
            return dict(space=m["space"], platform="须核验专属资源删除结果")
        if cmd == "sync":
            t.sync()
            return {}
        raise Rejected("未知维护操作")


def principal_id(a):
    return key("union", a["principal"])


def request(team, args):
    origin = f"http://127.0.0.1:{settings.DESKTOP_PORT}"
    r = urllib.request.Request(
        origin + "/api/maintain",
        json.dumps(args).encode(),
        headers={
            "Origin": origin,
            "Content-Type": "application/json",
            "X-Banzi": team.s.get("token:management"),
        },
    )
    try:
        return json.load(urllib.request.urlopen(r, timeout=180))
    except urllib.error.HTTPError as e:
        raise Rejected(json.load(e)["error"])


def open_management(team):
    m = team.get()["members"]["deputy"]
    try:
        current = team.ego(m["spaceName"], m["space"])
    except Rejected:
        if team.mockapi or not settings.desktop() or team.root != ROOT:
            raise
        from space_guard import ensure_space
        current = ensure_space(team.s, "deputy", authorize=lambda: None, expected_name=m["spaceName"])
    # stdin only, never pass a login token via an argument, URL or log
    js = (BASE / "manager.mjs").read_text("utf8")
    vals = json.dumps(
        [
            m["spaceName"],
            current,
            team.s.get("token:management"),
            settings.DESKTOP_PORT,
        ]
    )
    p = subprocess.run(
        ["ego-browser", "nodejs"],
        input=("const info=" + vals + ";\n" + js).encode(),
        capture_output=True,
        timeout=70,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    ensure(p.returncode == 0 and b"ADMIN_OK" in p.stdout + p.stderr, "管理空间尚未核验")
    return "管理身份已核验"


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "cmd",
        choices=[
            "list",
            "hire",
            "sync",
            "sync-browsers",
            "retry-held",
            "open",
            "environment",
            "review",
            "record",
            "revoke",
            "restore",
            "owner",
            "retire",
        ],
    )
    ap.add_argument("--file", help="本次的本地参数文件")
    ap.add_argument("--cid")
    ap.add_argument("--key")
    ap.add_argument("--text", default="")
    x = ap.parse_args()
    ensure(settings.desktop(), "仅用于已有桌面安装。")
    team = Team(ROOT)
    if x.cmd == "review":
        return pending(team, date.today())
    if x.cmd == "record":
        review(team, x.cid, x.key, x.text)
        return "已核对复盘记录"
    if x.cmd == "open":
        return open_management(team)
    args = load(Path(x.file)) if x.file else {}
    if x.cid:
        args["cid"] = x.cid
    args["cmd"] = x.cmd
    return request(team, args)


if __name__ == "__main__":
    try:
        print(json.dumps(main(), ensure_ascii=False, indent=2))
    except (OSError, Rejected, Unknown) as e:
        print(str(e) if isinstance(e, Rejected) else "维护操作未能完成")
        sys.exit(1)
