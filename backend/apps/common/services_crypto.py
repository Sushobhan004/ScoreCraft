import base64
import hashlib
from cryptography.fernet import Fernet
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def build_fernet() -> Fernet:
    configured = (getattr(settings, "FIELD_ENCRYPTION_KEY", "") or "").strip()
    is_placeholder = configured.startswith("replace-with-")
    if configured and not is_placeholder:
        try:
            return Fernet(configured.encode("utf-8"))
        except Exception as exc:
            raise ImproperlyConfigured(
                "FIELD_ENCRYPTION_KEY must be a valid 32-byte url-safe base64 Fernet key."
            ) from exc
    if is_placeholder and not getattr(settings, "DEBUG", False):
        raise ImproperlyConfigured(
            "FIELD_ENCRYPTION_KEY is still set to a placeholder value in non-debug mode."
        )
    digest = hashlib.sha256(settings.SECRET_KEY.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_text(plaintext: str) -> str:
    if not plaintext:
        return ""
    return build_fernet().encrypt(plaintext.encode("utf-8")).decode("ascii")


def decrypt_text(ciphertext: str) -> str:
    if not ciphertext:
        return ""
    return build_fernet().decrypt(ciphertext.encode("ascii")).decode("utf-8")
