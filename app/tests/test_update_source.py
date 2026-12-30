"""Offline fixtures only, including simulated GitHub asset redirects."""

import hashlib
import io
import json
import os
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
import zipfile

import update_source as source


VERSION = "0.2.0-alpha.21"
ORIGIN = "https://github.com/banzi-ai/banzi/releases/download/"
SIGNED = (
    "https://release-assets.githubusercontent.com/example?signature=private-fixture"
)


class Response(io.BytesIO):
    status = 200

    def __init__(self, body, url=source._RELEASES):
        super().__init__(body)
        self.url = url
        self.headers = {"Content-Length": str(len(body))}

    def geturl(self):
        return self.url


def row(version=VERSION):
    name = "Banzi-Community-" + version + ".zip"
    return dict(
        tag_name="v" + version,
        draft=False,
        prerelease="-" in version,
        assets=[
            dict(
                name=name,
                size=100,
                digest="sha256:" + "a" * 64,
                state="uploaded",
                browser_download_url=ORIGIN + "v" + version + "/" + name,
            )
        ],
    )


def package():
    libs = {"example": "1.0.0"}
    root = dict(name="banzi-community", version=VERSION, dependencies=libs)
    dep = dict(
        resolved="https://registry.npmjs.org/example/-/example-1.0.0.tgz",
        integrity="sha512-fixture",
    )
    lock = dict(
        root, lockfileVersion=3, packages={"": root, "node_modules/example": dep}
    )
    files = dict.fromkeys(source._REQUIRED, "# app")
    files["package.json"] = json.dumps(root)
    files["package-lock.json"] = json.dumps(lock)
    files["settings.py"] = f'VERSION = "{VERSION}"\n'
    files["guides/sample/牛.md"] = "示例"
    files[".gitignore"] = "node_modules"
    return files


def bundle(files, *, prefix="Banzi-Community-" + VERSION, symlink=None):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        for name, content in files.items():
            item = zipfile.ZipInfo(prefix + "/" + name)
            if name == symlink:
                item.create_system = 3
                item.external_attr = 0o120777 << 16
            archive.writestr(item, content)
    raw = buf.getvalue()
    return source.Release(VERSION, hashlib.sha256(raw).hexdigest(), len(raw)), raw


def redirect(url):
    return HTTPError(
        "https://github.com", 302, "redirect", {"Location": url}, io.BytesIO()
    )


