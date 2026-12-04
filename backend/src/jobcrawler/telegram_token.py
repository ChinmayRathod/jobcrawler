"""Keep the bot secret out of SQLite, JSON responses, history, and logs."""

import ctypes
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from .telegram import validate_token


def _windows_secret(data, *, decrypt=False):
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]

    buffer = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    target = Blob()
    # DPAPI defaults to the current Windows user; never opt into machine-wide access.
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    operation = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    operation.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p,
                          ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    operation.restype = wintypes.BOOL
    if not operation(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)):
        raise ValueError("Windows could not unlock the Telegram token. Save it again using this Windows account.")
    try:
        return ctypes.string_at(target.data, target.size)
    finally:
        kernel.LocalFree(target.data)


class TokenStore:
    def __init__(self, database):
        self.path = Path(database).with_suffix(".telegram-token")

    @property
    def source(self):
        return "environment" if os.environ.get("JOBCRAWLER_TELEGRAM_TOKEN") else "local" if self.path.exists() else None

    def get(self):
        value = os.environ.get("JOBCRAWLER_TELEGRAM_TOKEN")
        if value:
            return validate_token(value.strip())
        if not self.path.exists():
            return None
        try:
            payload = self.path.read_bytes()
            if payload.startswith(b"dpapi:"):
                if os.name != "nt":
                    raise ValueError("Save the bot token again on this device.")
                payload = _windows_secret(payload[6:], decrypt=True)
            elif payload.startswith(b"plain:"):
                payload = payload[6:]
            else:
                raise ValueError("Save the bot token again in Telegram setup.")
            return validate_token(payload.decode("utf-8"))
        except (OSError, UnicodeError):
            raise ValueError("Cannot read the saved bot token. Save it again in Telegram setup.") from None

    def save(self, value):
        value = validate_token(value.strip())
        if self.source == "environment":
            raise ValueError("The token is configured through JOBCRAWLER_TELEGRAM_TOKEN. Update that environment variable and restart.")
        payload = value.encode("utf-8")
        payload = b"dpapi:" + _windows_secret(payload) if os.name == "nt" else b"plain:" + payload
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with NamedTemporaryFile(dir=self.path.parent, delete=False) as output:
                temporary = Path(output.name)
                os.chmod(temporary, 0o600)
                output.write(payload)
            os.replace(temporary, self.path)
        except OSError:
            raise ValueError("Cannot save the Telegram token in the database directory.") from None
        finally:
            if temporary and temporary.exists():
                temporary.unlink()
