"""AES-256-GCM и отдельный локальный master key с правами 0600."""

import os
from pathlib import Path
import stat

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from foundary.common import ApplicationError, new_id
from foundary.runs.domain.connection import SealedCredential


def locked():
    return ApplicationError("CREDENTIAL_STORE_LOCKED", "Хранилище ключей закрыто. Проверьте файл master key.", 503)


class LocalCredentialVault:
    def __init__(self, master_key_path):
        self.path = Path(master_key_path) if master_key_path else None

    def _cipher(self):
        if self.path is None:
            raise locked()
        try:
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as stream:
                mode = os.fstat(stream.fileno()).st_mode
                if not stat.S_ISREG(mode) or stat.S_IMODE(mode) != 0o600:
                    raise locked()
                key = stream.read(33)
        except OSError:
            raise locked() from None
        if len(key) != 32:
            raise locked()
        return AESGCM(key)

    def ensure_available(self):
        self._cipher()

    @staticmethod
    def _aad(connection_id, revision):
        return f"{connection_id}:{revision}".encode("ascii")

    def seal(self, connection_id, key):
        revision = new_id()
        nonce = os.urandom(12)
        ciphertext = self._cipher().encrypt(nonce, key.encode("ascii"), self._aad(connection_id, revision))
        mask = "••••" + (key[-4:] if len(key) > 4 else "")
        return SealedCredential(revision, nonce, ciphertext, mask)

    def open(self, connection_id, sealed):
        try:
            return self._cipher().decrypt(sealed.nonce, sealed.ciphertext,
                                          self._aad(connection_id, sealed.revision)).decode("ascii")
        except (InvalidTag, UnicodeError):
            raise locked() from None
