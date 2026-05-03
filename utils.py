import os
import base64
import logging
from typing import Optional, Dict, Any
import json

logger = logging.getLogger(__name__)

try:
    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    CRYPTOGRAPHY_AVAILABLE = True
except ImportError:
    CRYPTOGRAPHY_AVAILABLE = False
    logger.warning("cryptography library not installed. Encryption disabled.")


SENSITIVE_FIELDS = {
    "email": ["password", "api_key", "token"],
    "slack": ["webhook_url", "token"],
    "webhook": ["api_key", "token", "secret"],
    "script": [],
}


class EncryptionManager:
    def __init__(self, key: Optional[bytes] = None):
        self.key = key or self._get_or_generate_key()
        if CRYPTOGRAPHY_AVAILABLE and self.key:
            self.fernet = Fernet(self.key)
        else:
            self.fernet = None

    def _get_or_generate_key(self) -> Optional[bytes]:
        if not CRYPTOGRAPHY_AVAILABLE:
            return None
        
        key_env = os.getenv("MONITOR_ENCRYPTION_KEY")
        if key_env:
            try:
                return base64.urlsafe_b64decode(key_env)
            except Exception as e:
                logger.error(f"Invalid encryption key in environment: {e}")
        
        key_file = os.getenv("MONITOR_ENCRYPTION_KEY_FILE", ".encryption_key")
        if os.path.exists(key_file):
            try:
                with open(key_file, "rb") as f:
                    return f.read()
            except Exception as e:
                logger.error(f"Failed to read encryption key file: {e}")
        
        new_key = Fernet.generate_key()
        try:
            with open(key_file, "wb") as f:
                f.write(new_key)
            logger.info(f"Generated new encryption key and saved to {key_file}")
        except Exception as e:
            logger.warning(f"Could not save encryption key: {e}")
        
        return new_key

    def encrypt(self, data: str) -> str:
        if not self.fernet:
            return data
        
        try:
            encrypted = self.fernet.encrypt(data.encode("utf-8"))
            return base64.urlsafe_b64encode(encrypted).decode("utf-8")
        except Exception as e:
            logger.error(f"Encryption failed: {e}")
            return data

    def decrypt(self, encrypted_data: str) -> str:
        if not self.fernet:
            return encrypted_data
        
        try:
            decoded = base64.urlsafe_b64decode(encrypted_data)
            decrypted = self.fernet.decrypt(decoded)
            return decrypted.decode("utf-8")
        except Exception as e:
            logger.error(f"Decryption failed: {e}")
            return encrypted_data

    def is_encrypted(self, data: str) -> bool:
        if not self.fernet:
            return False
        
        try:
            decoded = base64.urlsafe_b64decode(data)
            self.fernet.decrypt(decoded)
            return True
        except Exception:
            return False


class SensitiveDataManager:
    def __init__(self, encryption_manager: Optional[EncryptionManager] = None):
        self.encryption = encryption_manager or EncryptionManager()

    def get_sensitive_fields(self, notification_type: str) -> list:
        return SENSITIVE_FIELDS.get(notification_type, [])

    def encrypt_config(self, config: Dict[str, Any], notification_type: str) -> Dict[str, Any]:
        if not CRYPTOGRAPHY_AVAILABLE or not self.encryption.fernet:
            return config
        
        sensitive_fields = self.get_sensitive_fields(notification_type)
        result = config.copy()
        
        for field in sensitive_fields:
            if field in result and result[field]:
                if not self.encryption.is_encrypted(str(result[field])):
                    result[field] = self.encryption.encrypt(str(result[field]))
                    result[f"__{field}_encrypted"] = True
        
        return result

    def decrypt_config(self, config: Dict[str, Any], notification_type: str) -> Dict[str, Any]:
        if not CRYPTOGRAPHY_AVAILABLE or not self.encryption.fernet:
            return config
        
        sensitive_fields = self.get_sensitive_fields(notification_type)
        result = config.copy()
        
        for field in sensitive_fields:
            if field in result and result[field]:
                if self.encryption.is_encrypted(str(result[field])):
                    result[field] = self.encryption.decrypt(str(result[field]))
        
        return result

    def mask_sensitive_data(self, config: Dict[str, Any], notification_type: str) -> Dict[str, Any]:
        sensitive_fields = self.get_sensitive_fields(notification_type)
        result = config.copy()
        
        for field in sensitive_fields:
            if field in result and result[field]:
                value = str(result[field])
                if len(value) > 4:
                    result[field] = value[:2] + "****" + value[-2:]
                else:
                    result[field] = "****"
        
        return result


encryption_manager = EncryptionManager()
sensitive_data_manager = SensitiveDataManager(encryption_manager)
