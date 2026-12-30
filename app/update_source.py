"""Check public Banzi releases and stage a verified standalone archive."""

import ast
from dataclasses import dataclass
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
import zipfile


_REPO = "banzi-ai/banzi"
_RELEASES = "https://api.github.com/repos/" + _REPO + "/releases?per_page=100"
_MANIFEST = "https://raw.githubusercontent.com/" + _REPO + "/main/tools/latest.json"
_ASSET_HOSTS = {"release-assets.githubusercontent.com", "objects.githubusercontent.com"}
_NUM = r"(0|[1-9][0-9]{0,8})"
_VERSION = re.compile(r"\.".join([_NUM] * 3) + r"(?:-alpha\." + _NUM + r")?")
_MIB = 1024 * 1024
_MAX_ZIP = 64 * _MIB
_REQUIRED = frozenset(
    """
launch.py settings.py team.py native.py site_app.py bridge.py codex_runtime.py
live_units.py local_units.py updater.py update_source.py messages.py template.md
extensions.py ego_recovery.py ego_recovery.mjs installed_skills.py guest_config.py space_service.py
shared_desktop.py shared_gateway.py shared_install.py shared_scope.py shared_transport.py
shared_macos.py shared_mac_route.py mac_dependencies.py
ui.js index.html package.json package-lock.json Start-Windows.cmd Start-Mac.command
requirements-macos.txt
""".split()
)


class UpdateError(RuntimeError):
    """Safe to display. Never expose exception details or signed URL parameters."""


def _require(condition):
    if not condition:
        raise ValueError


def _order(version):
    match = isinstance(version, str) and _VERSION.fullmatch(version)
    if not match:
        raise UpdateError("Invalid release version.")
    major, minor, patch, alpha = match.groups()
    return int(major), int(minor), int(patch), alpha is None, int(alpha or 0)


def higher(a: str, b: str) -> bool:
    return _order(a) > _order(b)


@dataclass(frozen=True)
class Release:
    version: str
    digest: str
    size: int

    @property
    def name(self):
        return f"Banzi-Community-{self.version}.zip"

    @property
    def url(self):
        return (
            f"https://github.com/{_REPO}/releases/download/v{self.version}/{self.name}"
        )

    def validate(self):
        _order(self.version)
        _require(re.fullmatch("[0-9a-f]{64}", self.digest))
        _require(type(self.size) is int and 0 < self.size <= _MAX_ZIP)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        # Check the signed destination before opening it, not just after the fact.
        return None


def _download(url, output, limit, *, exact=False):
    client = build_opener(_NoRedirect())
    # Allow a slow transfer while keeping the short per-read stall timeout.
    # Only an archive with a known exact size gets the longer deadline.
    budget = min(900, max(120, limit / (32 * 1024))) if exact else 20
    deadline = time.monotonic() + budget
    digest = hashlib.sha256()
    for _ in range(4):
        left = deadline - time.monotonic()
        _require(left > 0)
        try:
            response = client.open(
                Request(
                    url,
                    headers={
                        "User-Agent": "Banzi-Updater",
                        "Accept-Encoding": "identity",
                    },
                ),
                timeout=min(12, left),
            )
        except HTTPError as exc:
            with exc:
                if not exact and exc.code in (403, 429, 500, 502, 503, 504):
                    raise OSError
                _require(exact and exc.code in (301, 302, 303, 307, 308))
                url = exc.headers["Location"]
                dest = urlsplit(url)
                _require(dest.scheme == "https" and dest.netloc in _ASSET_HOSTS)
            continue
        with response:
            _require(response.status == 200 and response.geturl() == url)
            length = response.headers.get("Content-Length")
            if length is not None:
                length = int(length)
                _require(0 < length <= limit and (not exact or length == limit))
            total = 0
            while True:
                _require(time.monotonic() < deadline)
                chunk = response.read1(min(128 * 1024, limit - total + 1))
                if not chunk:
                    break
                total += len(chunk)
                _require(total <= limit)
                digest.update(chunk)
                output.write(chunk)
            _require(total and (not exact or total == limit))
            _require(length is None or total == length)
            return digest.hexdigest()
    raise ValueError


