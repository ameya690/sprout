"""Local LLM via Ollama's /api/chat (streaming, with tool calling).

Use a model with tool support (llama3.1, qwen2.5, ...). Translates the
canonical Anthropic-shaped messages to Ollama's OpenAI-like format.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx

from sprout.agent.llm import LLMEvent, Message, Stop, TextDelta, ToolCall, ToolSpec


def to_ollama_messages(system: str, messages: list[Message]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = [{"role": "system", "content": system}]
    for m in messages:
        content = m["content"]
        if isinstance(content, str):
            out.append({"role": m["role"], "content": content})
            continue
        text = "".join(b["text"] for b in content if b["type"] == "text")
        calls = [
            {"function": {"name": b["name"], "arguments": b["input"]}}
            for b in content
            if b["type"] == "tool_use"
        ]
        results = [b for b in content if b["type"] == "tool_result"]
        if results:
            for r in results:
                out.append({"role": "tool", "content": str(r["content"])})
        elif calls:
            out.append({"role": "assistant", "content": text, "tool_calls": calls})
        else:
            out.append({"role": m["role"], "content": text})
    return out


def to_ollama_tools(tools: list[ToolSpec]) -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": t["name"],
                "description": t["description"],
                "parameters": t["input_schema"],
            },
        }
        for t in tools
    ]


class OllamaLLM:
    def __init__(self, base_url: str, model: str) -> None:
        self._client = httpx.AsyncClient(base_url=base_url, timeout=httpx.Timeout(60.0))
        self._model = model

    async def stream(
        self, system: str, messages: list[Message], tools: list[ToolSpec]
    ) -> AsyncIterator[LLMEvent]:
        body = {
            "model": self._model,
            "messages": to_ollama_messages(system, messages),
            "tools": to_ollama_tools(tools),
            "stream": True,
            "keep_alive": "30m",  # model reload costs seconds; keep it warm
            "options": {"temperature": 0.7, "num_predict": 300},
        }
        calls: list[ToolCall] = []
        reason = "end_turn"
        async with self._client.stream("POST", "/api/chat", json=body) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line:
                    continue
                chunk = json.loads(line)
                msg = chunk.get("message", {})
                if text := msg.get("content"):
                    yield TextDelta(text)
                for call in msg.get("tool_calls") or []:
                    fn = call["function"]
                    args = fn.get("arguments") or {}
                    if isinstance(args, str):
                        args = json.loads(args)
                    calls.append(
                        ToolCall(id=f"call_{uuid.uuid4().hex[:12]}", name=fn["name"], input=args)
                    )
                if chunk.get("done"):
                    reason = "max_tokens" if chunk.get("done_reason") == "length" else reason
        for c in calls:
            yield c
        yield Stop("tool_use" if calls else reason)

    async def complete(self, system: str, prompt: str) -> str:
        resp = await self._client.post(
            "/api/chat",
            json={
                "model": self._model,
                "stream": False,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": prompt},
                ],
            },
        )
        resp.raise_for_status()
        return str(resp.json()["message"]["content"]).strip()
