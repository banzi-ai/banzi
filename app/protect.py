"""Per-user storage protection. Missing OS facilities are startup errors."""

import base64
import ctypes
import re
import secrets
import sys
from ctypes import wintypes
from pathlib import Path

from settings import language


class _Blob(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
    ]


class _WindowsUserCodec:
    """DPAPI under the running Windows account, without UI or machine scope."""

    def __init__(self):
        if sys.platform != "win32":
            raise OSError("Windows user DPAPI is unavailable")
        system32 = 0x800  # LOAD_LIBRARY_SEARCH_SYSTEM32
        crypt = ctypes.WinDLL("crypt32.dll", use_last_error=True, winmode=system32)
        kernel = ctypes.WinDLL("kernel32.dll", use_last_error=True, winmode=system32)
        self._protect = crypt.CryptProtectData
        self._unprotect = crypt.CryptUnprotectData
        blob = ctypes.POINTER(_Blob)
        for function, description in (
            (self._protect, wintypes.LPCWSTR),
            (self._unprotect, ctypes.POINTER(wintypes.LPWSTR)),
        ):
            function.argtypes = [
                blob,
                description,
                blob,
                ctypes.c_void_p,
                ctypes.c_void_p,
                wintypes.DWORD,
                blob,
            ]
            function.restype = wintypes.BOOL
        self._free = kernel.LocalFree
        self._free.argtypes = [ctypes.c_void_p]
        self._free.restype = ctypes.c_void_p

    def _convert(self, function, data):
        buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
        source = _Blob(len(data), buffer)
        result = _Blob()
        no_ui = 1  # CRYPTPROTECT_UI_FORBIDDEN
        try:
            if not function(
                ctypes.byref(source),
                None,
                None,
                None,
                None,
                no_ui,
                ctypes.byref(result),
            ):
                raise ctypes.WinError(ctypes.get_last_error())
            return ctypes.string_at(result.pbData, result.cbData)
        finally:
            ctypes.memset(buffer, 0, len(data))
            if result.pbData:
                ctypes.memset(result.pbData, 0, result.cbData)
                self._free(result.pbData)

    def protect(self, data):
        return self._convert(self._protect, data)

    def unprotect(self, data):
        return self._convert(self._unprotect, data)


def _keychain():
    # Do not use keyring's auto-selected backend. It could be a plain text
    # third-party implementation on the user's machine.
    from keyring.backends.macOS import Keyring

    return Keyring()


class _MacUserCodec:
    """Keep the random wrapping key in the login Keychain, not in SQLite."""

    _SERVICE = "Banzi Community"
    _FORMAT = b"banzi-mac-v1\x00"

    def __init__(self, root, *, create=True):
        from cryptography.exceptions import InvalidTag
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        self._invalid_tag = InvalidTag
        chain = _keychain()
        marker = Path(root) / "keychain.id"
        # A gateway is a reader of an existing installation. It must never
        # provision a new Keychain entry, even if the marker just disappeared.
        if create is not True or marker.exists():
            # This public identifier must travel with the DB during backups.
            if (marker.is_symlink() or not marker.is_file()
                    or marker.stat().st_nlink != 1 or marker.stat().st_size != 32):
                raise OSError("Unexpected key ID file")
            account = marker.read_text("ascii")
            if not re.fullmatch("[a-f0-9]{32}", account):
                raise OSError("Invalid key ID")
            encoded = chain.get_password(self._SERVICE, account)
            if not encoded:
                raise OSError("Key unavailable")
            key = base64.b64decode(encoded, validate=True)
            if len(key) != 32:
                raise OSError("Invalid key")
        else:
            # A missing key must not silently re-key an existing installation.
            database = marker.with_name("state.sqlite")
            if database.exists() and database.stat().st_size:
                raise OSError("Missing key ID")
            account = secrets.token_hex(16)
            key = AESGCM.generate_key(bit_length=256)
            encoded = base64.b64encode(key).decode("ascii")
            chain.set_password(self._SERVICE, account, encoded)
            if chain.get_password(self._SERVICE, account) != encoded:
                raise OSError("Cannot verify the stored key")
            # A concurrent initializer must lose this race before it writes
            # any records. Never replace an identifier in an existing store.
            with marker.open("x", encoding="ascii") as output:
                output.write(account)
        self._cipher = AESGCM(key)

    def protect(self, data):
        nonce = secrets.token_bytes(12)
        return self._FORMAT + nonce + self._cipher.encrypt(nonce, data, self._FORMAT)

    def unprotect(self, data):
        if not data.startswith(self._FORMAT) or len(data) < len(self._FORMAT) + 28:
            raise ValueError("Invalid protected record")
        payload = data[len(self._FORMAT) :]
        try:
            return self._cipher.decrypt(payload[:12], payload[12:], self._FORMAT)
        except self._invalid_tag:
            raise ValueError("Cannot authenticate protected record") from None


def UserCodec(root, *, create=True):
    """Open the OS-backed codec. Use create=False for existing stores only."""
    english = language() == "en"
    if sys.platform == "win32":
        return _WindowsUserCodec()
    if sys.platform == "darwin":
        try:
            return _MacUserCodec(root, create=create)
        except Exception:
            raise OSError(
                "Check the macOS Keychain, keychain.id and Python dependencies."
                if english
                else "请检查 macOS 钥匙串、keychain.id 和 Python 依赖。"
            ) from None
    raise OSError(
        "Windows or macOS required" if english else "请使用 Windows 或 macOS。"
    )
