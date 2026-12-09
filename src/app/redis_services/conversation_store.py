"""
Conversation Store
==================

Manages persistent session state in Redis with AES-256 encryption.
"""

import json
import logging
from typing import Optional, Dict, Any

from app.infra.redis_client import redis_client
from app.infra.audit_logger import audit_trail
from app.infra.encryption import encryptor
from app.config.settings import settings

logger = logging.getLogger(__name__)


class ConversationStore:
    """
    Handles storage and retrieval of SessionState.
    All data at rest is encrypted.
    """

    def __init__(self):
        self.ttl = settings.redis.conversation_ttl

    @property
    def redis(self):
        return redis_client.get_client()

    def _generate_key(self, session_id: str, tenant: str, namespace: str) -> str:
        return f"session:{tenant}:{namespace}:{session_id}"

    def save_conversation(
        self,
        session_id: str,
        tenant: str,
        namespace: str,
        conversation_data: Dict[str, Any]
    ) -> bool:
        if self.redis is None:
            return False

        try:
            key = self._generate_key(session_id, tenant, namespace)

            # Encrypt the session data
            serialized = json.dumps(conversation_data)
            encrypted_data = encryptor.encrypt(serialized)

            self.redis.setex(key, self.ttl, encrypted_data)

            audit_trail.log_access(
                user_id=f"session:{session_id}",
                action="WRITE",
                resource_id=key,
                resource_type="session_state"
            )
            return True

        except Exception as e:
            logger.error(f"Failed to encrypt/save conversation: {e}")
            return False

    def load_conversation(
        self,
        session_id: str,
        tenant: str,
        namespace: str
    ) -> Optional[Dict[str, Any]]:
        if self.redis is None:
            return None

        try:
            key = self._generate_key(session_id, tenant, namespace)
            encrypted_data = self.redis.get(key)

            if not encrypted_data:
                return None

            # Decrypt
            decrypted_str = encryptor.decrypt(encrypted_data)
            data = json.loads(decrypted_str)

            audit_trail.log_access(
                user_id=f"session:{session_id}",
                action="READ",
                resource_id=key,
                resource_type="session_state"
            )
            return data

        except Exception as e:
            logger.error(f"Failed to decrypt/load conversation: {e}")
            return None

    def delete_conversation(self, session_id: str, tenant: str, namespace: str) -> bool:
        if self.redis is None:
            return False
        try:
            key = self._generate_key(session_id, tenant, namespace)
            self.redis.delete(key)
            audit_trail.log_access(
                user_id=f"session:{session_id}",
                action="DELETE",
                resource_id=key,
                resource_type="session_state"
            )
            return True
        except Exception:
            return False


# Global instance
conversation_store = ConversationStore()
