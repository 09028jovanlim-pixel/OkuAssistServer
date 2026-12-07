"""
Talks to an AI service that uses the "Anthropic Messages" format (for example ILMU at https://api.ilmu.ai/anthropic).

The other format the server knows is the "OpenAI chat" format (see agent.py). Which one is used is set by
LLM_PROVIDER in the .env file.

Format facts (from Anthropic's Messages API):
  - POST {base}/v1/messages with headers x-api-key and anthropic-version
  - the system text is its own field, not a message
  - messages must start with 'user' and alternate user / assistant
  - the model asks for a tool with a content block {"type": "tool_use", "id", "name", "input"}
  - we answer in the next user message with {"type": "tool_result", "tool_use_id", "content"}
"""
import logging

import httpx

from .config import settings

log = logging.getLogger("oku.llm")

API_VERSION = "2023-06-01"


class LlmError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def to_anthropic_tools(specs: list[dict]) -> list[dict]:
    """OpenAI-style tool list -> Anthropic-style tool list."""
    out = []
    for s in specs:
        f = s["function"]
        out.append(
            {
                "name": f["name"],
                "description": f.get("description", ""),
                "input_schema": f.get("parameters") or {"type": "object", "properties": {}},
            }
        )
    return out


def history_to_messages(history: list[dict], user_text: str) -> list[dict]:
    """Chat history + the new question -> messages that start with 'user' and alternate roles."""
    merged: list[dict] = []
    for h in [*history, {"role": "user", "content": user_text}]:
        role, text = h.get("role"), str(h.get("content") or "").strip()
        if role not in ("user", "assistant") or not text:
            continue
        if merged and merged[-1]["role"] == role:
            merged[-1]["content"] += "\n" + text
        else:
            merged.append({"role": role, "content": text})
    while merged and merged[0]["role"] != "user":
        merged.pop(0)  # the service wants the first message to come from the user
    return merged


def split_content(blocks: list[dict]) -> tuple[str, list[dict], list[dict]]:
    """(text, tool_uses, blocks_to_send_back). Anything else, such as 'thinking' blocks, is left out."""
    text_parts, tool_uses, keep = [], [], []
    for b in blocks or []:
        if not isinstance(b, dict):
            continue
        if b.get("type") == "text" and b.get("text"):
            text_parts.append(b["text"])
            keep.append({"type": "text", "text": b["text"]})
        elif b.get("type") == "tool_use" and b.get("name"):
            call = {"id": str(b.get("id") or ""), "name": b["name"], "input": b.get("input") or {}}
            tool_uses.append(call)
            keep.append({"type": "tool_use", **call})
    return "".join(text_parts).strip(), tool_uses, keep


async def create_message(system: str, messages: list[dict], tools: list[dict], transport=None) -> dict:
    """One request to the AI service. Returns the answer as a dict. Raises LlmError with a friendly message."""
    if not settings.llm_api_key:
        raise LlmError(503, "The AI is not set up yet. Add LLM_API_KEY to the server .env file.")
    url = settings.llm_base_url.rstrip("/") + "/v1/messages"
    headers = {
        "x-api-key": settings.llm_api_key,
        "anthropic-version": API_VERSION,
        "content-type": "application/json",
    }
    body = {
        "model": settings.llm_model,
        "max_tokens": settings.llm_max_tokens,
        "system": system,
        "messages": messages,
        "temperature": 0.2,
    }
    if tools:
        body["tools"] = tools  # some services refuse an empty tool list
    try:
        async with httpx.AsyncClient(timeout=settings.llm_timeout_seconds, transport=transport) as client:
            r = await client.post(url, json=body, headers=headers)
    except httpx.HTTPError:
        log.exception("Could not reach the AI service")
        raise LlmError(503, "Could not reach the AI service. Please try again.")

    if r.status_code == 200:
        try:
            return r.json()
        except ValueError:
            raise LlmError(502, "The AI service gave an answer the server could not read.")

    try:
        detail = str((r.json().get("error") or {}).get("message", ""))[:200]
    except (ValueError, AttributeError):
        detail = ""
    log.warning("AI service answered %s: %s", r.status_code, detail)
    if r.status_code in (401, 403):
        raise LlmError(502, "The AI service did not accept the server's key. Check LLM_API_KEY.")
    if r.status_code == 404:
        raise LlmError(502, "The AI service address or model was not found. Check LLM_BASE_URL and LLM_MODEL.")
    if r.status_code == 429:
        raise LlmError(429, "The AI service is busy or its limit was reached. Please try again in a minute.")
    raise LlmError(502, f"The AI service returned an error ({r.status_code}). Check LLM_MODEL and that it supports tools.")
