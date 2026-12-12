import base64
import hashlib
import hmac
import secrets
import time
from pathlib import Path
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from .services_crypto import build_fernet


class StorageError(Exception):
    pass


class PrivateStorageService:
    """
    Private filesystem / object-storage abstraction stored outside web root
    with authenticated encryption at rest and HMAC-signed short-lived download tokens.
    """

    def __init__(self, root: Path | None = None):
        self._explicit_root = root
        self._fernet_instance: Fernet | None = None

    @property
    def root(self) -> Path:
        r = (self._explicit_root or Path(settings.PRIVATE_STORAGE_ROOT)).resolve()
        r.mkdir(parents=True, exist_ok=True)
        return r

    @property
    def _fernet(self) -> Fernet:
        if self._fernet_instance is None:
            self._fernet_instance = build_fernet()
        return self._fernet_instance

    def _safe_path(self, storage_key: str) -> Path:
        if not storage_key or storage_key.startswith("/") or "\\" in storage_key:
            raise StorageError("Invalid storage key.")
        candidate = (self.root / storage_key).resolve()
        if self.root not in candidate.parents:
            raise StorageError("Path traversal rejected.")
        return candidate

    def generate_key(self, prefix: str, extension: str) -> str:
        clean_prefix = prefix.strip("/")
        clean_ext = extension.lstrip(".").lower()
        return f"{clean_prefix}/{secrets.token_hex(24)}.{clean_ext}"

    def write_bytes(self, storage_key: str, data: bytes) -> str:
        path = self._safe_path(storage_key)
        path.parent.mkdir(parents=True, exist_ok=True)
        encrypted = self._fernet.encrypt(data)
        path.write_bytes(encrypted)
        return storage_key

    def read_bytes(self, storage_key: str) -> bytes:
        path = self._safe_path(storage_key)
        if not path.exists():
            raise StorageError("Stored object not found.")
        raw = path.read_bytes()
        try:
            return self._fernet.decrypt(raw)
        except InvalidToken as exc:
            raise StorageError("Stored object integrity check failed.") from exc

    def delete(self, storage_key: str) -> None:
        path = self._safe_path(storage_key)
        if path.exists():
            path.unlink()

    def exists(self, storage_key: str) -> bool:
        try:
            return self._safe_path(storage_key).exists()
        except StorageError:
            return False

    @staticmethod
    def generate_download_token(resource_type: str, resource_id: str, user_id: str, ttl_seconds: int | None = None) -> str:
        ttl = ttl_seconds or settings.DOWNLOAD_TOKEN_TTL_SECONDS
        exp = int(time.time()) + ttl
        payload = f"{resource_type}:{resource_id}:{user_id}:{exp}".encode("utf-8")
        sig = hmac.new(settings.DOWNLOAD_SIGNING_SECRET.encode("utf-8"), payload, hashlib.sha256).hexdigest()
        return base64.urlsafe_b64encode(payload + b":" + sig.encode("utf-8")).decode("ascii")

    @staticmethod
    def verify_download_token(token: str, expected_resource_type: str, expected_resource_id: str, expected_user_id: str) -> bool:
        try:
            decoded = base64.urlsafe_b64decode(token.encode("ascii")).decode("utf-8")
            resource_type, resource_id, user_id, exp_str, sig = decoded.split(":")
        except Exception:
            return False
        if resource_type != expected_resource_type or resource_id != expected_resource_id or user_id != expected_user_id:
            return False
        if int(exp_str) < int(time.time()):
            return False
        payload = f"{resource_type}:{resource_id}:{user_id}:{exp_str}".encode("utf-8")
        expected_sig = hmac.new(settings.DOWNLOAD_SIGNING_SECRET.encode("utf-8"), payload, hashlib.sha256).hexdigest()
        return hmac.compare_digest(sig, expected_sig)


storage_service = PrivateStorageService()
