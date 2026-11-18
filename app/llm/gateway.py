"""LLM Gateway: supports OpenAI and Ollama (preferred keys).
"""
from __future__ import annotations

import json
import logging
from typing import Any, AsyncIterator, Dict, List, Optional

import httpx
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

from app.config.settings import settings

logger = logging.getLogger(__name__)


def _provider() -> str:
    p = (settings.llm_provider or "").strip().lower()
    if p in ("openai", "ollama"):
        return p
    return (settings.llm.provider or "openai").strip().lower()


def _openai_model() -> str:
    return (settings.openai_model or "").strip() or settings.llm.model


def _ollama_base_url() -> str:
    return (settings.ollama_base_url or settings.ollama_url or "http://127.0.0.1:11434").rstrip("/")


def _ollama_model() -> str:
    return (settings.ollama_model or "").strip() or settings.llm.model


def messages_to_langchain(system_prompt: str, user_message: str, history: Optional[List[Dict[str, Any]]] = None):
    msgs = [SystemMessage(content=system_prompt or "")]
    if history:
        for m in history:
            if isinstance(m, dict):
                role = m.get("role")
                content = m.get("message") or m.get("content") or m.get("text") or ""
                if role == "user" and content:
                    msgs.append(HumanMessage(content=content))
                elif (role in ("agent", "assistant")) and content:
                    msgs.append(AIMessage(content=content))
            elif isinstance(m, (HumanMessage, AIMessage)):
                msgs.append(m)
    msgs.append(HumanMessage(content=user_message or ""))
    return msgs


def generate_text(system_prompt: str, user_message: str, history: Optional[List[Dict[str, Any]]] = None) -> str:
    provider = _provider()
    if provider == "ollama":
        return _generate_text_ollama(system_prompt, user_message, history)
    return _generate_text_openai(system_prompt, user_message, history)


def _generate_text_openai(system_prompt: str, user_message: str, history: Optional[List[Dict[str, Any]]] = None) -> str:
    msgs = messages_to_langchain(system_prompt, user_message, history)
    client = ChatOpenAI(
        model=_openai_model(),
        temperature=settings.llm.temperature,
        api_key=settings.openai_api_key,
        timeout=60,
    )
    resp = client.invoke(msgs)
    return (resp.content or "").strip()


def _generate_text_ollama(system_prompt: str, user_message: str, history: Optional[List[Dict[str, Any]]] = None) -> str:
    msgs = messages_to_langchain(system_prompt, user_message, history)
    ollama_msgs = []
    for m in msgs:
        if isinstance(m, SystemMessage):
            ollama_msgs.append({"role": "system", "content": m.content})
        elif isinstance(m, HumanMessage):
            ollama_msgs.append({"role": "user", "content": m.content})
        elif isinstance(m, AIMessage):
            ollama_msgs.append({"role": "assistant", "content": m.content})
    payload = {"model": _ollama_model(), "messages": ollama_msgs, "stream": False}
    with httpx.Client(timeout=120.0) as client:
        r = client.post(f"{_ollama_base_url()}/api/chat", json=payload)
        r.raise_for_status()
        data = r.json()
    return (data.get("message") or {}).get("content", "").strip()


async def stream_text(system_prompt: str, user_message: str, history: Optional[List[Dict[str, Any]]] = None) -> AsyncIterator[str]:
    provider = _provider()
    if provider == "ollama":
        async for d in _stream_text_ollama(system_prompt, user_message, history):
            yield d
        return
    async for d in _stream_text_openai(system_prompt, user_message, history):
        yield d


async def _stream_text_openai(system_prompt: str, user_message: str, history: Optional[List[Dict[str, Any]]] = None) -> AsyncIterator[str]:
    msgs = messages_to_langchain(system_prompt, user_message, history)
    client = ChatOpenAI(
        model=_openai_model(),
        temperature=settings.llm.temperature,
        api_key=settings.openai_api_key,
        timeout=60,
    )
    # LangChain streaming
    async for chunk in client.astream(msgs):
        content = getattr(chunk, "content", None)
        if content:
            yield content


async def _stream_text_ollama(system_prompt: str, user_message: str, history: Optional[List[Dict[str, Any]]] = None) -> AsyncIterator[str]:
    msgs = messages_to_langchain(system_prompt, user_message, history)
    ollama_msgs = []
    for m in msgs:
        if isinstance(m, SystemMessage):
            ollama_msgs.append({"role": "system", "content": m.content})
        elif isinstance(m, HumanMessage):
            ollama_msgs.append({"role": "user", "content": m.content})
        elif isinstance(m, AIMessage):
            ollama_msgs.append({"role": "assistant", "content": m.content})
    payload = {"model": _ollama_model(), "messages": ollama_msgs, "stream": True}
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
