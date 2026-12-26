"""Run installed business operations for a verified Feishu DM or active group mention."""

import hmac
import json
import re
import threading
from pathlib import Path

import settings
import skill_api_tool
from team import ensure, sender_context

_CAPACITY = threading.BoundedSemaphore(8)


def dispatch(team, bridge, profile, nonce, op, request, *, browser, clients):
    """Use server-side binding data only. A chat cannot supply identity or transport."""
    ensure(settings.is_guest_enabled() and settings.valid_profile(profile))
    ensure(isinstance(nonce, str) and re.fullmatch(r"[a-f0-9]{64}", nonce))
    ensure(skill_api_tool._valid(op, request))
    skill, operation, args = (request[k] for k in ("skill", "operation", "args"))

    def identity():
        grant = team.s.get("webgrant:" + profile)
        ensure(grant and hmac.compare_digest(grant["nonce"], nonce))
        data = team.get()
        chat = data["chats"].get(grant["cid"])
        ensure(
            browser.eligible(data, chat, grant) and chat["verifiedProfile"] == profile
        )
        member = data["members"][chat["member"]]
        source = member.get("business", {}).get(skill)
        # A portable workflow never activates a local API adapter by name.
        ensure(source and ".referrals" not in Path(source).parts and clients.trusted(skill, source))
        pipe = bridge.pipes.get(chat["member"])
        ensure(pipe is not None)
        return grant, chat, source, pipe

    def confirm(binding):
        grant, chat, source, pipe = binding
        ensure(identity() == binding)
        dm = sender_context(team.s, team.get(), chat)
        ensure(pipe.call("access", timeout=8, **dm).get("ok") is True)
        ensure(identity() == binding)

    ensure(_CAPACITY.acquire(blocking=False))
    try:
        binding = identity()
        confirm(binding)
        catalog = clients.operations(skill)
        if operation == "list":
            return dict(skill=skill, operations=catalog)
        ensure(operation in catalog)
        # The adapter chooses the registered endpoint, credentials and file roots.
        # Do not retry mutations on transport failure or ambiguous receipts.
        result = clients.invoke(
            skill,
            operation,
            args,
            Path(binding[1]["cwd"]),
            team=team,
            bridge=bridge,
            profile=profile,
            confirm=lambda: confirm(binding),
        )
        confirm(binding)
        output = dict(result=result)
        encoded = json.dumps(output, ensure_ascii=False, allow_nan=False).encode("utf8")
        ensure(len(encoded) < 2 * 1024 * 1024 and nonce.encode() not in encoded)
        return output
    finally:
        _CAPACITY.release()
