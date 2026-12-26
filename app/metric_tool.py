"""Read-only MCP connector for a single pinned, locally installed provider."""

from pathlib import Path
import json
import re
import sys

HERE = Path(__file__).resolve().parent
_DEFAULT = object()
if __name__ == "__main__":
    sys.path.insert(0, str(HERE))

import installed_skills  # noqa: E402
import settings  # noqa: E402
import skill_api_tool  # noqa: E402


def provider():
    try:
        return installed_skills.provider("metric_tool.py")
    except ValueError:
        # Two providers cannot both own this single read-only endpoint.
        return None


def _client():
    return installed_skills.load(provider(), "metric_tool.py")


def __getattr__(name):
    if name == "NAMES":
        try:
            return _names() if provider() else []
        except Exception:
            return []
    raise AttributeError(name)


def long_read(op, args):
    try:
        return bool(provider() and _client().long_read(op, args))
    except Exception:
        return False


def _names():
    names = list(_client().NAMES)
    if (
        not names
        or not all(
            isinstance(name, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", name)
            for name in names
        )
        or len(set(names)) != len(names)
    ):
        raise ValueError("Invalid named read operations")
    return names


def servers(profile):
    if not settings.is_guest_enabled() or not provider():
        return {}
    return dict(banziread=skill_api_tool.connector(profile, "banziread", _names()))


def read(profile, op=_DEFAULT, args=None):
    if not settings.valid_profile(profile) or not settings.is_guest_enabled():
        raise ValueError()
    client = _client()
    if op is _DEFAULT:
        op = client.TOOL
    if args is None:
        args = {}
    if not isinstance(args, dict) or op not in _names() or not client.valid(op, args):
        raise ValueError()
    timeout = settings.LONG_READ_HTTP_SECONDS if long_read(op, args) else 165
    body = skill_api_tool._post(profile, op, args, timeout, reader=True)
    if (
        isinstance(body, dict)
        and body.get("reason") == "live_timeout"
        and body.get("unavailable") is True
    ):
        raise TimeoutError()
    return client.format_result(op, body)


def respond(request, fetch):
    method = request.get("method")
    if "id" not in request:
        return None
    out = dict(jsonrpc="2.0", id=request["id"])
    p = request.get("params") or {}
    if not isinstance(p, dict):
        return dict(out, error=dict(code=-32602, message="Invalid parameters"))
    if method == "initialize":
        version = p.get("protocolVersion")
        if version not in ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"):
            version = "2025-06-18"
        result = dict(
            protocolVersion=version,
            capabilities=dict(tools={}),
            serverInfo=dict(name="banziread", version="1.0.0"),
        )
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        if not settings.is_guest_enabled() or not provider():
            return dict(out, result=dict(tools=[]))
        client = _client()
        result = dict(tools=client.tools())
        if sorted(t["name"] for t in result["tools"]) != sorted(_names()):
            raise ValueError()
        for t in result["tools"]:
            t["annotations"] = dict(
                readOnlyHint=True,
                destructiveHint=False,
                idempotentHint=True,
                openWorldHint=True,
            )
    elif method == "tools/call":
        op = p.get("name")
        args = p.get("arguments", {})
        if args is None:
            args = {}
        if (
            not settings.is_guest_enabled()
            or not provider()
            or not isinstance(args, dict)
            or op not in _names()
            or not _client().valid(op, args)
        ):
            return dict(out, error=dict(code=-32602, message="不支持该查询或参数"))
        try:
            result = dict(
                content=[
                    dict(
                        type="text",
                        text=json.dumps(fetch(op, args), ensure_ascii=False),
                    )
                ],
                isError=False,
            )
        except TimeoutError:
            text = (
                "实时查询超时。" + _client().RETRY
                if long_read(op, args)
                else "查询超时，未取得有效结果。"
            )
            result = dict(content=[dict(type="text", text=text)], isError=True)
        except Exception:
            result = dict(
                content=[
                    dict(
                        type="text",
                        text="未取得有效结果，核对查询参数和数据来源后重试。缺数不能当作零，不要索取登录凭据。",
                    )
                ],
                isError=True,
            )
    elif method == "resources/list":
        result = dict(resources=[])
    elif method == "resources/templates/list":
        result = dict(resourceTemplates=[])
    elif method == "prompts/list":
        result = dict(prompts=[])
    else:
        return dict(out, error=dict(code=-32601, message="Method not found"))
    return dict(out, result=result)


if __name__ == "__main__":
    if len(sys.argv) != 2 or not settings.valid_profile(sys.argv[1]):
        raise SystemExit(2)
    for line in sys.stdin.buffer:
        try:
            out = respond(
                json.loads(line), lambda op, args: read(sys.argv[1], op, args)
            )
        except Exception:
            out = dict(
                jsonrpc="2.0",
                id=None,
                error=dict(code=-32600, message="Invalid Request"),
            )
        if out is not None:
            sys.stdout.buffer.write(json.dumps(out).encode() + b"\n")
            sys.stdout.buffer.flush()
