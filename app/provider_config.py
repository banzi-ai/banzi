"""Resolve the selected Codex API provider without sharing its home or sessions."""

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


def active():
    return _current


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
                "Codex 配置无法读取。请检查配置或使用 --auth login 单独登录。",
                "Cannot read the Codex configuration. Check it or use --auth login.",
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
            "未找到所选 API 的密钥。请在启动班子的环境中设置对应密钥，或用 --auth login 单独登录。",
            "No key for the selected API. Set its environment variable or use --auth login.",
        )
    )


def _detect(home, dedicated, mode):
    if mode == "login":
        return None
    if mode == "auto" and (dedicated / "auth.json").is_file():
        # An existing Banzi sign-in wins over ambient credentials.
        return None
    if not home.is_absolute():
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
                "找不到所选 Codex 提供商的 base_url。请检查配置或改用 --auth login。",
                "Missing base_url for the selected Codex provider. Check it or use --auth login.",
            )
        )
    url = (
        provider.get("base_url")
        if custom
        else config.get("openai_base_url") or os.getenv("OPENAI_BASE_URL") or _DEFAULT
    )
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
        }:
            raise ValueError
        key = os.environ.get(variable)
        if not key:
            raise _missing()
    elif provider.get("experimental_bearer_token"):
        key = provider["experimental_bearer_token"]
    elif not custom or provider.get("requires_openai_auth") or mode == "api":
        auth = _document(home, "auth.json", json.loads)
        if mode == "auto" and (
            auth.get("tokens") or auth.get("auth_mode") == "chatgpt"
        ):
            if custom or config.get("openai_base_url"):
                raise _missing()
            return None
        saved = _file_key(auth)
        supplied = os.getenv("OPENAI_API_KEY") or os.getenv("CODEX_API_KEY")
        # Pair a configured proxy with its own stored credentials. An endpoint
        # from the environment must never receive an unrelated saved key.
        if not custom and not config.get("openai_base_url") and url != _DEFAULT:
            key = supplied
        else:
            key = saved or supplied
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
                "此配置需要额外认证或协议。请使用支持 Responses 的 Bearer API，或改用 --auth login。",
                "This configuration needs extra authentication or protocol support. Use a Responses endpoint with bearer auth or --auth login.",
            )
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


@contextmanager
def session(home, dedicated, mode):
    """One local server per process. Exclude API keys from unrelated children."""
    global _current
    selected = detect(home, dedicated, mode)
    names = {"OPENAI_API_KEY", "CODEX_API_KEY", _API}
    if selected and selected.variable:
        names.add(selected.variable)
    removed = {k: os.environ.pop(k) for k in names if k in os.environ}
    _current = selected
    try:
        yield selected
    finally:
        _current = None
        os.environ.update(removed)
