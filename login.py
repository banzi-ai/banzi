"""Confirm a local browser on the interactive desktop without exposing credentials."""

import ctypes
import json
import re
import subprocess
import sys
import threading
import time

from settings import language


def confirm(port, challenge):
    if (
        not isinstance(port, int)
        or not 1 <= port <= 65535
        or not re.fullmatch("[0-9]{6}", challenge)
    ):
        return False
    if language() == "en":
        title = "Banzi · Local sign-in"
        message = (
            f"Allow this browser to sign in as the owner?\n\n"
            f"Check the code on the page you opened at 127.0.0.1:{port}\n\n"
            f"       {challenge}\n\n"
            "This grants access to connected data, chats and tasks. "
            "Decline if you did not start this sign-in or the code differs."
        )
        cancel, allow = "Cancel", "Allow"
    else:
        title = "班子 · 本机登录"
        message = (
            f"是否允许此浏览器以班长身份使用本机班子？\n\n"
            f"请核对自己刚打开的 127.0.0.1:{port} 页面显示的数字\n\n"
            f"       {challenge}\n\n"
            "确认后可查看全部已接入的数据和会话，并下达任务。"
            "若没有主动登录或数字不同，请拒绝。"
        )
        cancel, allow = "取消", "允许"
    if sys.platform == "win32":
        # MB_YESNO | MB_ICONQUESTION | MB_DEFBUTTON2 | MB_SETFOREGROUND
        return ctypes.windll.user32.MessageBoxW(None, message, title, 0x10124) == 6
    if sys.platform == "darwin":
        # Feed only our own strings and validated numbers to the script over
        # stdin. Timeout, dismissal and the default button all deny access.
        prompt = json.dumps(message, ensure_ascii=False)
        script = (
            f'set answer to display dialog {prompt} with title "{title}" '
            f'buttons {{"{cancel}", "{allow}"}} default button 1 cancel button 1 giving up after 75\n'
            f'if (gave up of answer) is false and (button returned of answer) is "{allow}" then return "approved"\n'
        )
        result = subprocess.run(
            ["/usr/bin/osascript", "-"],
            input=script.encode("utf8"),
            capture_output=True,
            timeout=85,
        )
        return result.returncode == 0 and result.stdout.strip() == b"approved"
    return False


class DesktopLogin:
    def __init__(self):
        self.lock = threading.Lock()
        self.next_attempt = 0

    def approve(self, port, value):
        if (
            not isinstance(value, bytes)
            or not re.fullmatch(rb"[0-9]{6}", value)
            or not self.lock.acquire(False)
        ):
            return False
        try:
            now = time.monotonic()
            if now < self.next_attempt:
                return False
            self.next_attempt = now + 5
            return confirm(port, value.decode("ascii")) and time.monotonic() - now < 90
        except (OSError, AttributeError, subprocess.SubprocessError):
            return False
        finally:
            self.lock.release()
