"""LLM gateway: Ollama-first, OpenAI optional (plain httpx, no SDK/LangChain).

Provider resolution: `LLM_PROVIDER` env > YAML `llm.provider` > `ollama`.
Both providers speak a simple `[{role, content}]` message list, so callers stay
provider-agnostic. OpenAI is reached over its REST API via httpx, so no extra
dependency is required unless/until you want the official SDK.
"""
from __future__ import annotations

import json
import logging
from typing import Any, AsyncIterator, Dict, List, Optional

import httpx

from app.config.settings import settings

logger = logging.getLogger(__name__)


def _provider() -> str:
    p = (settings.llm_provider or "").strip().lower()
    if p in ("openai", "ollama"):
        return p
    return (settings.llm.provider or "ollama").strip().lower()


def _temperature(temperature: Optional[float]) -> float:
    return settings.llm.temperature if temperature is None else float(temperature)


def _openai_model() -> str:
    return (settings.openai_model or "").strip() or settings.llm.model


def _openai_base_url() -> str:
    return (settings.openai_base_url or "https://api.openai.com/v1").rstrip("/")


def _ollama_base_url() -> str:
    return (settings.ollama_base_url or settings.ollama_url or "http://127.0.0.1:11434").rstrip("/")


def _ollama_model() -> str:
    return (settings.ollama_model or "").strip() or settings.llm.model


def build_messages(
    system_prompt: str,
    user_message: str,
    history: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, str]]:
    """Normalize prompts/history into a provider-neutral message list."""
    msgs: List[Dict[str, str]] = [{"role": "system", "content": system_prompt or ""}]
    for m in history or []:
        if not isinstance(m, dict):
            continue
        role = m.get("role")
        content = m.get("message") or m.get("content") or m.get("text") or ""
        if not content:
            continue
        if role == "user":
            msgs.append({"role": "user", "content": content})
        elif role in ("agent", "assistant"):
            msgs.append({"role": "assistant", "content": content})
        elif role == "system":
            msgs.append({"role": "system", "content": content})
    msgs.append({"role": "user", "content": user_message or ""})
    return msgs


def generate_text(
    system_prompt: str,
    user_message: str,
    history: Optional[List[Dict[str, Any]]] = None,
    temperature: Optional[float] = None,
) -> str:
    if _provider() == "ollama":
        return _generate_text_ollama(system_prompt, user_message, history, temperature)
    return _generate_text_openai(system_prompt, user_message, history, temperature)


def _generate_text_ollama(
    system_prompt: str,
    user_message: str,
    history: Optional[List[Dict[str, Any]]],
    temperature: Optional[float],
) -> str:
    payload = {
        "model": _ollama_model(),
        "messages": build_messages(system_prompt, user_message, history),
        "stream": False,
        "options": {"temperature": _temperature(temperature)},
    }
    with httpx.Client(timeout=120.0) as client:
        r = client.post(f"{_ollama_base_url()}/api/chat", json=payload)
        r.raise_for_status()
        data = r.json()
    return (data.get("message") or {}).get("content", "").strip()


def _generate_text_openai(
    system_prompt: str,
    user_message: str,
    history: Optional[List[Dict[str, Any]]],
    temperature: Optional[float],
) -> str:
    payload = {
        "model": _openai_model(),
        "messages": build_messages(system_prompt, user_message, history),
        "temperature": _temperature(temperature),
        "stream": False,
    }
    with httpx.Client(timeout=60.0) as client:
        r = client.post(
            f"{_openai_base_url()}/chat/completions",
            headers={"Authorization": f"Bearer {settings.openai_api_key}"},
            json=payload,
        )
        r.raise_for_status()
        data = r.json()
    return (data["choices"][0]["message"]["content"] or "").strip()


async def stream_text(
    system_prompt: str,
    user_message: str,
    history: Optional[List[Dict[str, Any]]] = None,
    temperature: Optional[float] = None,
) -> AsyncIterator[str]:
    if _provider() == "ollama":
        async for d in _stream_text_ollama(system_prompt, user_message, history, temperature):
            yield d
        return
    async for d in _stream_text_openai(system_prompt, user_message, history, temperature):
        yield d


async def _stream_text_ollama(
    system_prompt: str,
    user_message: str,
    history: Optional[List[Dict[str, Any]]],
    temperature: Optional[float],
) -> AsyncIterator[str]:
    payload = {
        "model": _ollama_model(),
        "messages": build_messages(system_prompt, user_message, history),
        "stream": True,
        "options": {"temperature": _temperature(temperature)},
    }
    async with httpx.AsyncClient(timeout=None) as client:
        async with client.stream("POST", f"{_ollama_base_url()}/api/chat", json=payload) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line:
                    continue
                try:
                    chunk = json.loads(line)
                except Exception:
                    continue
                delta = (chunk.get("message") or {}).get("content", "")
                if delta:
                    yield delta
                if chunk.get("done"):
                    break


async def _stream_text_openai(
    system_prompt: str,
    user_message: str,
    history: Optional[List[Dict[str, Any]]],
    temperature: Optional[float],
) -> AsyncIterator[str]:
    payload = {
        "model": _openai_model(),
        "messages": build_messages(system_prompt, user_message, history),
        "temperature": _temperature(temperature),
        "stream": True,
    }
    async with httpx.AsyncClient(timeout=None) as client:
        async with client.stream(
            "POST",
            f"{_openai_base_url()}/chat/completions",
            headers={"Authorization": f"Bearer {settings.openai_api_key}"},
            json=payload,
        ) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line or not line.startswith("data:"):
                    continue
                data = line[len("data:") :].strip()
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                    delta = chunk["choices"][0]["delta"].get("content") or ""
                except Exception:
                    continue
                if delta:
                    yield delta
