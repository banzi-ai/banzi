"""Bind the requesting member's verified skill to an operator-installed provider."""

from pathlib import Path
import installed_skills
from native import Rejected
from team import allowed, ensure


def trusted(skill, source):
    if not isinstance(skill, str) or not installed_skills.registered(skill):
        return False
    local = Path.home() / ".codex" / "skills"
    expected = local / skill / "SKILL.md"
    if not isinstance(source, (str, Path)) or Path(source) != expected:
        return False
    try:
        return expected == allowed(local, expected)
    except (OSError, ValueError, RuntimeError, Rejected):
        return False


def operations(skill):
    client = installed_skills.entry(skill)
    if client:
        return dict(client.operations(skill))
    if not installed_skills.has(skill, "sites.json"):
        return {}
    return {
        "sites": "查询此技能的网站快捷入口。由 Codex 直接运行 ego-browser nodejs，在本会话专属空间操作网页。"
    }


def invoke(skill, operation, args, workspace, *, team, bridge, profile, confirm):
    ensure(operation in operations(skill))
    client = installed_skills.entry(skill)
    if client:
        return client.invoke(
            skill,
            operation,
            args,
            workspace,
            team=team,
            bridge=bridge,
            profile=profile,
            confirm=confirm,
        )
    import scoped_browser

    ensure(operation == "sites" and not args)
    confirm()
    source = Path.home() / ".codex" / "skills" / skill / "SKILL.md"
    return dict(sites=scoped_browser.business_sites({"business": {skill: str(source)}}))
