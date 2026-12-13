"""Read the installation key and seal credentials for storage."""

from dataclasses import dataclass
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from cryptography.fernet import Fernet, InvalidToken

from musicmind.models.settings import SettingsError


@dataclass(frozen=True)
class SettingsKey:
    path: Path
    generate: bool

    def _cipher(self, *, create=False):
        try:
            if create and self.generate and not self.path.exists():
                with NamedTemporaryFile(dir=self.path.parent) as temporary:
                    temporary.write(Fernet.generate_key())
                    temporary.flush()
                    try:
                        os.link(temporary.name, self.path)
                    except FileExistsError:
                        pass
            return Fernet(self.path.read_bytes().strip())
        except (OSError, ValueError):
            raise SettingsError("The settings encryption key is unavailable or invalid.") from None

    def seal(self, data: bytes) -> bytes:
        return self._cipher(create=True).encrypt(data)

    def open(self, ciphertext: bytes) -> bytes:
        try:
            return self._cipher().decrypt(ciphertext)
        except InvalidToken:
            raise SettingsError("The settings encryption key could not open saved credentials.") from None
