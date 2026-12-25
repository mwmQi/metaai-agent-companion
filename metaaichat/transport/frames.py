"""Binary Data-Gateway (DGW) frames for the Meta AI web chat gateway.

The Meta AI web client talks to ``wss://gateway.meta.ai/ws/clippy`` using a
small framing protocol: a 6-byte header (type, sub-session, u24le length)
followed by a JSON envelope.  Prompt payloads are protobuf messages captured
from the web client and stored as base64 templates; per-turn values
(conversation id, prompt text, message ids, timestamps) are patched into the
template by field path, exactly like the site's own client does.

No network code lives here, which makes the frame builder easy to unit test.
"""

from __future__ import annotations

import base64
import json
import time
import uuid
from typing import Any, Iterable

PROMPT_FRAME_TYPE = 0x0D
PROMPT_FRAME_FLAG = 0x80
INTRO_FRAME_TYPE = 0x0F


# ── protobuf wire helpers ────────────────────────────────────────────────────


def encode_varint(value: int) -> bytes:
    out = bytearray()
    v = int(value)
    while v >= 0x80:
        out.append((v & 0x7F) | 0x80)
        v >>= 7
    out.append(v & 0x7F)
    return bytes(out)


def decode_varint(data: bytes, offset: int) -> tuple[int, int]:
    shift = 0
    value = 0
    off = offset
    while True:
        byte = data[off]
        off += 1
        value |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            return value, off
        shift += 7
        if shift > 63:
            raise ValueError("Varint too long")


def parse_proto_fields(data: bytes) -> list[dict[str, Any]]:
    fields: list[dict[str, Any]] = []
    offset = 0
    while offset < len(data):
        tag, offset = decode_varint(data, offset)
        number = tag >> 3
        wire = tag & 0x07
        if wire == 0:
            value, offset = decode_varint(data, offset)
        elif wire == 1:
            value = int.from_bytes(data[offset : offset + 8], "little")
            offset += 8
        elif wire == 2:
            length, offset = decode_varint(data, offset)
            value = data[offset : offset + length]
            offset += length
        elif wire == 5:
            value = int.from_bytes(data[offset : offset + 4], "little")
            offset += 4
        else:
            raise ValueError(f"Unsupported wire type: {wire}")
        fields.append({"number": number, "wire": wire, "value": value})
    return fields


def serialize_proto_fields(fields: Iterable[dict[str, Any]]) -> bytes:
    parts: list[bytes] = []
    for field in fields:
        wire = field["wire"]
        parts.append(encode_varint((field["number"] << 3) | wire))
        value = field["value"]
        if wire == 0:
            parts.append(encode_varint(int(value)))
        elif wire == 1:
            parts.append(int(value).to_bytes(8, "little"))
        elif wire == 2:
            raw = value if isinstance(value, (bytes, bytearray)) else str(value).encode()
            parts.append(encode_varint(len(raw)))
            parts.append(bytes(raw))
        elif wire == 5:
            parts.append(int(value).to_bytes(4, "little"))
        else:
            raise ValueError(f"Unsupported wire type: {wire}")
    return b"".join(parts)


def _field(fields: list[dict[str, Any]], number: int) -> dict[str, Any] | None:
    return next((f for f in fields if f["number"] == number), None)


def _traverse(fields: list[dict[str, Any]], path: list[int], mutate) -> bool:
    if not path:
        return False
    field = _field(fields, path[0])
    if field is None or not isinstance(field["value"], (bytes, bytearray)):
        return False
    if len(path) == 1:
        mutate(field)
        return True
    nested = parse_proto_fields(bytes(field["value"]))
    if _traverse(nested, path[1:], mutate):
        field["value"] = serialize_proto_fields(nested)
        return True
    return False


def write_u24_le(value: int, buf: bytearray, offset: int) -> None:
    buf[offset] = value & 0xFF
    buf[offset + 1] = (value >> 8) & 0xFF
    buf[offset + 2] = (value >> 16) & 0xFF


# ── frames ───────────────────────────────────────────────────────────────────


