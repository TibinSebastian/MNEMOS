import uuid
import logging
from typing import Dict, Any, Optional, Tuple
from datetime import datetime

from app.state import SessionState
from app.pipeline import run_turn
from app.config.settings import settings
from app.redis_services.conversation_store import conversation_store
from app.redis_services.message_history_store import message_history_store
from app.services.history_translation_service import history_translation_service

logger = logging.getLogger(__name__)

HISTORY_LIMIT = 20


class ChatSession:
    """
    Manages the state and execution of a single chat conversation.
    Persists state and history directly in-process via the Redis stores.
    """

    def __init__(self, session_id: str):
        self.session_state = SessionState()
        self.session_id = session_id
        self.created_at = datetime.utcnow()

    @property
    def tenant(self) -> str:
        return self.session_state.tenant

    @property
    def namespace(self) -> str:
        return self.session_state.namespace

    async def _save_to_data_layer(self):
        """Save the session state via the conversation store."""
        self.session_state.updated_at = datetime.utcnow().isoformat()
        conversation_data = self.session_state.model_dump()
        return conversation_store.save_conversation(
            self.session_id, self.tenant, self.namespace, conversation_data
        )

    async def _load_from_data_layer(self) -> bool:
        """Load the session state via the conversation store."""
        try:
            conversation_data = conversation_store.load_conversation(
                self.session_id, self.tenant, self.namespace
            )
            if not conversation_data:
                return False

            # Basic coercion for SessionState
            filtered_data = {}
            for k, v in conversation_data.items():
                if k in SessionState.model_fields:
                    filtered_data[k] = v

            self.session_state = SessionState(**filtered_data)
            return True
        except Exception as e:
            logger.error(f"Failed to load conversation: {e}")
            return False



    def _add_turn(self, turn: Dict[str, Any]) -> None:
        """Persist a single history turn via the message history store."""
        message_history_store.add_message(
            session_id=self.session_id,
            tenant=self.tenant,
            namespace=self.namespace,
            role=turn.get("role"),
            message=turn.get("message") or turn.get("text") or "",
            lang=turn.get("lang", "en")
        )

    async def send_message_async(self, user_message: str, *, turn_id: str | None = None) -> str:
        # Load history from the store
        turns = message_history_store.get_messages(
            self.session_id, self.tenant, self.namespace, HISTORY_LIMIT
        )

        messages = []
        for turn in turns:
            content = turn.get("text") or turn.get("message") or ""
            if content:
                messages.append({"role": turn.get("role"), "message": content})

        turn_id = (turn_id or "").strip() or str(uuid.uuid4())
        # Run the plain-async turn pipeline (intent -> retrieval -> generation)
        response = await run_turn(
            user_message,
            tenant=self.tenant,
            namespace=self.namespace,
            session_id=self.session_id,
            turn_id=turn_id,
            history=messages,
        )

        await self._save_to_data_layer()

        # Add messages to history (Skip system messages)
        if not user_message.startswith("System:"):
            self._add_turn({
                "role": "user",
                "message": user_message,
                "lang": "en"
            })

            if response:
                self._add_turn({
                    "role": "assistant",
                    "message": response,
                    "lang": "en"
                })

        return response


class SessionManager:
    """Manages chat sessions with in-process persistence"""

    def __init__(self):
        self.sessions: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
        self.max_sessions = settings.session.max_sessions

    def _session_key(self, tenant: str, namespace: str, session_id: str) -> Tuple[str, str, str]:
        from app.memory.db import require_scope
        tenant, namespace = require_scope(tenant, namespace)
        if not (session_id or "").strip():
            raise ValueError("session_id is required")
        return (tenant, namespace, session_id)

    async def create_session(
        self,
        session_id: Optional[str] = None,
        tenant: Optional[str] = None,
        namespace: Optional[str] = None,
    ) -> Tuple[str, ChatSession]:
        if session_id is None:
            session_id = str(uuid.uuid4())

        key = self._session_key(tenant, namespace, session_id)
        session = ChatSession(session_id=session_id)
        session.session_state.tenant = tenant
        session.session_state.namespace = namespace

        await session._load_from_data_layer()

        self.sessions[key] = {
            'session': session,
            'created_at': datetime.utcnow(),
            'last_activity': datetime.utcnow()
        }

        return session_id, session

    async def get_session(
        self,
        session_id: str,
        tenant: Optional[str] = None,
        namespace: Optional[str] = None,
    ) -> Optional[ChatSession]:
        key = self._session_key(tenant, namespace, session_id)

        if key in self.sessions:
            self.sessions[key]['last_activity'] = datetime.utcnow()
            return self.sessions[key]['session']

        session = ChatSession(session_id=session_id)
        session.session_state.tenant = tenant
        session.session_state.namespace = namespace
        if await session._load_from_data_layer():
            self.sessions[key] = {
                'session': session,
                'created_at': datetime.utcnow(),
                'last_activity': datetime.utcnow()
            }
            return session

        return None

    async def get_session_info(
        self,
        session_id: str,
        tenant: Optional[str] = None,
        namespace: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Get detailed information about a session."""
        session = await self.get_session(session_id, tenant=tenant, namespace=namespace)
        if not session:
            return None

        return {
            "session_id": session_id,
            "tenant": session.tenant,
            "namespace": session.namespace,
            "created_at": session.created_at.isoformat(),
            "message_count": len(
                message_history_store.get_messages(session_id, session.tenant, session.namespace, HISTORY_LIMIT)
            ),
        }

    async def delete_session(
        self,
        session_id: str,
        tenant: Optional[str] = None,
        namespace: Optional[str] = None,
    ) -> bool:
        key = self._session_key(tenant, namespace, session_id)
        if key in self.sessions:
            session = self.sessions[key]['session']
            conversation_store.delete_conversation(session_id, session.tenant, session.namespace)
            message_history_store.clear_messages(session_id, session.tenant, session.namespace)
            del self.sessions[key]
            return True
        return False


# Global session manager instance
session_manager = SessionManager()
