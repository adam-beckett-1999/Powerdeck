import os

from cryptography.fernet import Fernet, InvalidToken


class DeviceSecretError(RuntimeError):
    pass


def _cipher() -> Fernet:
    key = os.environ.get("DEVICE_ENCRYPTION_KEY", "")
    try:
        return Fernet(key.encode("ascii"))
    except (ValueError, UnicodeError) as exc:
        raise DeviceSecretError("Device credential encryption key is missing or invalid") from exc


def encrypt_community(value: str) -> str:
    return _cipher().encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_community(value: str) -> str:
    try:
        return _cipher().decrypt(value.encode("ascii")).decode("utf-8")
    except (InvalidToken, UnicodeError) as exc:
        raise DeviceSecretError("Unable to decrypt device credentials") from exc
