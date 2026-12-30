"""Build from an explicit source manifest. Never package an installed workspace."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import posixpath
import re
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = """
.gitignore LICENSE README.en.md README.md docs/CONTRIBUTING.md docs/SECURITY.md
docs/browser.md docs/verification.md docs/en.png docs/zh.png
""".split()
MANIFEST.extend(
    f"docs/step-{language}-{i}.png" for language in ("zh", "en") for i in range(1, 4)
)

# Application files keep their relative paths in both source and installed copies.
APP_FILES = """
Demo-Mac.command Demo-Windows.cmd Start-Mac.command Start-Windows.cmd requirements-macos.txt THIRD_PARTY.md
guides/banzi-common/SKILL.md guides/banzi-common/牛.md guides/banzi-common/马.md
guides/banzi-skill-management/SKILL.md guides/banzi-team-operations/SKILL.md guides/ego.md
skills/brief/SKILL.md skills/content-planning/SKILL.md skills/data-analysis/SKILL.md skills/operations/SKILL.md
banzi.png avatars.json feishu-avatars.json bridge.py chat_format.js codex_runtime.py demo.py deputy.py
desktop_steer.ps1 ego.mjs extensions.py feishu.cjs guest_config.py i18n.js index.html install.py isolation.py
ego_recovery.py ego_recovery.mjs
installed_skills.py
forecast.py horse_plans.py launch.py login.py manager.mjs messages.py native.py operations.py package-lock.json package.json plan_reports.py protect.py
register.cjs reviews.py settings.py sidebar.py site_app.py style.css team.py template.md ui.js 启动.ps1
provider_config.py updater.py update_source.py space_guard.py space_guard.mjs space_service.py
shared_desktop.py shared_gateway.py shared_install.py shared_scope.py shared_transport.py
shared_macos.py shared_mac_route.py mac_dependencies.py
""".split()
APP_FILES.extend(["dialogs.py", "referral.py", "banzi_inference.py", "help_updates.py", "local_sidebar.py"])
APP_FILES.extend(["live_units.py", "local_units.py"])
APP_FILES.extend(f"avatars/{i:02d}.png" for i in range(1, 65))
MANIFEST.extend(f"app/{name}" for name in APP_FILES)

# Review these sources for publication, but keep them out of the installation.
REPO_ONLY = """
.github/FUNDING.yml .github/ISSUE_TEMPLATE/bug.yml .github/ISSUE_TEMPLATE/idea.yml .github/workflows/test.yml
tools/release.py tools/latest.json INSTALL.md
""".split()
TEST_FILES = """
test_workspace_ego_guide.py test_dispatcher_recovery.py
test_room_guard.py test_room_batch.py
test_approval_dm.py test_approval_inbound.py test_approval_native.py
__init__.py test_dialogs.py test_banzi_inference.py test_referral.py test_local_sidebar.py test_horse_plans.py test_plan_reports.py test_forecast.py
test_comm_unit.py test_web_unit.py test_task_unit.py test_live_units.py test_local_units.py test_hot_execution.py test_live_supervisor.py
test_recovery_parity.py test_installed_skills.py test_connector_parity.py
test_continuation_audit.py test_archive_duplicate.py test_idle_delivery.py
test_referral_install.py test_portable.py
test_space_guard.py test_space_service.py test_provider_config.py test_history_page.py test_updater.py test_update_source.py
test_shared_native.py test_shared_scope.py test_shared_gateway.py test_shared_install.py
test_mac_scope.py test_mac_gateway.py test_mac_route.py test_mac_startup.py test_mac_workspace.py test_mac_install.py
test_channel.py test_codex_runtime.py test_community.py test_deputy.py test_dispatcher2.py test_ego.cjs
test_incoming.cjs test_markdown.cjs test_media.cjs test_native2.py test_os.py test_outgoing.cjs test_pair_window.py
test_permissions.cjs test_runtime_switch.py test_ui.cjs test_unified_bridge.cjs test_unified_bridge.py
test_unified_runtime.py test_unified_team.py test_unified_web.cjs test_unified_web.py
""".split()
REPO_ONLY.extend(f"app/tests/{name}" for name in TEST_FILES)
PRIVATE = re.compile(
    r"(?i)(?:[A-Z]:[/\\](?:users|codex)[/\\]|[/]Users[/][^/]+/|[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}|cli_[A-Za-z0-9]{12,}|(?:ou|on|om|oc)_[0-9a-f]{18,}|sk-[a-z0-9_-]{25,}|gh[pousr]_[A-Za-z0-9]{28,}|BEGIN [A-Z ]*PRIVATE KEY-----)"
)


def require(ok, name):
    if not ok:
        raise ValueError("Release check failed: " + name)


def source():
    require(
        not any(
            (directory / f).exists()
            for directory in (ROOT, ROOT / "app")
            for f in (".安装标记", "工作区", ".private", "desktop-rules.txt",
                      "installed_skills.sha256", ".local-api", "banzi-local")
        ),
        "use a clean source checkout",
    )
    reviewed = set(MANIFEST + REPO_ONLY)
    require(
        all(not set(rel.split("/")).intersection(
            {".private", ".local-api", "installed_skills.sha256", "banzi-local", "registry.json"}
        ) for rel in reviewed),
        "host files in release manifest",
    )
    require(
        all(
            p.relative_to(ROOT).as_posix() in reviewed
            for directory in (ROOT, ROOT / "app", ROOT / "tools")
            for p in directory.iterdir()
            if p.suffix.lower() in {".py", ".js", ".mjs", ".cjs", ".ps1", ".cmd", ".command"}
        ),
        "unreviewed script in source",
    )
    require(
        all(
            path.name in TEST_FILES or path.name == "__pycache__"
            for path in (ROOT / "app" / "tests").iterdir()
        ),
        "unreviewed file in tests",
    )
    require(len(reviewed) == len(MANIFEST) + len(REPO_ONLY), "duplicate source")
    # The ZIP still opens directly on the launchers, even from a source checkout.
    targets = {rel: rel.removeprefix("app/") for rel in MANIFEST}
    installed = set(targets.values())
    require(len(installed) == len(targets), "duplicate installation path")
    require(
        not any(path.startswith(("tests/", "test_", ".github/", "tools/")) for path in installed),
        "development files in installation",
    )
    payload = {}
    for rel in sorted(MANIFEST + REPO_ONLY):
        p = ROOT / rel
        require(p.is_file() and p.resolve() == p and p.stat().st_nlink == 1, rel)
        raw = p.read_bytes()
        if rel.endswith(".png"):
            require(
                raw.startswith(b"\x89PNG\r\n\x1a\n")
                and not any(
                    chunk in raw for chunk in (b"tEXt", b"eXIf", b"iTXt", b"zTXt")
                ),
                rel,
            )
        else:
            text = raw.decode("utf-8").replace("\r\n", "\n")
            require(not PRIVATE.search(text), rel)
            if rel.endswith(".py"):
                compile(text, rel, "exec")
            if rel in ("README.md", "README.en.md"):
                # The ZIP flattens app/ so the local logo remains available offline.
                text = text.replace('src="app/banzi.png"', 'src="banzi.png"')
            if rel.endswith(".md"):
                for link in re.findall(r"\]\(([^)]+)\)", text):
                    if link.startswith("https://"):
                        continue
                    require((p.parent / link).is_file(), rel)
                    if rel in targets:
                        folder = posixpath.dirname(targets[rel])
                        require(posixpath.normpath(posixpath.join(folder, link)) in installed, rel)
            if rel.endswith(".json"):
                json.loads(text)
            raw = (text.replace("\n", "\r\n") if rel.endswith(".cmd") else text).encode(
                "utf8"
            )
        if rel in targets:
            payload[targets[rel]] = raw
    version = json.loads(payload["package.json"])["version"]
    lock = json.loads(payload["package-lock.json"])
    require(re.fullmatch(r"\d+\.\d+\.\d+(?:-[a-z]+\.\d+)?", version), "version")
    require(
        version == lock["version"] == lock["packages"][""]["version"], "package-lock"
    )
    require(f'VERSION = "{version}"'.encode() in payload["settings.py"], "settings")
    require(
        all(version.encode() in payload[k] for k in ("README.md", "README.en.md")),
        "readme",
    )
    require(payload["LICENSE"].startswith(b"MIT License"), "license")
    for name, item in lock["packages"].items():
        if name:
            require(
                item["resolved"].startswith("https://registry.npmjs.org/")
                and item["integrity"].startswith("sha512-"),
                "dependencies",
            )
    return "Banzi-Community-" + version, dict(sorted(payload.items()))


def check_install(directory, payload):
    """Compare runtime files, never collect private workspaces or local providers."""
    base = Path(directory).resolve(strict=True)
    require(base.is_dir(), "installation directory")
    for name in APP_FILES:
        path = base / name
        require(
            path.resolve(strict=True) == path and path.is_file()
            and path.stat().st_nlink == 1 and path.read_bytes() == payload[name],
            "installation differs from package: " + name,
        )
    for path in base.iterdir():
        if (path.suffix.casefold() in {".py", ".pyw", ".mjs", ".cjs", ".js", ".ps1", ".cmd", ".command"}
                and not path.name.startswith("test_")):
            require(path.name in APP_FILES, "unpackaged runtime script in installation")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--check-install", type=Path, metavar="DIRECTORY",
                        help="check the installed application against the same release payload")
    args = parser.parse_args()
    release, data = source()
    if args.check_install:
        check_install(args.check_install, data)
    if args.check or args.check_install:
        mirror = json.loads((ROOT / "tools/latest.json").read_text("utf8"))
        require(mirror["version"] == release.removeprefix("Banzi-Community-")
                and re.fullmatch("[0-9a-f]{64}", mirror["digest"])
                and mirror["digest"] in (ROOT / "INSTALL.md").read_text("utf8")
                and type(mirror["size"]) is int and mirror["size"] > 0, "update metadata")
        print(release, len(data), "checked")
        return
    directory = ROOT / "dist"
    require(directory.resolve() == directory, "dist")
    directory.mkdir(exist_ok=True)
    out = directory / (release + ".zip")
    with ZipFile(out, "x") as z:
        for rel, raw in data.items():
            info = ZipInfo(release + "/" + rel, (2026, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = (
                0o100755 if rel.endswith(".command") else 0o100644
            ) << 16
            z.writestr(info, raw, compress_type=ZIP_DEFLATED)
    with ZipFile(out) as z:
        require(
            len(z.namelist()) == len(data)
            and z.testzip() is None
            and all(z.read(release + "/" + rel) == raw for rel, raw in data.items()),
            "readback",
        )
    digest = sha256(out.read_bytes()).hexdigest()
    metadata = dict(version=release.removeprefix("Banzi-Community-"),
                    digest=digest, size=out.stat().st_size)
    (directory / "latest.json").write_text(
        json.dumps(metadata, indent=2) + "\n", encoding="utf8", newline="\n"
    )
    print(out.name, len(data), digest)


if __name__ == "__main__":
    main()