def build_intro_frame(conversation_id: str) -> bytes:
    payload = json.dumps(
        {
            "x-dgw-app-x-ecto-conversation-id": conversation_id,
            "x-dgw-app-client-payload-type": "PROTO_INSIDE_JSON",
        },
        separators=(",", ":"),
    ).encode()
    header = bytearray(6)
    header[0] = INTRO_FRAME_TYPE
    write_u24_le(len(payload), header, 3)
    return bytes(header) + payload


def build_attachment(
    media_id: int | str,
    mime_type: str,
    filename: str,
    *,
    attachment_type: int = 2,
    fbtype: int = 2,
    location: int = 0,
) -> bytes:
    """Build the prompt.attachments[] submessage for an uploaded file."""

    try:
        fbid = int(media_id)
    except (TypeError, ValueError):
        fbid = 0
    ident = serialize_proto_fields(
        [
            {"number": 1, "wire": 0, "value": fbid},
            {"number": 2, "wire": 0, "value": fbtype},
        ]
    )
    return serialize_proto_fields(
        [
            {"number": 1, "wire": 2, "value": ident},
            {"number": 2, "wire": 0, "value": attachment_type},
            {"number": 3, "wire": 2, "value": b""},
            {"number": 5, "wire": 0, "value": location},
            {"number": 6, "wire": 2, "value": mime_type.encode()},
            {"number": 7, "wire": 2, "value": filename.encode()},
        ]
    )


def build_prompt_frame(
    prompt: str,
    conversation_id: str,
    template_b64: str,
    *,
    request_id: str | None = None,
    user_message_id: str | None = None,
    submitted_ms: int | None = None,
    unique_message_id: int | None = None,
    message_seq: int = 0,
    attachments: list[bytes] | None = None,
) -> bytes:
    """Patch a captured prompt template and wrap it in a DGW frame."""

    request_id = request_id or str(uuid.uuid4())
    user_message_id = user_message_id or str(uuid.uuid4())
    submitted_ms = submitted_ms if submitted_ms is not None else int(time.time() * 1000)
    if unique_message_id is None:
        unique_message_id = int(f"{submitted_ms}{uuid.uuid4().int % 10000:04d}")

    raw = base64.b64decode(template_b64)
    fields = parse_proto_fields(raw)

    # 1.1.5.5.1 → conversation uuid, inside a double-wrapped envelope.
    _traverse(
        fields,
        [1, 1, 5, 5, 1],
        lambda f: f.__setitem__("value", conversation_id.encode()),
    )

    # 2.1.1 → user message id
    def patch_msg_id(f: dict[str, Any]) -> None:
        nested = parse_proto_fields(bytes(f["value"]))
        inner = _field(nested, 1)
        if inner is not None:
            inner["value"] = user_message_id.encode()
        f["value"] = serialize_proto_fields(nested)

    _traverse(fields, [2, 1], patch_msg_id)

    # 2.1.2 → conversation id + timestamps
    def patch_conv_ts(f: dict[str, Any]) -> None:
        nested = parse_proto_fields(bytes(f["value"]))
        f1, f2, f3 = _field(nested, 1), _field(nested, 2), _field(nested, 3)
        if f1 is not None:
            f1["value"] = conversation_id.encode()
        if f2 is not None:
            f2["value"] = submitted_ms
        if f3 is not None:
            f3["value"] = unique_message_id
        f["value"] = serialize_proto_fields(nested)

    _traverse(fields, [2, 1, 2], patch_conv_ts)

    # 2.2 → prompt text
    def patch_prompt(f: dict[str, Any]) -> None:
        nested = parse_proto_fields(bytes(f["value"]))
        f2 = _field(nested, 2)
        if f2 is not None:
            f2["value"] = prompt.encode()
        f["value"] = serialize_proto_fields(nested)

    _traverse(fields, [2], patch_prompt)

    # 1.5 → client timestamps
    def patch_ts(f: dict[str, Any]) -> None:
        nested = parse_proto_fields(bytes(f["value"]))
        f1, f3 = _field(nested, 1), _field(nested, 3)
        if f1 is not None:
            f1["value"] = submitted_ms + 1
        if f3 is not None:
            f3["value"] = submitted_ms
        f["value"] = serialize_proto_fields(nested)

    _traverse(fields, [1, 5], patch_ts)

    # 1.6 → request id
    def patch_request_id(f: dict[str, Any]) -> None:
        nested = parse_proto_fields(bytes(f["value"]))
        f6 = _field(nested, 6)
        if f6 is not None:
            f6["value"] = request_id.encode()
        f["value"] = serialize_proto_fields(nested)

    _traverse(fields, [1], patch_request_id)

    # 1.10.4 → conversation id (second copy)
    def patch_conv_second(f: dict[str, Any]) -> None:
        nested = parse_proto_fields(bytes(f["value"]))
        f4 = _field(nested, 4)
        if f4 is not None:
            f4["value"] = conversation_id.encode()
        f["value"] = serialize_proto_fields(nested)

    _traverse(fields, [1, 10], patch_conv_second)

    if attachments:
        prompt_field = _field(fields, 2)
        if prompt_field is not None and isinstance(prompt_field["value"], (bytes, bytearray)):
            nested = parse_proto_fields(bytes(prompt_field["value"]))
            for blob in attachments:
                nested.append({"number": 3, "wire": 2, "value": blob})
            prompt_field["value"] = serialize_proto_fields(nested)

    payload_b64 = base64.b64encode(serialize_proto_fields(fields)).decode()
    inner = json.dumps(
        {"req-id": request_id, "payload": payload_b64}, separators=(",", ":")
    ).encode()
    msg_body = bytes([message_seq & 0xFF, PROMPT_FRAME_FLAG]) + inner

    header = bytearray(6)
    header[0] = PROMPT_FRAME_TYPE
    header[1] = 0
    header[2] = 0
    write_u24_le(len(msg_body), header, 3)
    return bytes(header) + msg_body


