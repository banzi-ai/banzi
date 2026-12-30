"""Select a Codex session for this installation without importing ChatGPT tokens."""

import hashlib
import json
import os
import re
import tomllib
from contextlib import contextmanager
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from settings import tr


_API = "BANZI_PROVIDER_API_KEY"
_DEFAULT = "https://api.openai.com/v1"
_current = None
_local = None
_legacy = None
_source = None


def active():
    return _current


def source_home():
    """Origin of the local account or provider configuration for this session."""
    return _source


def _bound_home(dedicated, binding):
    if binding is None:
        return None
    root, home = binding
    if root != dedicated or not home.is_dir() or home.resolve(strict=True) != home:
        raise RuntimeError(tr("Codex 工作区不匹配。", "Codex workspace mismatch."))
    return home


def local_home(dedicated):
    """Local Codex history only. Legacy API teams have a different history."""
    return _bound_home(dedicated, _local)


def execution_home(dedicated):
    """Verified history root, independent of the provider's configuration location."""
    return _bound_home(dedicated, _legacy) if _legacy is not None else local_home(dedicated)


@dataclass(frozen=True)
class Provider:
    url: str
    model: str
    effort: str
    key: str = field(repr=False)
    variable: str = ""

    @property
    def custom(self):
        return self.url != _DEFAULT

    def apply(self, args, env):
        # Use a separate provider ID. The built-in app-server login can ignore
        # OPENAI_API_KEY. Never put a bearer token on the command line.
        fields = dict(name="Banzi API", base_url=self.url, wire_api="responses")
        if self.key:
            fields["env_key"] = _API
            env[_API] = self.key
        spec = ", ".join(
            k + "=" + json.dumps(v, ensure_ascii=False) for k, v in fields.items()
        )
        args.extend(
            [
                "-c",
                'model_provider="banzi_api"',
                "-c",
                "model_providers.banzi_api={" + spec + "}",
                "-c",
                'shell_environment_policy.exclude=["' + _API + '"]',
            ]
        )
        if self.model:
            args.extend(["-c", "model=" + json.dumps(self.model, ensure_ascii=False)])
        if self.custom and not self.effort:
            args.extend(["-c", 'model_reasoning_summary="none"'])


