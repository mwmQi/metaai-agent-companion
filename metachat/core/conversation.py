"""Meta AI conversation and message identifiers."""

from __future__ import annotations

import secrets
import time

BASE62_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"


def encode_base62(value: int, pad_length: int) -> str:
    out = ""
    remaining = value
    while remaining > 0:
        out = BASE62_ALPHABET[remaining % 62] + out
        remaining //= 62
    return out.rjust(pad_length, "0")


def decode_base62(value: str) -> int:
    decoded = 0
    for char in value:
        index = BASE62_ALPHABET.find(char)
        if index < 0:
            raise ValueError(f"Invalid base62 character: {char}")
        decoded = decoded * 62 + index
    return decoded


def generate_conversation_id(now_ms: int | None = None) -> str:
    """Same packing the web client uses: ``c.`` + 19 base62 chars."""

    timestamp = (now_ms if now_ms is not None else int(time.time() * 1000)) & ((1 << 44) - 1)
    random_part = secrets.randbits(64)
    packed = (timestamp << 64) | random_part
    return f"c.{encode_base62(packed, 19)}"


def generate_event_id(conversation_id: str, now_ms: int | None = None) -> str | None:
    if not conversation_id.startswith("c."):
        return None
    try:
        packed_conversation = decode_base62(conversation_id[2:])
    except ValueError:
        return None
    conversation_random = packed_conversation & ((1 << 64) - 1)
    timestamp = (now_ms if now_ms is not None else int(time.time() * 1000)) & ((1 << 44) - 1)
    event_random = secrets.randbits(32)
    packed_event = (timestamp << (64 + 32)) | (conversation_random << 32) | event_random
    return f"e.{encode_base62(packed_event, 25)}"


def generate_numeric_message_id(now_ms: int | None = None) -> int:
    millis = now_ms if now_ms is not None else int(time.time() * 1000)
    return millis * 1000 + secrets.randbelow(1000) + secrets.randbits(12)


MODELS = {
    "muse-spark": {"mode": "think_fast", "thinking": False, "label": "Instant"},
    "muse-spark-thinking": {"mode": "think_hard", "thinking": True, "label": "Thinking"},
    "muse-spark-contemplating": {
        "mode": "think_hard",
        "thinking": True,
        "label": "Contemplating",
    },
}

DEFAULT_MODEL = "muse-spark"


def resolve_model(name: str | None) -> tuple[str, dict]:
    model = (name or DEFAULT_MODEL).strip().lower()
    if model not in MODELS:
        raise ValueError(
            f"Unknown model '{name}'. Choose one of: {', '.join(MODELS)}"
        )
    return model, MODELS[model]