# ── gateway text parsing ─────────────────────────────────────────────────────


def parse_json_events(payload: str) -> list[dict[str, Any]]:
    """Extract every top-level JSON object in a gateway text frame."""

    events: list[dict[str, Any]] = []
    start: int | None = None
    depth = 0
    in_string = False
    escape = False
    for i, ch in enumerate(payload):
        if start is None:
            if ch == "{":
                start = i
                depth = 1
                in_string = False
                escape = False
            continue
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0 and start is not None:
                try:
                    events.append(json.loads(payload[start : i + 1]))
                except json.JSONDecodeError:
                    pass
                start = None
    return events


def collect_sections(events: Iterable[str]) -> list[dict[str, Any]]:
    """Return every section snapshot seen in gateway events (for media)."""

    out: list[dict[str, Any]] = []
    for raw in events or []:
        for evt in parse_json_events(raw):
            sections = evt.get("sections") or (evt.get("response") or {}).get("sections")
            if isinstance(sections, list):
                out.extend(s for s in sections if isinstance(s, dict))
    return out


def collect_answer(response: dict[str, Any], events: Iterable[str]) -> tuple[str, list[str]]:
    """Fold gateway frames into (full text, deltas) like the web client."""

    accumulated = ""
    deltas: list[str] = []

    for raw in events:
        for evt in parse_json_events(raw):
            sections = evt.get("sections") or (evt.get("response") or {}).get("sections")
            if sections:
                for section in sections:
                    text = (
                        ((section or {}).get("view_model") or {})
                        .get("primitive", {})
                        .get("text", "")
                    )
                    if text and text != accumulated:
                        if accumulated and text.startswith(accumulated):
                            deltas.append(text[len(accumulated) :])
                        else:
                            deltas.append(text)
                        accumulated = text
            for op in evt.get("operations") or []:
                if (
                    op.get("op") == "delta"
                    and op.get("path") == "/sections/0/view_model/primitive/text"
                    and isinstance(op.get("value"), str)
                ):
                    deltas.append(op["value"])
                    accumulated += op["value"]
    return accumulated, deltas
