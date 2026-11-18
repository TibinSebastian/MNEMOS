import uuid
import logging
import asyncio
from typing import Dict, Any, Optional, Tuple
from datetime import datetime

from app.graph import create_workflow_graph
from app.state import AgentState, SessionState, LinguisticContext, TurnScope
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
        self.state = AgentState()
        self.session_id = session_id
        self.graph = create_workflow_graph()
        self.created_at = datetime.utcnow()

    @property
    def tenant(self) -> str:
        return self.state.session_state.tenant

    async def _save_to_data_layer(self):
        """Save the session state via the conversation store."""
        self.state.session_state.updated_at = datetime.utcnow().isoformat()
        conversation_data = self.state.session_state.model_dump()
        return conversation_store.save_conversation(self.session_id, self.tenant, conversation_data)

    async def _load_from_data_layer(self) -> bool:
        """Load the session state via the conversation store."""
        try:
            conversation_data = conversation_store.load_conversation(self.session_id, self.tenant)
            if not conversation_data:
                return False

            # Basic coercion for SessionState
            filtered_data = {}
            for k, v in conversation_data.items():
                if k in SessionState.model_fields:
                    filtered_data[k] = v

            self.state.session_state = SessionState(**filtered_data)
            return True
        except Exception as e:
            logger.error(f"Failed to load conversation: {e}")
            return False



    def _add_turn(self, turn: Dict[str, Any]) -> None:
        """Persist a single history turn via the message history store."""
        message_history_store.add_message(
            session_id=self.session_id,
            tenant=self.tenant,
            role=turn.get("role"),
            message=turn.get("message") or turn.get("text") or "",
            lang=turn.get("lang", "en")
        )

    async def send_message_async(self, user_message: str) -> AgentState:
        # Load history from the store
        turns = message_history_store.get_messages(self.session_id, self.tenant, HISTORY_LIMIT)

        messages = []
        for turn in turns:
            content = turn.get("text") or turn.get("message") or ""
            if content:
                messages.append({"role": turn.get("role"), "message": content})

        # Pass history to graph (No scrubbing)
        self.state.linguistic_context = LinguisticContext(messages=messages)
        self.state.turn_scope = TurnScope(user_input=user_message)

        loop = asyncio.get_event_loop()
        result_dict = await loop.run_in_executor(None, self.graph.invoke, self.state)
        final_state = AgentState.model_validate(result_dict)
        self.state.session_state = final_state.session_state

        await self._save_to_data_layer()

        # Add messages to history (Skip system messages)
        if not user_message.startswith("System:"):
            self._add_turn({
                "role": "user",
                "message": user_message,
                "lang": "en"
            })

            if final_state.turn_scope.response:
                self._add_turn({
                    "role": "assistant",
                    "message": final_state.turn_scope.response,
                    "lang": "en"
                })

        return final_state


class SessionManager:
    """Manages chat sessions with in-process persistence"""

    def __init__(self):
        self.sessions: Dict[str, Dict[str, Any]] = {}
        self.max_sessions = settings.session.max_sessions

    async def create_session(
        self,
        session_id: Optional[str] = None,
        tenant: Optional[str] = None
    ) -> Tuple[str, ChatSession]:
        if session_id is None:
            session_id = str(uuid.uuid4())

        if tenant is None:
            tenant = settings.app.default_tenant

        session = ChatSession(session_id=session_id)
        session.state.session_state.tenant = tenant

        await session._load_from_data_layer()

        self.sessions[session_id] = {
            'session': session,
            'created_at': datetime.utcnow(),
            'last_activity': datetime.utcnow()
        }

        return session_id, session

    async def get_session(self, session_id: str, tenant: Optional[str] = None) -> Optional[ChatSession]:
        if session_id in self.sessions:
            self.sessions[session_id]['last_activity'] = datetime.utcnow()
            return self.sessions[session_id]['session']

        if tenant is None:
            tenant = settings.app.default_tenant

        session = ChatSession(session_id=session_id)
        session.state.session_state.tenant = tenant
        if await session._load_from_data_layer():
            self.sessions[session_id] = {
                'session': session,
                'created_at': datetime.utcnow(),
                'last_activity': datetime.utcnow()
            }
            return session

        return None

    async def get_session_info(self, session_id: str) -> Optional[Dict[str, Any]]:
        """Get detailed information about a session."""
        session = await self.get_session(session_id)
        if not session:
            return None

        return {
            "session_id": session_id,
            "tenant": session.state.session_state.tenant,
            "created_at": session.created_at.isoformat(),
            "message_count": len(message_history_store.get_messages(session_id, session.tenant, HISTORY_LIMIT))
        }

    async def delete_session(self, session_id: str) -> bool:
        if session_id in self.sessions:
            session = self.sessions[session_id]['session']
            conversation_store.delete_conversation(session_id, session.tenant)
            message_history_store.clear_messages(session_id, session.tenant)
            del self.sessions[session_id]
            return True
        return False


# Global session manager instance
session_manager = SessionManager()
