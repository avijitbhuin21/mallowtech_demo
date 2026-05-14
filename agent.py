"""Tool-using chat loop against OpenRouter (OpenAI-compatible)."""

import json
import logging
from typing import Any

from openai import AsyncOpenAI, OpenAI

import config
import rag
import reservations
from prompts import SYSTEM_PROMPT

log = logging.getLogger(__name__)

_client = OpenAI(api_key=config.OPENROUTER_API_KEY, base_url=config.OPENROUTER_BASE_URL)
_async_client = AsyncOpenAI(api_key=config.OPENROUTER_API_KEY, base_url=config.OPENROUTER_BASE_URL)

TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "gather_data",
            "description": (
                "Retrieve relevant passages from the hotel's official document to answer a question. "
                "Use this for any factual hotel question (food, dining, location, hygiene, "
                "policies, amenities, check-in, cancellation, etc.)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "The user's question, or a focused rewording of it.",
                    }
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_reservation",
            "description": (
                "Create a new hotel reservation. Only call after you have collected ALL "
                "required fields from the user."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "guest_name": {"type": "string", "description": "Full name of the primary guest."},
                    "email": {"type": "string", "description": "Contact email address."},
                    "check_in": {"type": "string", "description": "ISO date YYYY-MM-DD."},
                    "check_out": {"type": "string", "description": "ISO date YYYY-MM-DD; must be after check_in."},
                    "room_type": {"type": "string", "description": "e.g. standard, deluxe, suite."},
                },
                "required": ["guest_name", "email", "check_in", "check_out", "room_type"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_reservation",
            "description": (
                "Look up a single reservation by its ID. The user MUST provide the ID in "
                "the format RSV-XXXXXX. There is no search-by-name capability."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "reservation_id": {"type": "string", "description": "Format: RSV-XXXXXX"}
                },
                "required": ["reservation_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "find_reservation_by_email",
            "description": (
                "Look up all active (confirmed) reservations for a given email address. "
                "Use this when the user wants to cancel but provides their email instead of a reservation ID. "
                "After showing the results, always ask the user to confirm the reservation ID before cancelling."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "email": {"type": "string", "description": "The guest's email address."}
                },
                "required": ["email"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "cancel_reservation",
            "description": "Cancel a reservation by its ID (format RSV-XXXXXX). Only call after the user has explicitly confirmed the ID.",
            "parameters": {
                "type": "object",
                "properties": {
                    "reservation_id": {"type": "string", "description": "Format: RSV-XXXXXX"}
                },
                "required": ["reservation_id"],
            },
        },
    },
]


def _preview(value: Any, limit: int = 80) -> str:
    s = str(value)
    return s[:limit] + "…" if len(s) > limit else s


def _log_tool(name: str, args: dict[str, Any], result: dict[str, Any]) -> None:
    divider = "─" * 60
    arg_lines = "\n".join(f"    {k}: {_preview(v)}" for k, v in args.items())
    if "error" in result:
        out_line = f"    error: {result['error']}"
    elif "passages" in result:
        passages = result["passages"]
        preview = _preview(passages[0]) if passages else "(empty)"
        out_line = f"    passages ({len(passages)} chunks): {preview}"
    elif "reservations" in result:
        rows = result["reservations"]
        preview = _preview(rows[0]) if rows else "(none)"
        out_line = f"    reservations ({len(rows)} found): {preview}"
    else:
        out_line = "\n".join(f"    {k}: {_preview(v)}" for k, v in result.items())
    log.info(
        "\n%s\n  TOOL CALL  →  %s\n  args:\n%s\n  output:\n%s\n%s",
        divider, name, arg_lines, out_line, divider,
    )


