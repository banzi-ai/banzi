"""Bridge one scoped writer's stdio to the current user's trusted desktop gateway."""

import json
import os
from pathlib import Path
import re
import socket
import sys
import threading
from urllib.parse import urlsplit

# ruff: noqa: E402
# Wheel files live inside a private, versioned installation. Never add them to the user's Python.
HERE = Path(__file__).resolve().parent
_DEPS = HERE / "deps"
if sys.platform == "win32" and _DEPS.is_dir():
    _DLLS = os.add_dll_directory(str(_DEPS / "pywin32_system32"))
    sys.path[:0] = [str(_DEPS), str(_DEPS / "win32"), str(_DEPS / "win32" / "lib")]
if sys.platform == "darwin" and __name__ == "__main__":
    sys.path.insert(0, str(HERE))
    from mac_dependencies import activate

    if not activate():
        sys.exit(3)

import psutil
from websockets.sync.client import connect

if sys.path[:1] != [str(HERE)]:
    sys.path.insert(0, str(HERE))
from shared_gateway import LOCAL, QUIET, pid_for_flow, require


def open_worker():
    require(sys.flags.isolated and sys.dont_write_bytecode and sys.flags.utf8_mode)
    require(
        len(sys.argv) == 3
        and sys.argv[1] == "--thread"
        and re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", sys.argv[2])
    )
    if sys.platform == "darwin":
        from shared_mac_route import endpoint

        state = endpoint()
        executable = Path(state["program"]["actual"])
    else:
        import win32crypt

        require(HERE == Path(os.environ["LOCALAPPDATA"]) / "BanziCommunityShared" / "current")
        path = HERE / "active.dpapi"
        require(path.resolve(strict=True) == path and path.stat().st_size < 16384)
        state = json.loads(win32crypt.CryptUnprotectData(path.read_bytes(), None, None, None, 1)[1])
        require(state["v"] == 1 and state["base"] == str(HERE))
        executable = Path(sys.executable).with_name("pythonw.exe")
    url = urlsplit(state["url"])
    require(
        url.scheme == "ws"
        and url.port
        and url.netloc == f"{LOCAL}:{url.port}"
        and re.fullmatch(r"/[0-9a-f]{64}", url.path)
        and not url.query
        and not url.fragment
    )
    pid, birth = state["gateway"]
    server = psutil.Process(pid)
    running = Path(server.exe())
    if sys.platform == "darwin":
        running = running.resolve(strict=True)
    require(
        server.create_time() == birth
        and server.username() == psutil.Process().username()
        and running == executable
    )
    with socket.create_connection((LOCAL, url.port), timeout=4) as sock:
        owner = {"pid": pid, "opening": True} if sys.platform == "darwin" else {}
        require(pid_for_flow(sock.getpeername(), sock.getsockname(), **owner) == pid and server.is_running())
        # A supplied socket retains its connect timeout after the handshake.
        sock.settimeout(None)
        return connect(
            state["url"],
            sock=sock.dup(),
            additional_headers={"X-Banzi-Process": str(os.getpid())} if sys.platform == "darwin" else None,
            proxy=None,
            compression=None,
            open_timeout=4,
            close_timeout=1,
            max_size=128 * 1024 * 1024,
            logger=QUIET,
        )


def run():
    with open_worker() as ws:

        def send():
            try:
                for line in sys.stdin.buffer:
                    if len(line) > 2 * 1024 * 1024:
                        break
                    ws.send(line.decode("utf-8").rstrip("\n\r"))
            except Exception:
                pass
            finally:
                ws.close()

        threading.Thread(target=send, daemon=True).start()
        for frame in ws:
            require(isinstance(frame, str))
            data = json.dumps(json.loads(frame), ensure_ascii=False, separators=(",", ":"))
            sys.stdout.buffer.write(data.encode("utf-8") + b"\n")
            sys.stdout.buffer.flush()


if __name__ == "__main__":
    try:
        run()
    except Exception:
        sys.exit(3)