def _document(home, filename, parser):
    path = home / filename
    try:
        if not path.is_file():
            return {}
        if path.stat().st_size > 4 * 1024 * 1024:
            raise ValueError
        data = parser(path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise ValueError
        return data
    except (OSError, ValueError, RecursionError):
        # Parse errors can contain the offending line, including credentials.
        raise RuntimeError(
            tr(
                "本机 Codex 配置无法读取，请检查配置后重试。",
                "Cannot read the local Codex configuration. Check it and retry.",
            )
        ) from None


def _config(home):
    config = _document(home, "config.toml", tomllib.loads)
    profile = config.get("profile")
    if profile:
        if not isinstance(profile, str) or not re.fullmatch(r"[\w.-]+", profile):
            raise ValueError
        overrides = _document(home, profile + ".config.toml", tomllib.loads)
        if not overrides:
            overrides = config.get("profiles", {}).get(profile)
        if not isinstance(overrides, dict):
            raise ValueError
        config = {**config, **overrides}
    return config


def _file_key(auth):
    if auth.get("auth_mode") not in (None, "apikey", "api_key") or auth.get("tokens"):
        return ""
    return auth.get("OPENAI_API_KEY") or ""


def _missing():
    return RuntimeError(
        tr(
            "未找到所选 API 的密钥。请在本机 Codex 或启动班子的环境中配置对应密钥。",
            "Set the selected API key in local Codex or its environment variable before starting Banzi.",
        )
    )


def _detect(home, dedicated, mode):
    if mode == "login":
        return None
    if mode not in {"auto", "api"} or not home.is_absolute():
        raise ValueError
    config = _config(home)
    name = config.get("model_provider", "openai")
    custom = name != "openai"
    provider = config.get("model_providers", {}).get(name, {}) if custom else {}
    if not isinstance(provider, dict) or not isinstance(
        provider.get("requires_openai_auth", False), bool
    ):
        raise ValueError
    if custom and not provider.get("base_url"):
        raise RuntimeError(
            tr(
                "找不到所选 Codex 提供商的 base_url。请检查本机配置。",
                "Missing base_url for the selected Codex provider. Check the local configuration.",
            )
        )
    url = (
        provider.get("base_url")
        if custom
        else config.get("openai_base_url") or os.getenv("OPENAI_BASE_URL") or _DEFAULT
    )
    if not isinstance(url, str) or any(c.isspace() or c in "\\?#" for c in url):
        raise ValueError
    endpoint = urlsplit(url)
    local = endpoint.hostname in ("127.0.0.1", "::1", "localhost")
    if (
        not endpoint.hostname
        or endpoint.username is not None
        or endpoint.port == 0
        or not (endpoint.scheme == "https" or (endpoint.scheme == "http" and local))
    ):
        raise ValueError
    variable = provider.get("env_key", "")
    if variable:
        if not re.fullmatch(
            r"[A-Za-z_][A-Za-z0-9_]*", variable
        ) or variable.upper() in {
            "HOME",
            "PATH",
            "USERPROFILE",
            "SYSTEMROOT",
            "LOCALAPPDATA",
            "APPDATA",
            "CODEX_HOME",
            "TEMP",
            "TMP",
            "TMPDIR",
            "WINDIR",
            "COMSPEC",
            "BANZI_MODEL",
            "BANZI_LANG",
            "BANZI_ALLOW_GUESTS",
            "BANZI_SHARED_DESKTOP",
            "OPENAI_BASE_URL",
        }:
            raise ValueError
        key = os.environ.get(variable)
        if not key:
            raise _missing()
    elif provider.get("experimental_bearer_token"):
        key = provider["experimental_bearer_token"]
    elif not custom or provider.get("requires_openai_auth") or (mode == "api" and not local):
        auth = _document(home, "auth.json", json.loads)
        if (mode == "auto" and not custom and not config.get("openai_base_url")
                and not os.getenv("OPENAI_BASE_URL") and config.get("forced_login_method") != "api"
                and (auth.get("tokens") or auth.get("auth_mode") == "chatgpt")):
            return None
        saved = _file_key(auth)
        supplied_name = "OPENAI_API_KEY" if os.getenv("OPENAI_API_KEY") else "CODEX_API_KEY"
        supplied = os.getenv(supplied_name)
        # Pair a configured proxy with its own stored credentials. An endpoint
        # from the environment must never receive an unrelated saved key.
        from_env = not custom and not config.get("openai_base_url") and url != _DEFAULT
        if saved and not from_env:
            key = saved
        else:
            key = supplied
            variable = supplied_name
        if not key:
            if mode == "api" or custom or url != _DEFAULT:
                raise _missing()
            return None
    else:
        key = ""

    if provider.get("wire_api", "responses") != "responses" or any(
        provider.get(k)
        for k in (
            "auth",
            "gateway_oauth",
            "aws",
            "http_headers",
            "env_http_headers",
            "query_params",
        )
    ):
        raise RuntimeError(
            tr(
                "此配置需要额外认证或协议。请使用支持 Responses 的 Bearer API。",
                "This configuration requires additional authentication or protocol support. Use a Responses endpoint with bearer auth.",
            )
        )
    if not key and not local:
        raise _missing()
    model = os.getenv("BANZI_MODEL") or config.get("model", "")
    effort = (
        config.get("model_reasoning_effort", "")
        if model == config.get("model", "")
        else ""
    )
    if not all(isinstance(s, str) and s.isprintable() for s in (model, effort, key)):
        raise ValueError
    if key and (key in url or key in model):
        raise ValueError
    if effort not in (
        "",
        "none",
        "minimal",
        "low",
        "medium",
        "high",
        "xhigh",
        "max",
        "ultra",
    ):
        raise ValueError
    return Provider(url.rstrip("/"), model, effort, key, variable)


def detect(home, dedicated, mode):
    try:
        return _detect(home, dedicated, mode)
    except (AttributeError, TypeError, ValueError, UnicodeError):
        raise RuntimeError(
            tr(
                "Codex 的 API 配置无效。请检查模型、密钥来源和 HTTPS 或本机回环地址。",
                "Invalid Codex API configuration. Check model, key source and HTTPS or loopback URL.",
            )
        ) from None


def _fingerprint(path):
    return hashlib.sha256(os.fsencode(os.path.normcase(path))).hexdigest().encode()


def _home_error():
    return RuntimeError(tr(
        "为保留原对话，请使用原来的 Codex 工作目录。班子没有迁移或重建会话。",
        "Use the original Codex home to keep your chats. Banzi did not move or recreate any conversations.",
    ))


def _marker(dedicated):
    """A stored history location must never silently follow a link or be replaced."""
    folder = dedicated.parent / ".private"
    marker = folder / "local-codex.sha256"
    if folder.resolve() != folder:
        raise _home_error()
    if not os.path.lexists(marker):
        return marker, None
    if (marker.resolve() != marker or marker.is_symlink() or not marker.is_file()
            or marker.stat().st_nlink != 1 or marker.stat().st_size != 64):
        raise _home_error()
    value = marker.read_bytes()
    if not re.fullmatch(rb"[0-9a-f]{64}", value):
        raise _home_error()
    return marker, value


def pin_local_home(dedicated):
    """Only pin a validated execution directory after the dependency checks."""
    path = execution_home(dedicated)
    if path is None:
        return
    marker, pinned = _marker(dedicated)
    expected = _fingerprint(path)
    if pinned is None:
        with marker.open("xb") as out:
            out.write(expected)
        _, pinned = _marker(dedicated)
    if pinned != expected:
        raise _home_error()


def _history_root(home, dedicated, mode):
    # A pre-marker API installation stored its Codex history here. Its team
    # DB may contain thread IDs even when sessions are currently unloaded.
    marker, pinned = _marker(dedicated)
    if pinned is not None:
        if pinned == _fingerprint(home):
            if not home.is_dir():
                raise _home_error()
            return home
        if pinned != _fingerprint(dedicated):
            raise _home_error()
        legacy = True
    else:
        legacy = (
            os.path.lexists(marker.parent / "state.sqlite")
            or any(os.path.lexists(dedicated / f) for f in ("sessions", "archived_sessions", "history.jsonl"))
            or any(dedicated.glob("state_*.sqlite"))
        )
    if legacy:
        if not dedicated.is_dir() or dedicated.resolve(strict=True) != dedicated:
            raise _home_error()
        # A pre-marker folder with its own login may belong to a different
        # account. Never inspect that credential or infer consent from a
        # machine-wide API key. Only an explicit API selection can bind it.
        if pinned is None and mode != "api" and os.path.lexists(dedicated / "auth.json"):
            raise RuntimeError(tr(
                "旧会话目录中有登录资料，已保留原历史和绑定。核实原来使用的 API 后可用 --auth api 启动。",
                "The old history has a sign-in file. History and bindings are intact. "
                "Verify the original API before starting with --auth api.",
            ))
        return dedicated
    return home


def _select(home, dedicated, mode, probe):
    if not home.is_absolute() or not dedicated.is_absolute() or mode not in {"auto", "api", "login"}:
        raise _home_error()
    home = home.resolve()
    if (home.is_relative_to(dedicated.parent) or dedicated.resolve() != dedicated
            or (home.exists() and not home.is_dir())):
        raise _home_error()
    history = _history_root(home, dedicated, mode)
    legacy = history == dedicated
    try:
        config = _config(home)
    except (AttributeError, TypeError, ValueError):
        raise RuntimeError(tr("请检查本机 Codex 配置。", "Check the local Codex configuration.")) from None

    api_configured = (
        config.get("model_provider", "openai") != "openai"
        or config.get("openai_base_url")
        or os.getenv("OPENAI_BASE_URL")
        or config.get("forced_login_method") == "api"
    )
    # A stray shell key alone cannot take over an ordinary ChatGPT session.
    # A legacy API store never switches to the local ChatGPT account.
    if (not legacy and mode != "api" and not api_configured
            and not config.get("chatgpt_base_url") and home.is_dir()
            and probe is not None and probe(home)):
        return home, history, None

    # Existing API histories can have only an environment key while the
    # ordinary desktop at the source location is signed in to ChatGPT.
    # Honor this API route without importing a desktop token or assigning
    # an ambient credential to an unrelated configured provider.
    if (legacy and mode == "auto" and not api_configured
            and (os.getenv("OPENAI_API_KEY") or os.getenv("CODEX_API_KEY"))):
        mode = "api"
    selected = detect(home, dedicated, mode)
    if selected is None:
        if legacy:
            raise RuntimeError(tr(
                "请恢复原来的 API 配置后再启动班子。已保留原历史和绑定。",
                "Restore the original API configuration to start Banzi. History and bindings are preserved.",
            ))
        raise RuntimeError(tr(
            "请在本机 Codex 登录 ChatGPT，或配置可用的 API 后再启动班子。",
            "Sign in to ChatGPT in local Codex or configure an API, then start Banzi.",
        ))
    if not home.exists():
        # A key-only first install may not have opened Codex yet.
        home.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not home.is_dir() or home.resolve(strict=True) != home:
        raise _home_error()
    return home, history, selected


@contextmanager
def session(home, dedicated, mode, *, probe=None):
    """One local server per process. Exclude API keys from unrelated children."""
    global _current, _local, _legacy, _source
    source, history, selected = _select(home, dedicated, mode, probe)
    names = {"OPENAI_API_KEY", "CODEX_API_KEY", _API}
    if selected and selected.variable:
        names.add(selected.variable)
    removed = {k: os.environ.pop(k) for k in names if k in os.environ}
    previous = _current, _local, _legacy, _source
    _current, _source = selected, source
    _local = (dedicated, history) if history == source else None
    _legacy = (dedicated, history) if history == dedicated else None
    try:
        yield selected
    finally:
        _current, _local, _legacy, _source = previous
        os.environ.update(removed)