def _run_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
    try:
        if name == "gather_data":
            passages = rag.retrieve(args.get("query", ""), k=4)
            result = {"passages": passages}
        elif name == "create_reservation":
            result = reservations.create_reservation(
                guest_name=args.get("guest_name", ""),
                email=args.get("email", ""),
                check_in=args.get("check_in", ""),
                check_out=args.get("check_out", ""),
                room_type=args.get("room_type", ""),
            )
        elif name == "get_reservation":
            res = reservations.get_reservation(args.get("reservation_id", ""))
            result = res or {"error": "Reservation not found."}
        elif name == "find_reservation_by_email":
            rows = reservations.get_reservations_by_email(args.get("email", ""))
            result = {"reservations": rows} if rows else {"error": "No confirmed reservations found for that email."}
        elif name == "cancel_reservation":
            res = reservations.cancel_reservation(args.get("reservation_id", ""))
            result = res or {"error": "Reservation not found."}
        else:
            result = {"error": f"Unknown tool: {name}"}
    except ValueError as e:
        result = {"error": str(e)}
    except Exception:
        log.exception("Tool %s crashed", name)
        result = {"error": f"Tool failed unexpectedly"}
    _log_tool(name, args, result)
    return result


async def chat_stream(
    history: list[dict[str, Any]],
    user_message: str,
    result: dict[str, Any],
    max_iterations: int = 5,
):
    """
    Async generator that streams text chunks from the final LLM response.
    Tool-call iterations are handled transparently before streaming begins.
    Populates result['history'] (sans system prompt) when exhausted.
    """
    messages: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT}]
    messages.extend(history)
    messages.append({"role": "user", "content": user_message})

    for _ in range(max_iterations):
        stream = await _async_client.chat.completions.create(
            model=config.LLM_MODEL,
            messages=messages,
            tools=TOOLS,
            tool_choice="auto",
            stream=True,
        )

        content_parts: list[str] = []
        tool_calls_map: dict[int, dict] = {}
        has_tool_calls = False

        async for chunk in stream:
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta

            if delta.tool_calls:
                has_tool_calls = True
                for tc in delta.tool_calls:
                    idx = tc.index
                    if idx not in tool_calls_map:
                        tool_calls_map[idx] = {"id": "", "name": "", "arguments": ""}
                    if tc.id:
                        tool_calls_map[idx]["id"] = tc.id
                    if tc.function and tc.function.name:
                        tool_calls_map[idx]["name"] = tc.function.name
                    if tc.function and tc.function.arguments:
                        tool_calls_map[idx]["arguments"] += tc.function.arguments

            if delta.content:
                content_parts.append(delta.content)
                if not has_tool_calls:
                    yield delta.content

        content = "".join(content_parts)

        if not has_tool_calls:
            messages.append({"role": "assistant", "content": content})
            result["history"] = messages[1:]
            return

        tool_calls_list = [
            {
                "id": tool_calls_map[i]["id"],
                "type": "function",
                "function": {
                    "name": tool_calls_map[i]["name"],
                    "arguments": tool_calls_map[i]["arguments"],
                },
            }
            for i in sorted(tool_calls_map.keys())
        ]
        messages.append({"role": "assistant", "content": content, "tool_calls": tool_calls_list})

        for tc in tool_calls_list:
            try:
                args = json.loads(tc["function"]["arguments"] or "{}")
            except json.JSONDecodeError:
                args = {}
            tool_result = _run_tool(tc["function"]["name"], args)
            messages.append({
                "role": "tool",
                "tool_call_id": tc["id"],
                "content": json.dumps(tool_result),
            })

    fallback = "Sorry, I couldn't complete that request after several attempts."
    yield fallback
    messages.append({"role": "assistant", "content": fallback})
    result["history"] = messages[1:]


def chat(
    history: list[dict[str, Any]],
    user_message: str,
    max_iterations: int = 5,
) -> tuple[str, list[dict[str, Any]]]:
    messages: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT}]
    messages.extend(history)
    messages.append({"role": "user", "content": user_message})

    for _ in range(max_iterations):
        resp = _client.chat.completions.create(
            model=config.LLM_MODEL,
            messages=messages,
            tools=TOOLS,
            tool_choice="auto",
        )
        msg = resp.choices[0].message

        assistant_entry: dict[str, Any] = {"role": "assistant", "content": msg.content or ""}
        if msg.tool_calls:
            assistant_entry["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {"name": tc.function.name, "arguments": tc.function.arguments or "{}"},
                }
                for tc in msg.tool_calls
            ]
        messages.append(assistant_entry)

        if not msg.tool_calls:
            return msg.content or "", messages[1:]  # strip system

        for tc in msg.tool_calls:
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            result = _run_tool(tc.function.name, args)
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": json.dumps(result),
                }
            )

    return "Sorry, I couldn't complete that request after several attempts.", messages[1:]
