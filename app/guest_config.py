"""Expose a verified guest's exact named profile to desktop Codex.

Only the project's private config owns the profile and scoped tools.
The user config is append-only, and only for a missing exact project trust entry.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import threading
import tomllib

BASE = Path(__file__).resolve().parent
_LOCK = threading.RLock()
_TAG = b'# managed by banzi guest-config v1 '
_MISSING = None


class GuestConfigError(ValueError):
    pass


def _check(ok):
    if not ok:
        raise GuestConfigError('班友目录或 Codex 配置冲突，已停止更新')


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _quote(s):
    return json.dumps(s, ensure_ascii=False)


def _regular(path, directory=False):
    info = path.lstat()
    _check(not (getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT))
    _check(stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1)


def _directory(path):
    _check(path.is_absolute() and path.resolve(strict=True) == path)
    for p in (path, *path.parents):
        _regular(p, directory=True)


def _read(path):
    try:
        _regular(path)
    except FileNotFoundError:
        return _MISSING
    return path.read_bytes()


def _toml(raw):
    try:
        return tomllib.loads(raw.decode('utf-8-sig'))
    except (UnicodeError, ValueError, TypeError):
        raise GuestConfigError('无法安全解析 Codex 配置') from None


def _validated(profile):
    cwd = Path(profile['cwd'])
    _check(cwd.parent.parent == BASE / '工作区' / '项目'
           and re.fullmatch('[a-f0-9]{64}', cwd.parent.name)
           and re.fullmatch('(?:[a-f0-9]{32}|deputy)', cwd.name))
    _directory(cwd)
    name = 'banzi_' + _digest(_quote((str(cwd),)).encode())[:16]
    _check(profile['name'] == name)
    args = profile['args']
    prefix = 'permissions.' + name
    _check(len(args) == 8 and args[::2] == ['-c'] * 4 and args[1] == 'windows.sandbox="mxc"'
           and args[3].startswith(prefix + '.filesystem={')
           and args[5] == prefix + '.network.enabled=false'
           and args[7] == 'default_permissions="' + name + '"')
    obj = _toml(args[3].encode())
    fs = obj['permissions'][name]['filesystem']
    _check(isinstance(fs, dict))
    required = {':minimal':'read', str(cwd):'write', str(cwd/'AGENTS.md'):'read',
                str(cwd/'.codex'):'none', str(cwd/'.agents'):'read'}
    _check(required.items() <= fs.items())
    for k, v in fs.items():
        if k in required:
            continue
        p = Path(k)
        _check(v == 'read' and p.is_absolute() and str(p) == k and p.resolve(strict=True) == p
               and p not in cwd.parents and not p.is_relative_to(BASE/'工作区'))
    # Only accept the exact serialization produced by isolation.profile.
    _check(not any("'" in k for k in fs))
    inline = '{' + ','.join("'" + k + "'='" + v + "'" for k, v in fs.items()) + '}'
    _check(args[3] == prefix + '.filesystem=' + inline)
    return cwd, name, inline


def _norm(path):
    return os.path.normcase(os.path.normpath(str(path).removeprefix('\\\\?\\')))


def _trust(raw, cfg, cwd):
    projects = cfg.get('projects', {})
    _check(isinstance(projects, dict))
    exact = [value for key, value in projects.items() if _norm(key) == _norm(cwd)]
    if exact:
        _check(len(exact) == 1 and isinstance(exact[0], dict) and exact[0].get('trust_level') == 'trusted')
        return raw
    line = '\r\n' if b'\r\n' in raw else '\n'
    extra = line.join(['', '[projects.' + _quote(str(cwd)) + ']', 'trust_level = "trusted"', ''])
    result = raw + extra.encode()
    # Reject inline projects, malformed tables or any change to existing settings.
    expected = dict(cfg, projects={**projects, str(cwd):{'trust_level':'trusted'}})
    _check(_toml(result) == expected)
    return result


def _project_config(name, inline, user, servers):
    inherited = user.get('mcp_servers', {})
    _check(isinstance(inherited, dict) and all(isinstance(s, dict) for s in inherited.values()))
    _check(isinstance(user.get('permissions', {}), dict) and name not in user.get('permissions', {}))
    parts = [
        'default_permissions = ' + _quote(name),
        'approvals_reviewer = "auto_review"',
        'approval_policy = {granular={sandbox_approval=false,rules=true,skill_approval=false,request_permissions=false,mcp_elicitations=false}}',
        'web_search = "disabled"',
        '[windows]', 'sandbox = "mxc"',
        '[memories]', 'use_memories = false', 'generate_memories = false',
        '[shell_environment_policy]', 'inherit = "core"',
        '[features]', 'apps = false', 'plugins = false', 'memories = false',
        'multi_agent = false', 'multi_agent_v2 = false',
        '[agents]', 'enabled = false',
        '[permissions.' + name + ']', 'filesystem = ' + inline, 'network.enabled = false',
    ]
    for key in sorted(inherited):
        parts += ['[mcp_servers.' + _quote(key) + ']', 'enabled = false']
    _check(servers is None or isinstance(servers, dict))
    if servers:
        from extensions import approved_servers
        from settings import desktop_tool_seconds
        approved = approved_servers()
        _check(servers.keys() <= approved.keys() and not servers.keys() & inherited.keys())
        python = Path(sys.executable).with_name('python.exe')
        _check(python.is_absolute() and python.is_file() and python.resolve() == python)
        for server in sorted(servers):
            filename, tools = approved[server]
            script = BASE / filename
            expected = dict(command=str(python), args=['-I','-S','-B','-X','utf8',str(script),name],
                            cwd=str(BASE), tool_timeout_sec=desktop_tool_seconds(server), enabled_tools=tools)
            # Approve only these exact scoped tools, never the whole server.
            automatic = {'ego_browser': 'browser', 'banziapi': 'skill_api'}.get(server)
            if automatic:
                _check(tools == [automatic])
                expected['tools'] = {automatic: {'approval_mode': 'approve'}}
            _check(servers[server] == expected)
            _regular(script)
            parts += ['[mcp_servers.' + server + ']', 'enabled = true']
            parts += [k + ' = ' + _quote(v) for k, v in expected.items() if k != 'tools']
            if automatic:
                parts.append('tools.' + automatic + '.approval_mode = "approve"')
    body = ('\n'.join(parts) + '\n').encode()
    _check(_toml(body)['default_permissions'] == name)
    return _TAG + _digest(body).encode() + b'\n' + body


def _replace(path, old, new):
    _directory(path.parent)
    _check(_read(path) == old)
    if new is None:
        path.unlink()
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.banzi-', delete=False) as out:
        tmp = Path(out.name)
        try:
            out.write(new)
            out.flush()
            os.fsync(out.fileno())
        except BaseException:
            out.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        _check(_read(path) == old)
        if old is None and os.name == 'nt':
            tmp.rename(path)  # On Windows rename fails if the target already exists.
        else:
            os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


class _Receipt:
    def __init__(self):
        self._writes = []
        self._created = None

    @property
    def changed(self):
        return bool(self._writes)

    def _update(self, path, old, new):
        if old != new:
            _replace(path, old, new)
            self._writes.append((path, old, new))

    def rollback(self):
        """Undo only our writes, and only if nobody has edited either file since."""
        with _LOCK:
            for path, _, new in self._writes:
                _directory(path.parent)
                _check(_read(path) == new)
            while self._writes:
                path, old, new = self._writes[-1]
                _replace(path, new, old)
                self._writes.pop()
            if self._created:
                _directory(self._created)
                self._created.rmdir()
                self._created = None


def install(profile, home=None, servers=None):
    """Install a validated isolation.profile. The return value supports rollback()."""
    with _LOCK:
        cwd, name, inline = _validated(profile)
        home = Path.home()/'.codex' if home is None else Path(home)
        _check(not cwd.is_relative_to(home) and not home.is_relative_to(cwd))
        _directory(home)
        local = cwd / '.codex'
        file = local / 'config.toml'
        exists = os.path.lexists(local)
        old = None
        if exists:
            _directory(local)
            _check(all(item.name == 'config.toml' for item in local.iterdir()))
            old = _read(file)
            if old is not None:
                header, _, body = old.partition(b'\n')
                _check(header == _TAG + _digest(body).encode()
                       and _toml(body).get('default_permissions') == name)
        global_file = home / 'config.toml'
        previous = _read(global_file)
        raw = previous or b''
        user = _toml(raw)
        trusted = _trust(raw, user, cwd)
        managed = _project_config(name, inline, user, servers)
        receipt = _Receipt()
        try:
            if not exists:
                local.mkdir()
                receipt._created = local
            receipt._update(file, old, managed)
            receipt._update(global_file, previous, trusted)
            _check(_read(file) == managed and _read(global_file) == trusted)
            return receipt
        except BaseException:
            receipt.rollback()
            raise
