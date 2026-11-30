"""Where the gateway keeps credentials: OAuth tokens, client registrations
and API keys. Nothing else in bench ever reads them — not the board, not
an agent, not a log.

Two stores, and no third:

    keyring         the OS keystore through `keyring` (macOS Keychain,
                    Windows Credential Manager, Secret Service, KWallet).
                    The default. Refused when `keyring` resolves only to a
                    backend that fails or stores plaintext — a headless
                    Linux box usually has no keystore running.
    encrypted-file  an operator's explicit opt-in (BOARD_MCP_TOKEN_STORE).
                    One file, mode 0600, Fernet-encrypted under a key
                    derived by scrypt from a passphrase given to the
                    gateway at start (BENCH_MCP_PASSPHRASE). It keeps
                    tokens out of backups, sync and copies; it does not
                    keep them from other processes of the same user, and
                    the board says so.

Plaintext is never a fallback: a store that cannot be opened refuses, and
the board names the fix.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import threading
from pathlib import Path


class StoreUnavailable(RuntimeError):
    """No secure store can be opened. The message is the remedy."""


class _Store:
    kind = ""
    note = ""

    def get(self, service: str) -> dict | None:
        raise NotImplementedError

    def set(self, service: str, value: dict) -> None:
        raise NotImplementedError

    def delete(self, service: str) -> None:
        raise NotImplementedError


class KeyringStore(_Store):
    kind = "keyring"

    def __init__(self, namespace: str):
        try:
            import keyring  # noqa: PLC0415 — only the gateway runtime has it
            from keyring.backends import fail
        except ImportError as exc:
            raise StoreUnavailable(
                "the gateway runtime has no `keyring` package; reinstall the "
                "gateway runtime") from exc
        backend = keyring.get_keyring()
        name = f"{type(backend).__module__}.{type(backend).__name__}"
        insecure = isinstance(backend, fail.Keyring) or "plaintext" in name.lower() \
            or getattr(backend, "priority", 1) <= 0
        if insecure:
            raise StoreUnavailable(
                "no OS keystore is available here (keyring resolved to "
                f"{name}). Start a Secret Service such as gnome-keyring or "
                "KWallet, or opt in to the encrypted file store with "
                "BOARD_MCP_TOKEN_STORE=encrypted-file")
        self._keyring = keyring
        self.namespace = namespace
        self.note = f"OS keystore ({name})"

    def get(self, service):
        raw = self._keyring.get_password(self.namespace, service)
        return json.loads(raw) if raw else None

    def set(self, service, value):
        self._keyring.set_password(self.namespace, service,
                                   json.dumps(value, separators=(",", ":")))

    def delete(self, service):
        try:
            self._keyring.delete_password(self.namespace, service)
        except Exception:  # noqa: BLE001 — absent is already deleted
            pass


class EncryptedFileStore(_Store):
    kind = "encrypted-file"
    note = ("encrypted file — weaker than an OS keystore: it protects against "
            "disclosure through backups, sync and copies, not against other "
            "processes running as the same user")
    SALT_BYTES = 16

    def __init__(self, path: Path, passphrase: str):
        if not passphrase:
            raise StoreUnavailable(
                "the encrypted file store needs its passphrase: start the "
                "gateway with BENCH_MCP_PASSPHRASE set, or unlock it in "
                "Settings → MCP services")
        try:
            from cryptography.fernet import Fernet, InvalidToken  # noqa: PLC0415
        except ImportError as exc:
            raise StoreUnavailable("the gateway runtime has no `cryptography` "
                                   "package; reinstall the gateway runtime") from exc
        self._invalid = InvalidToken
        self.path = Path(path)
        self._lock = threading.Lock()
        salt = self._salt()
        key = hashlib.scrypt(passphrase.encode("utf-8"), salt=salt,
                             n=2 ** 15, r=8, p=1, maxmem=64 * 1024 * 1024, dklen=32)
        self._fernet = Fernet(base64.urlsafe_b64encode(key))
        self._read()          # a wrong passphrase refuses here, not later

    def _salt(self) -> bytes:
        if self.path.exists():
            return self.path.read_bytes()[:self.SALT_BYTES]
        return os.urandom(self.SALT_BYTES)

    def _read(self) -> dict:
        if not self.path.exists():
            return {}
        blob = self.path.read_bytes()[self.SALT_BYTES:]
        try:
            return json.loads(self._fernet.decrypt(blob))
        except self._invalid as exc:
            raise StoreUnavailable("the passphrase does not open the encrypted "
                                   "token file") from exc

    def _write(self, data: dict) -> None:
        salt = self._salt()
        blob = salt + self._fernet.encrypt(json.dumps(data).encode("utf-8"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, blob)
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp, self.path)

    def get(self, service):
        with self._lock:
            return self._read().get(service)

    def set(self, service, value):
        with self._lock:
            data = self._read()
            data[service] = value
            self._write(data)

    def delete(self, service):
        with self._lock:
            data = self._read()
            if data.pop(service, None) is not None:
                self._write(data)


class MemoryStore(_Store):
    """Tests only: chosen by BENCH_MCP_STORE=memory-for-tests, never by a
    setting an operator sees."""
    kind = "memory"
    note = "in memory, for tests"

    def __init__(self):
        self._data: dict = {}

    def get(self, service):
        return self._data.get(service)

    def set(self, service, value):
        self._data[service] = value

    def delete(self, service):
        self._data.pop(service, None)


def open_store(root: Path, kind: str, passphrase: str = "") -> _Store:
    if os.environ.get("BENCH_MCP_STORE") == "memory-for-tests":
        return MemoryStore()
    if kind == "encrypted-file":
        return EncryptedFileStore(Path(root) / "tokens.enc", passphrase)
    if kind in ("", "keyring"):
        install = hashlib.sha256(str(Path(root).resolve()).encode()).hexdigest()[:12]
        return KeyringStore(f"bench-mcp/{install}")
    raise StoreUnavailable(f"unknown token store '{kind}': use keyring or "
                           "encrypted-file")
