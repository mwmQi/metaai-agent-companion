"""High-level chat orchestration used by the CLI and REPL."""

from __future__ import annotations

from typing import Any

from .conversation import (
    generate_conversation_id,
    resolve_model,
)
from .store import normalize_cookie, record_exchange
from ..transport.backend import AuthError, ChatResult, MetaAiClient, MetaAiError


def _client_for(state: dict[str, Any], timeout: int, ws_timeout: int) -> MetaAiClient:
    cookie = normalize_cookie(state.get("cookie"))
    if not cookie:
        raise AuthError(
            "No Meta AI session cookie saved. Run `metaaichat auth login --cookie <ecto_1_sess>` first."
        )
    return MetaAiClient(cookie, timeout=timeout, ws_timeout=ws_timeout)


def send_message(
    state: dict[str, Any],
    prompt: str,
    *,
    model: str | None = None,
    conversation_id: str | None = None,
    new_conversation: bool = False,
    files: list[str] | None = None,
    timeout: int = 60,
    ws_timeout: int = 180,
) -> tuple[dict[str, Any], ChatResult]:
    """Send one turn. Mutates ``state`` with the new transcript entry."""

    prompt = (prompt or "").strip()
    if not prompt:
        raise ValueError("Prompt must not be empty")

    model_name, info = resolve_model(model or state.get("default_model"))
    client = _client_for(state, timeout, ws_timeout)

    if new_conversation or not conversation_id:
        conversation_id = generate_conversation_id()
        is_new = True
    else:
        is_new = conversation_id not in state["conversations"]

    uploaded = []
    for path in files or []:
        uploaded.append(client.upload_file(path))

    result = client.chat(
        prompt,
        conversation_id=conversation_id,
        is_new_conversation=is_new,
        model_mode=info["mode"],
        attachments=uploaded,
    )

    conv = record_exchange(
        state,
        conversation_id,
        prompt,
        result.content,
        model_name,
        result.branch_path,
    )
    summary = {
        "conversation_id": conversation_id,
        "model": model_name,
        "model_label": info["label"],
        "content": result.content,
        "deltas": result.deltas,
        "request_id": result.request_id,
        "elapsed_ms": result.elapsed_ms,
        "media": result.media,
        "attachments": uploaded,
        "title": conv.get("title"),
        "is_new_conversation": is_new,
    }
    return summary, result
