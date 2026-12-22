"""Encryption at rest for client e.firmas (.cer, .key and password).

The master key never touches the database: it lives in the OS keychain
(Windows Credential Manager / macOS Keychain), or in CFDI_VAULT_KEY for tests and CI.
If the keychain entry is lost, stored e.firmas cannot be decrypted and must be uploaded again.
"""

from __future__ import annotations

import sys

import keyring
from cryptography.fernet import Fernet, InvalidToken

KEYRING_SERVICE = "Contadesk"
KEYRING_USER = "vault-master-key"


class VaultError(Exception):
    pass


class Vault:
    def __init__(self, key: str | bytes):
        self._fernet = Fernet(key)

    def encrypt(self, data: bytes) -> bytes:
        return self._fernet.encrypt(data)

    def decrypt(self, token: bytes) -> bytes:
        try:
            return self._fernet.decrypt(token)
        except InvalidToken as e:
            raise VaultError(
                "No se pudo descifrar la e.firma guardada (la llave maestra cambió). "
                "Vuelva a cargar la e.firma del cliente."
            ) from e


def _use_os_keyring() -> None:
    """Pick the OS store directly. Left alone, keyring probes every backend it can import, which took
    8 s per launch in the packaged app; naming it also makes PyInstaller bundle the right one."""
    if sys.platform == "win32":
        from keyring.backends.Windows import WinVaultKeyring
        keyring.set_keyring(WinVaultKeyring())
    elif sys.platform == "darwin":
        from keyring.backends.macOS import Keyring
        keyring.set_keyring(Keyring())


def load_vault(explicit_key: str | None = None) -> Vault:
    if explicit_key:
        return Vault(explicit_key)
    try:
        _use_os_keyring()
        key = keyring.get_password(KEYRING_SERVICE, KEYRING_USER)
        if key is None:
            key = Fernet.generate_key().decode()
            keyring.set_password(KEYRING_SERVICE, KEYRING_USER, key)
    except keyring.errors.KeyringError as e:
        raise VaultError(
            "No hay un almacén de llaves del sistema disponible. "
            "Configure CFDI_VAULT_KEY o use el sistema operativo con su llavero."
        ) from e
    return Vault(key)
