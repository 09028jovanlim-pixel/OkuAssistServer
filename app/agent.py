"""
The agent loop:
  1. Send the conversation + tool list to the AI model.
  2. If the model asks to use tools, run them, give the results back, and repeat.
  3. When the model answers in plain text, that is the reply.
"""
import json
import logging
from datetime import date, datetime
from zoneinfo import ZoneInfo

from openai import AsyncOpenAI

from .accessibility import FEATURE_LABELS
from .config import settings
from .llm_anthropic import create_message, history_to_messages, split_content, to_anthropic_tools
from .prompt import build_system_prompt
from .schemas import Action, ChatRequest, ChatResponse
from .tools import TOOL_SPECS, ToolContext, build_place_map, run_tool

log = logging.getLogger("oku.agent")

MAX_STEPS = 6  # stops a confused model from looping forever
MAX_HISTORY = 10

_client = AsyncOpenAI(
    base_url=settings.llm_base_url,
    api_key=settings.llm_api_key,
    timeout=settings.llm_timeout_seconds,
)


def _parse_date(value: str | None, fallback: date) -> date:
    try:
        return date.fromisoformat(value) if value else fallback
    except ValueError:
        return fallback


async def run_agent(req: ChatRequest) -> ChatResponse:
    kl_now = datetime.now(ZoneInfo("Asia/Kuala_Lumpur"))
    today = _parse_date(req.today, kl_now.date())
    now_hhmm = req.now if req.now and len(req.now) == 5 else kl_now.strftime("%H:%M")

    needs = [n for n in req.profile.needs if n in FEATURE_LABELS]  # ignore unknown names
    ctx = ToolContext(
        needs=needs,
        tasks=[t.model_dump() for t in req.tasks],
        today=today,
        places=build_place_map(req.places),
    )

    system_prompt = build_system_prompt(req.profile.name, req.profile.disabilities, needs, today, now_hhmm)

    if settings.llm_provider.strip().lower() == "anthropic":
        return await _run_anthropic(req, system_prompt, ctx)

    messages: list[dict] = [{"role": "system", "content": system_prompt}]
    messages += [h.model_dump() for h in req.history[-MAX_HISTORY:]]
    messages.append({"role": "user", "content": req.message})

    for _ in range(MAX_STEPS):
        resp = await _client.chat.completions.create(
            model=settings.llm_model,
            messages=messages,
            tools=TOOL_SPECS,
            temperature=0.2,
        )
        msg = resp.choices[0].message
        calls = msg.tool_calls or []

        if not calls:
            reply = (msg.content or "").strip() or "Sorry, I could not find an answer. Please try again."
            return ChatResponse(reply=reply, actions=[Action(**a) for a in ctx.actions])

        messages.append(
            {
                "role": "assistant",
                "content": msg.content or "",
                "tool_calls": [
                    {
                        "id": c.id,
                        "type": "function",
                        "function": {"name": c.function.name, "arguments": c.function.arguments},
                    }
                    for c in calls
                ],
            }
        )
        for c in calls:
            try:
                args = json.loads(c.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            if not isinstance(args, dict):
                args = {}
            result = run_tool(c.function.name, args, ctx)
            log.info("tool %s(%s) -> %s", c.function.name, args, str(result)[:200])
            messages.append(
                {"role": "tool", "tool_call_id": c.id, "content": json.dumps(result, ensure_ascii=False)}
            )

    return ChatResponse(
        reply="I could not finish that request. Please try asking in a simpler way.",
        actions=[Action(**a) for a in ctx.actions],
    )


async def _run_anthropic(req: ChatRequest, system_prompt: str, ctx: ToolContext, transport=None) -> ChatResponse:
    """The same loop as above, for services that use the Anthropic Messages format."""
    tools = to_anthropic_tools(TOOL_SPECS)
    history = [h.model_dump() for h in req.history[-MAX_HISTORY:]]
    messages = history_to_messages(history, req.message)

    for _ in range(MAX_STEPS):
        resp = await create_message(system_prompt, messages, tools, transport=transport)
        text, tool_uses, keep = split_content(resp.get("content") or [])

        if not tool_uses:
            reply = text or "Sorry, I could not find an answer. Please try again."
            return ChatResponse(reply=reply, actions=[Action(**a) for a in ctx.actions])

        messages.append({"role": "assistant", "content": keep})
        results = []
        for c in tool_uses:
            args = c["input"] if isinstance(c["input"], dict) else {}
            result = run_tool(c["name"], args, ctx)
            log.info("tool %s(%s) -> %s", c["name"], args, str(result)[:200])
            results.append(
                {"type": "tool_result", "tool_use_id": c["id"], "content": json.dumps(result, ensure_ascii=False)}
            )
        messages.append({"role": "user", "content": results})

    return ChatResponse(
        reply="I could not finish that request. Please try asking in a simpler way.",
        actions=[Action(**a) for a in ctx.actions],
    )
