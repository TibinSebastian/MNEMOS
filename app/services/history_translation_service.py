import logging
from typing import List, Dict, Any

from app.llm.client import get_llm_client

logger = logging.getLogger(__name__)


class HistoryTranslationService:
    """
    Service for translating conversation history when the session language changes.
    """

    def __init__(self):
        self.llm = get_llm_client(temperature=0.0)

    async def re_render_history(
        self,
        history: List[Dict[str, Any]],
        target_language: str
    ) -> List[Dict[str, Any]]:
        """
        Translates each message in the history to the target language.
        """
        logger.info(f"Re-rendering history for {len(history)} turns to {target_language}")
        new_history = []

        for turn in history:
            role = turn.get("role")
            original_text = turn.get("text") or turn.get("message") or ""
            current_lang = turn.get("lang", "en")

            # Skip empty messages or system messages
            if not original_text or original_text.startswith("System:"):
                new_history.append(turn)
                continue

            # If the message is already in the target language, keep it
            if current_lang.lower().startswith(target_language.lower()[:2]):
                new_history.append(turn)
                continue

            new_turn = turn.copy()

            try:
                translated_text = self._translate_text(original_text, target_language)
                new_turn["text"] = translated_text
                new_turn["message"] = translated_text
                new_turn["lang"] = target_language
                new_history.append(new_turn)
            except Exception as e:
                logger.error(f"Error processing turn during re-render: {e}")
                new_history.append(turn)  # Keep original on failure

        return new_history

    def _translate_text(self, text: str, target_language: str) -> str:
        """Translate text using the LLM."""
        if not text:
            return ""

        language_name = "Spanish" if target_language.lower().startswith("es") else "English"
        system_prompt = (
            f"You are a professional translator. "
            f"Translate the following message into {language_name}. "
            f"Keep the original tone and meaning. "
            f"Output only the translation with no extra text."
        )
        return self.llm.invoke(system_prompt=system_prompt, user_message=text)


# Global instance
history_translation_service = HistoryTranslationService()