def latest(current: str) -> Release | None:
    """GitHub's /latest excludes prereleases. Compare published tags numerically."""
    minimum = _order(current)
    try:
        metadata = io.BytesIO()
        try:
            _download(_RELEASES, metadata, 4 * _MIB)
        except OSError:
            # Public API quotas can be shared by an entire office. No GitHub
            # account or token is needed for the published mirror in main.
            metadata = io.BytesIO()
            _download(_MANIFEST, metadata, 1024)
            release = Release(**json.loads(metadata.getvalue()))
            release.validate()
            return release if higher(release.version, current) else None
        rows = json.loads(metadata.getvalue())
        _require(isinstance(rows, list))
        candidates = {}
        for row in rows:
            tag = row.get("tag_name", "")
            if row.get("draft") is not False or not isinstance(tag, str):
                continue
            if not tag.startswith("v") or not _VERSION.fullmatch(tag[1:]):
                continue
            version = tag[1:]
            order = _order(version)
            if order > minimum:
                _require(order not in candidates)
                candidates[order] = row
        if not candidates:
            return None
        row = candidates[max(candidates)]
        version = row["tag_name"][1:]
        _require(row["prerelease"] is ("-alpha." in version))
        (asset,) = [
            a for a in row["assets"] if a["name"] == f"Banzi-Community-{version}.zip"
        ]
        _require(asset["state"] == "uploaded" and asset["digest"].startswith("sha256:"))
        release = Release(version, asset["digest"][7:], asset["size"])
        release.validate()
        _require(asset["browser_download_url"] == release.url)
        return release
    except Exception:
        raise UpdateError("Cannot verify the official release information.") from None


def _check_package(stage, version):
    def read(name):
        return (stage / name).read_text(encoding="utf-8")

    package = json.loads(read("package.json"))
    lock = json.loads(read("package-lock.json"))
    root = lock["packages"][""]
    for item in (package, lock, root):
        _require(item["name"] == "banzi-community" and item["version"] == version)
    _require(
        lock["lockfileVersion"] == 3 and package["dependencies"] == root["dependencies"]
    )
    for name, item in lock["packages"].items():
        if name:
            _require(name.startswith("node_modules/") and not item.get("link"))
            _require(
                all(re.fullmatch(r"@?[\w-][\w.-]*", part) for part in name.split("/"))
            )
            _require(item["resolved"].startswith("https://registry.npmjs.org/"))
            _require(item["integrity"].startswith("sha512-"))
    # Read the version without importing or executing any downloaded module.
    assignments = [
        node.value
        for node in ast.parse(read("settings.py")).body
        if isinstance(node, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "VERSION" for t in node.targets)
    ]
    _require(len(assignments) == 1 and ast.literal_eval(assignments[0]) == version)


def _unpack(source, stage, release):
    prefix = release.name[:-4] + "/"
    seen = set()
    total = 0
    with zipfile.ZipFile(source) as archive:
        _require(len(archive.filelist) <= 1024)
        for info in archive.infolist():
            _require(
                info.orig_filename == info.filename and info.filename.startswith(prefix)
            )
            _require(stat.S_IFMT(info.external_attr >> 16) in (0, stat.S_IFREG))
            _require(not (info.external_attr & 0x400))  # Windows reparse points
            _require(info.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED))
            total += info.file_size
            _require(info.file_size <= 16 * _MIB and total <= 128 * _MIB)
            # The official packager emits only regular files, never directory entries.
            rel = info.filename[len(prefix) :]
            parts = rel.split("/")
            _require(
                len(parts) == 1 or parts[0] in ("avatars", "docs", "guides", "skills")
            )
            for part in parts:
                _require(re.fullmatch(r"[\w.-]{1,128}", part))
                _require(not part.startswith(".") or rel == ".gitignore")
                _require(
                    not part.endswith(".")
                    and part.casefold()
                    not in {
                        "工作区",
                        "node_modules",
                        "auth.json",
                        "desktop-rules.txt",
                        "installed_skills.sha256",
                        ".local-api",
                        "registry.json",
                        "banzi-local",
                        "__pycache__",
                    }
                )
                _require(
                    not re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?", part)
                )
            path = stage.joinpath(*parts)
            _require(
                rel in ("LICENSE", ".gitignore", "requirements-macos.txt")
                or path.suffix
                in {
                    ".py",
                    ".md",
                    ".js",
                    ".mjs",
                    ".cjs",
                    ".json",
                    ".png",
                    ".css",
                    ".html",
                    ".command",
                    ".cmd",
                    ".ps1",
                }
            )
            _require(rel.casefold() not in seen)
            seen.add(rel.casefold())
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as out:
                out.write(archive.read(info))
            if path.suffix == ".command":
                path.chmod(0o755)
    _require(
        all(
            (stage / name).is_file() and (stage / name).stat().st_size
            for name in _REQUIRED
        )
    )
    _check_package(stage, release.version)


def fetch(release: Release, target: Path) -> None:
    """Publish only a complete verified tree, never overlay an existing install."""
    try:
        _require(type(release) is Release)
        release.validate()
        target = Path(target)
        _require(not os.path.lexists(target))
        with tempfile.TemporaryDirectory(dir=target.parent, prefix=".banzi-") as temp:
            stage = Path(temp) / "app"
            with tempfile.TemporaryFile(dir=temp) as stream:
                digest = _download(release.url, stream, release.size, exact=True)
                _require(digest == release.digest)
                stage.mkdir(mode=0o700)
                stream.seek(0)
                _unpack(stream, stage, release)
            _require(not os.path.lexists(target))
            stage.rename(target)
    except Exception:
        raise UpdateError(
            "Cannot download or verify the official update package."
        ) from None