class UpdateSourceTests(unittest.TestCase):
    def setUp(self):
        self.open = self.enterContext(
            patch.object(source, "build_opener")
        ).return_value.open
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.target = self.temp / "next"

    def latest(self, rows, current="0.2.0-alpha.9"):
        self.open.return_value = Response(json.dumps(rows).encode())
        return source.latest(current)

    def test_official_manifest_for_rate_limited_networks(self):
        body = dict(version=VERSION, digest="a" * 64, size=100)

        def check(row, current="0.1.0"):
            limited = HTTPError(source._RELEASES, 403, "limited", {}, io.BytesIO())
            self.open.side_effect = [
                limited,
                Response(json.dumps(row).encode(), source._MANIFEST),
            ]
            return source.latest(current)

        self.assertEqual(check(body).version, VERSION)
        self.assertEqual(self.open.call_args.args[0].full_url, source._MANIFEST)
        self.assertIsNone(check(body, VERSION))
        for bad in [
            dict(body, url="https://example.invalid"),
            dict(body, size=-2),
            dict(body, digest=""),
            dict(body, version="../x"),
        ]:
            with self.assertRaises(source.UpdateError):
                check(bad)

    def test_order_published_stable_and_alpha(self):
        versions = [
            "0.2.0-alpha.9",
            "0.2.0-alpha.10",
            VERSION,
            "0.2.0",
            "0.2.1-alpha.1",
            "1.0.0",
        ]
        for i, left in enumerate(versions):
            for j, right in enumerate(versions):
                self.assertEqual(source.higher(left, right), i > j)
        for bad in ["0.2", "0.2.0-beta.1", "0.2.0-alpha.01", "v0.2.0", "1.0.0\n", None]:
            with self.assertRaises(source.UpdateError):
                source.higher(bad, VERSION)
        self.assertFalse(self.open.called)
        releases = [
            row("0.2.0-alpha.10"),
            dict(row("9.0.0"), draft=True),
            row(),
            row("0.2.0-rc.1"),
            dict(row("4.0.0"), tag_name="4.0.0"),
        ]
        selected = self.latest(releases)
        self.assertEqual(selected.version, VERSION)
        self.assertEqual(selected.digest, "a" * 64)
        self.assertEqual(selected.url, row()["assets"][0]["browser_download_url"])
        self.assertEqual(
            self.open.call_args.args[0].full_url,
            "https://api.github.com/repos/banzi-ai/banzi/releases?per_page=100",
        )
        self.assertGreater(self.open.call_args.kwargs["timeout"], 0)
        self.assertIsNone(self.latest(releases, VERSION))
        self.assertIsNone(self.latest(releases, "0.2.0"))
        self.assertEqual(self.latest([row("0.2.0")] + releases).version, "0.2.0")

    def test_require_official_unique_matching_asset_and_digest(self):
        original = row()
        item = original["assets"][0]
        for changes in [
            {
                "browser_download_url": item["browser_download_url"].replace(
                    "github.com", "github.com.invalid"
                )
            },
            {
                "browser_download_url": item["browser_download_url"].replace(
                    "banzi-ai", "example"
                )
            },
            {"browser_download_url": item["browser_download_url"] + "?token=hidden"},
            {"digest": None},
            {"digest": "sha256:" + "g" * 64},
            {"digest": "sha1:" + "b" * 40},
            {"size": 0},
            {"size": True},
            {"size": source._MAX_ZIP + 1},
            {"state": "new"},
            {"name": "Banzi-Community-0.2.0.zip"},
        ]:
            with self.subTest(changes=changes), self.assertRaises(source.UpdateError):
                self.latest([dict(original, assets=[dict(item, **changes)])])
        for bad in [
            dict(original, prerelease=False),
            dict(original, assets=[item, item]),
        ]:
            with self.assertRaises(source.UpdateError):
                self.latest([bad])

    def test_verified_download_and_flattened_commands(self):
        files = package()
        release, body = bundle(files)
        self.open.side_effect = [redirect(SIGNED), Response(body, SIGNED)]
        source.fetch(release, self.target)
        self.assertEqual(
            [c.args[0].full_url for c in self.open.call_args_list],
            [release.url, SIGNED],
        )
        for name, content in files.items():
            self.assertEqual((self.target / name).read_text(encoding="utf8"), content)
        if os.name != "nt":
            self.assertTrue(os.access(self.target / "Start-Mac.command", os.X_OK))
        with self.assertRaises(source.UpdateError):
            source.fetch(release, self.target)
        self.assertEqual(self.open.call_count, 2)
        self.assertTrue((self.target / "launch.py").exists())

    def test_slow_archive_and_bounded_metadata_deadlines(self):
        body = b"a" * (4 * 1024 * 1024)
        for exact, elapsed, allowed in [(True, 123, True), (True, 129, False), (False, 21, False)]:
            self.open.side_effect = [Response(body, SIGNED)]
            clock = iter([0, 0])
            with self.subTest(exact=exact, elapsed=elapsed), patch.object(
                source.time, "monotonic", side_effect=lambda: next(clock, elapsed)
            ):
                out = io.BytesIO()
                if allowed:
                    digest = source._download(SIGNED, out, len(body), exact=exact)
                    self.assertEqual(digest, hashlib.sha256(body).hexdigest())
                else:
                    with self.assertRaises(ValueError):
                        source._download(SIGNED, out, len(body), exact=exact)

    def test_limit_reads_and_fail_closed_on_redirect(self):
        release, body = bundle(package())
        for url in [
            SIGNED.replace("https:", "http:"),
            SIGNED.replace(".com/", ".com.invalid/"),
            "https://objects.githubusercontent.com@evil.invalid/anything",
            "file:///local",
        ]:
            self.open.reset_mock()
            self.open.side_effect = [redirect(url)]
            with self.assertRaises(source.UpdateError) as caught:
                source.fetch(release, self.target)
            self.assertNotIn("private-fixture", str(caught.exception))
            self.assertEqual(self.open.call_count, 1)
        for corrupt in [body[:-1], body + b"x", b"x" + body[1:]]:
            response = Response(corrupt, release.url)
            response.headers.clear()
            self.open.side_effect = [response]
            with self.assertRaises(source.UpdateError):
                source.fetch(release, self.target)
            self.assertFalse(self.target.exists())
        self.open.side_effect = [redirect(SIGNED)]
        with self.assertRaises(source.UpdateError):
            source.latest(VERSION)
        self.open.side_effect = TimeoutError("private-fixture")
        with self.assertRaises(source.UpdateError) as caught:
            source.fetch(release, self.target)
        self.assertNotIn("private-fixture", str(caught.exception))

    def reject_bundle(self, files, **kwargs):
        release, body = bundle(files, **kwargs)
        self.open.return_value = Response(body, release.url)
        with self.assertRaises(source.UpdateError) as caught:
            source.fetch(release, self.target)
        self.assertNotIn(str(self.temp), str(caught.exception))
        self.assertEqual(list(self.temp.iterdir()), [])

    def test_reject_archive_aliases_links_and_local_data(self):
        for name in (
            "../other.py",
            "docs/../../outside.py",
            "docs//script.py",
            "docs/./script.py",
            "/absolute.py",
            "bad\\name.py",
            "file:stream.py",
            "NUL.py",
            "Launch.py",
            "工作区/chats.json",
            ".private/state.db",
            "node_modules/pkg/index.js",
            ".codex-community/auth.json",
            "auth.json",
            "desktop-rules.txt",
            "installed_skills.sha256",
            "registry.json",
            "skills/sample/.local-api/sites.json",
            "docs/.env",
        ):
            with self.subTest(name=name):
                self.reject_bundle({**package(), name: "bad"})
        self.reject_bundle(package(), symlink="launch.py")
        self.reject_bundle(package(), prefix="wrong-version")
        with patch.object(source, "_MIB", 1):
            self.reject_bundle(package())

    def test_reject_inconsistent_installation(self):
        files = package()
        del files["launch.py"]
        self.reject_bundle(files)
        self.reject_bundle(dict(package(), **{"launch.py": ""}))
        self.reject_bundle(dict(package(), **{"settings.py": 'VERSION = "1.0.0"'}))
        for part in ("package.json", "package-lock.json"):
            files = package()
            files[part] = files[part].replace(VERSION, "1.0.0")
            self.reject_bundle(files)
        for old, bad in [
            ("registry.npmjs.org/", "registry.npmjs.org.invalid/"),
            ("sha512-", "sha1-"),
            ("node_modules/example", "node_modules/../other"),
        ]:
            files = package()
            files["package-lock.json"] = files["package-lock.json"].replace(old, bad)
            self.reject_bundle(files)

    def test_shared_runtime_is_complete_in_installs_and_updates(self):
        release = runpy.run_path(str(Path(__file__).resolve().parents[2] / "tools" / "release.py"))
        runtime = {"shared_" + n + ".py" for n in ("desktop", "gateway", "install", "scope", "transport")}
        self.assertTrue(runtime <= set(release["APP_FILES"]))
        self.assertTrue(runtime <= source._REQUIRED)
        for name in runtime:
            with self.subTest(name=name):
                files = package()
                del files[name]
                self.reject_bundle(files)
                self.reject_bundle({**files, name: ""})
