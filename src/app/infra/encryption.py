"""Simple at-rest encryption for Redis-stored session/history payloads."""
from __future__ import annotations

import base64
import os
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC


def _default_key_path() -> Path:
    xdg = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local/share")
    return Path(xdg) / "mnemos" / "secret.key"


def _load_or_create_key() -> bytes:
    raw = os.environ.get("MNEMOS_ENCRYPTION_KEY") or os.environ.get("CHATAGENT_ENCRYPTION_KEY")
    if raw:
        # Accept a Fernet key or derive one from an arbitrary secret.
        try:
            Fernet(raw.encode() if isinstance(raw, str) else raw)
            return raw.encode() if isinstance(raw, str) else raw
        except Exception:
            kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=b"mnemos-local-salt", iterations=200_000)
            return base64.urlsafe_b64encode(kdf.derive(raw.encode()))
    path = _default_key_path()
    if path.exists():
        return path.read_bytes().strip()
    path.parent.mkdir(parents=True, exist_ok=True)
    key = Fernet.generate_key()
    path.write_bytes(key)
    try:
        os.chmod(path, 0o600)
    except Exception:
        pass
    return key


class Encryptor:
    def __init__(self) -> None:
        self._fernet = Fernet(_load_or_create_key())

    def encrypt(self, value: str) -> str:
        if value is None:
            return value
        token = self._fernet.encrypt(value.encode("utf-8"))
        return token.decode("utf-8")

    def decrypt(self, value: str) -> str:
        if value is None:
            return value
        try:
            return self._fernet.decrypt(value.encode("utf-8")).decode("utf-8")
        except (InvalidToken, ValueError, TypeError):
            # Backward compat: allow reading legacy/plaintext values.
            return value


encryptor = Encryptor()
