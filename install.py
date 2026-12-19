from operations import *
from messages import Dispatcher


def restart_idle(team):
    """A single unconsumed owner submission can survive a website restart."""
    d = Dispatcher(team)

    def active():
        return [
            b
            for b in d.batch()
            if b["status"] in ("排队", "提交中", "交付中", "插话", "已提交", "核实中")
        ]

    def owner(b):
        t = team.get()
        c = t["chats"][b["cid"]]
        ensure(c["uid"] == "owner" and c["cid"] == b["cid"] == "owner:" + c["member"])
        ensure(
            t["members"][c["member"]].get("ready")
            and b["via"] in ("web", "飞书")
            and d.valid(t, b)
        )
        return c

    try:
        rows = active()
        if not rows:
            return True
        if len(rows) != 1:
            return False
        b = rows[0]
        if (
            b["status"] != "核实中"
            or b.get("turn")
            or b.get("receipts")
            or b.get("guideRequested")
            or b.get("ack") not in (None, "飞书已接受")
            or not all(
                isinstance(b.get(k), str) and b[k].strip()
                for k in ("id", "thread", "queue_id", "client")
            )
        ):
            return False
        c = owner(b)
        # Never resume, steer, or resend. Native.queued rechecks the project, cwd,
        # thread and client id. Verify the local state again after each round trip.
        for _ in range(2):
            if team.api.queued(c, b["client"]) != b["queue_id"]:
                return False
            if active() != rows or owner(b) != c:
                return False
        return True
    except (KeyError, TypeError, ValueError, Rejected, Unknown, OSError):
        return False


def main():
    if len(sys.argv) == 2 and sys.argv[1] == "init":
        from launch import main as launch

        return launch(["setup"])
    ensure(settings.desktop(), "请使用首次安装向导。")
    team = Team(ROOT)
    try:
        if sys.argv[1] == "idle":
            if restart_idle(team):
                print("idle")
        elif sys.argv[1] in ("check", "state", "web"):
            t = team.get()
            ensure(t["members"] and t["chats"])
            if sys.argv[1] == "web":
                url = f"http://127.0.0.1:{settings.DESKTOP_PORT}"
                req = urllib.request.Request(
                    url + "/api/check",
                    b"{}",
                    headers={
                        "Content-Type": "application/json",
                        "Origin": url,
                        "X-Banzi": team.s.get("token:owner"),
                    },
                )
                with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                    req, timeout=5
                ) as response:
                    ensure(json.load(response)["role"] == "owner")
            print(
                "members",
                len(t["members"]),
                "bindings",
                len(t["apps"]),
                "conversations",
                len(t["chats"]),
            )
        else:
            raise Rejected("Unknown command")
    finally:
        team.api.close()
        team.s.db.close()


if __name__ == "__main__":
    sys.exit(main())
