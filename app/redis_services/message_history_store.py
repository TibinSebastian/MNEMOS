"""
Message History Store
=====================

Stores and retrieves conversation turns (LIST) in Redis with AES-256 encryption.
"""

import json
import logging
from typing import List, Dict, Any, Optional
from datetime import datetime

from app.infra.redis_client import redis_client
from app.infra.audit_logger import audit_trail
from app.infra.encryption import encryptor
from app.config.settings import settings

logger = logging.getLogger(__name__)


class MessageHistoryStore:
    """
    Service for storing conversation message history.
    All data at rest is encrypted.
    """

    def __init__(self):
        self.ttl = settings.redis.cache_ttl.get("messages", 1800)
        self.max_messages = settings.redis.max_messages_per_conversation
        self.env = settings.app.env

    @property
    def redis(self):
        return redis_client.get_client()

    def _generate_key(self, tenant: str, namespace: str, session_id: str) -> str:
        return f"history:{tenant}:{namespace}:{session_id}"

    def add_message(
        self,
        session_id: str,
        tenant: str,
        namespace: str,
        role: str,
        message: str,
        lang: str = "en"
    ) -> bool:
        if self.redis is None:
            return False

        try:
            key = self._generate_key(tenant, namespace, session_id)

            turn_obj = {
                "ts": datetime.utcnow().isoformat(),
                "role": role,
                "text": message,
                "lang": lang,
            }

            # Encrypt turn object
            serialized = json.dumps(turn_obj)
            encrypted_turn = encryptor.encrypt(serialized)

            self.redis.rpush(key, encrypted_turn)
            self.redis.ltrim(key, -self.max_messages, -1)
            self.redis.expire(key, self.ttl)

            audit_trail.log_access(
                user_id=f"session:{session_id}",
                action="WRITE",
                resource_id=key,
                resource_type="message_history"
            )
            return True

        except Exception as e:
            logger.warning(f"Failed to encrypt/add turn for session {session_id}: {e}")
            return False

    def get_messages(
        self,
        session_id: str,
        tenant: str,
        namespace: str,
        limit: Optional[int] = None
    ) -> List[Dict[str, Any]]:
        if self.redis is None:
            return []

        try:
            key = self._generate_key(tenant, namespace, session_id)
            messages = self.redis.lrange(key, -limit, -1) if limit else self.redis.lrange(key, 0, -1)

            result = []
            for encrypted_msg in messages:
                try:
                    # Decrypt
                    decrypted_str = encryptor.decrypt(encrypted_msg)
                    result.append(json.loads(decrypted_str))
                except Exception:
                    continue

            self.redis.expire(key, self.ttl)

            audit_trail.log_access(
                user_id=f"session:{session_id}",
                action="READ",
                resource_id=key,
                resource_type="message_history"
            )
            return result

        except Exception as e:
            logger.warning(f"Failed to decrypt/retrieve turns for session {session_id}: {e}")
            return []

    def clear_messages(self, session_id: str, tenant: str, namespace: str) -> bool:
        if self.redis is None:
            return False
        try:
            key = self._generate_key(tenant, namespace, session_id)
            self.redis.delete(key)
            audit_trail.log_access(
                user_id=f"session:{session_id}",
                action="DELETE",
                resource_id=key,
                resource_type="message_history"
            )
            return True
        except Exception:
            return False


# Global instance
message_history_store = MessageHistoryStore()
