"""Unit tests for the offline Meta AI protocol + state layers."""

from __future__ import annotations

import base64
import json
import os
import sys

import pytest

from metaaichat.core import conversation as conv
from metaaichat.core import store as sess
from metaaichat.transport import frames
from metaaichat.transport.templates import (
    META_WS_CHAT_TEMPLATE_B64,
    META_WS_HOME_TEMPLATE_B64,
)


# ── identifiers ──────────────────────────────────────────────────────────────


def test_conversation_id_shape_and_roundtrip():
    cid = conv.generate_conversation_id(now_ms=1_760_000_000_000)
    assert cid.startswith("c.")
    assert len(cid) == 21
    # base62 round-trip preserves the packed value
    packed = conv.decode_base62(cid[2:])
    assert conv.encode_base62(packed, 19) == cid[2:]
    # high bits carry the millisecond timestamp
    assert packed >> 64 == (1_760_000_000_000 & ((1 << 44) - 1))


def test_conversation_ids_are_unique():
    ids = {conv.generate_conversation_id() for _ in range(50)}
    assert len(ids) == 50


def test_event_id_requires_c_prefix():
    assert conv.generate_event_id("not-a-conv") is None
    event = conv.generate_event_id(conv.generate_conversation_id())
    assert event and event.startswith("e.") and len(event) == 27


def test_numeric_message_id_is_numeric_and_unique():
    a = conv.generate_numeric_message_id(1_760_000_000_000)
    b = conv.generate_numeric_message_id(1_760_000_000_000)
    assert str(a).isdigit() and len(str(a)) >= 16
    assert a != b


def test_resolve_model():
    assert conv.resolve_model(None)[0] == conv.DEFAULT_MODEL
    name, info = conv.resolve_model("muse-spark-thinking")
    assert name == "muse-spark-thinking" and info["mode"] == "think_hard"
    with pytest.raises(ValueError):
        conv.resolve_model("gpt-4")


# ── protobuf + frames ────────────────────────────────────────────────────────


def test_varint_roundtrip():
    for value in (0, 1, 127, 128, 300, 2**31, 2**40):
        encoded = frames.encode_varint(value)
        decoded, offset = frames.decode_varint(encoded, 0)
        assert decoded == value and offset == len(encoded)


def test_proto_fields_roundtrip():
    original = frames.parse_proto_fields(base64.b64decode(META_WS_HOME_TEMPLATE_B64))
    again = frames.parse_proto_fields(frames.serialize_proto_fields(original))
    assert [(f["number"], f["wire"]) for f in original] == [
        (f["number"], f["wire"]) for f in again
    ]


def test_build_intro_frame():
    frame = frames.build_intro_frame("c.abc")
    assert frame[0] == frames.INTRO_FRAME_TYPE
    length = frame[3] | (frame[4] << 8) | (frame[5] << 16)
    assert length == len(frame) - 6
    payload = json.loads(frame[6:])
    assert payload["x-dgw-app-x-ecto-conversation-id"] == "c.abc"


@pytest.mark.parametrize("template", [META_WS_HOME_TEMPLATE_B64, META_WS_CHAT_TEMPLATE_B64])
def test_build_prompt_frame_patches_prompt_and_ids(template):
    cid = conv.generate_conversation_id()
    frame = frames.build_prompt_frame(
        "hello meta",
        cid,
        template,
        request_id="req-123",
        user_message_id="msg-456",
        submitted_ms=1_760_000_000_000,
    )
    assert frame[0] == frames.PROMPT_FRAME_TYPE
    assert frame[7] == frames.PROMPT_FRAME_FLAG
    length = frame[3] | (frame[4] << 8) | (frame[5] << 16)
    assert length == len(frame) - 6

    envelope = json.loads(frame[8:].decode())
    assert envelope["req-id"] == "req-123"
    inner = base64.b64decode(envelope["payload"])
    assert b"hello meta" in inner
    assert cid.encode() in inner
    assert b"msg-456" in inner

    # The nested prompt field must hold exactly the prompt bytes.
    fields = frames.parse_proto_fields(inner)
    field2 = next(f for f in fields if f["number"] == 2)
    nested = frames.parse_proto_fields(field2["value"])
    prompt_field = next(f for f in nested if f["number"] == 2)
    assert prompt_field["value"] == b"hello meta"


def test_build_prompt_frame_reflects_prompt_length():
    cid = conv.generate_conversation_id()
    short = frames.build_prompt_frame("hi", cid, META_WS_HOME_TEMPLATE_B64)
    long = frames.build_prompt_frame("hi" * 200, cid, META_WS_HOME_TEMPLATE_B64)
    assert len(long) > len(short)


def test_parse_json_events_handles_multiple_objects():
    payload = 'junk{"type":"patch","operations":[]}gap{"sections":[{"view_model":{}}]}'
    events = frames.parse_json_events(payload)
    assert len(events) == 2 and events[0]["type"] == "patch"


def test_collect_answer_full_then_patch():
    events = [
        json.dumps({"type": "full", "sections": [{"view_model": {"primitive": {"text": "Hel"}}}]}),
        json.dumps(
            {
                "type": "patch",
                "operations": [
                    {"op": "delta", "path": "/sections/0/view_model/primitive/text", "value": "lo"}
                ],
            }
        ),
    ]
    content, deltas = frames.collect_answer({}, events)
    assert content == "Hello"
    assert "".join(deltas) == "Hello"


def test_collect_answer_final_snapshot_replaces_partial():
    events = [
        json.dumps({"type": "full", "sections": [{"view_model": {"primitive": {"text": "Hi"}}}]}),
        json.dumps({"sections": [{"view_model": {"primitive": {"text": "Hi there"}}}]}),
    ]
    content, deltas = frames.collect_answer({}, events)
    assert content == "Hi there"


# ── state helpers ────────────────────────────────────────────────────────────


def test_normalize_cookie_variants():
    assert sess.normalize_cookie("abc123") == "ecto_1_sess=abc123"
    assert sess.normalize_cookie("ecto_1_sess=abc; foo=bar") == "ecto_1_sess=abc; foo=bar"
    assert sess.normalize_cookie("Cookie: ecto_1_sess=abc") == "ecto_1_sess=abc"
    assert sess.normalize_cookie("  ") is None
    assert sess.normalize_cookie(None) is None


def test_mask_secret():
    assert sess.mask_secret(None) == "(none)"
    masked = sess.mask_secret("ecto_1_sess=supersecretvalue")
    assert masked.startswith("ecto_1") and "supersecret" not in masked


def test_state_roundtrip_with_lock(tmp_path):
    state = sess.load_state(tmp_path)
    state["cookie"] = "ecto_1_sess=abc"
    state["conversations"]["c.1"] = {"id": "c.1", "messages": []}
    path = sess.save_state(state, tmp_path)
    assert path.exists()
    reloaded = sess.load_state(tmp_path)
    assert reloaded["cookie"] == "ecto_1_sess=abc"
    assert "c.1" in reloaded["conversations"]
    assert oct(os.stat(path).st_mode)[-3:] == "600"


def test_record_exchange_appends_turns():
    state = sess.load_state("/nonexistent-dir-for-unit-test")
    conv = sess.record_exchange(state, "c.xyz", "hello", "hi there", "muse-spark")
    assert conv["title"] == "hello"
    assert [m["role"] for m in conv["messages"]] == ["user", "assistant"]
    sess.record_exchange(state, "c.xyz", "next", "answer", "muse-spark")
    assert len(state["conversations"]["c.xyz"]["messages"]) == 4


# ── media / artifact extraction ──────────────────────────────────────────────


def test_extract_images_videos_and_code_artifacts():
    from metaaichat.core.media import extract_from_sections

    sections = [
        {
            "view_model": {
                "primitive": {
                    "__typename": "GenAIImagePrimitive",
                    "source": {"source_display_name": "gallery/a.webp"},
                    "full_image": {"url": "https://cdn.example/a.webp", "width": 10, "height": 20},
                }
            }
        },
        {
            "view_model": {
                "primitive": {
                    "__typename": "GenAICodeUXPrimitive",
                    "language": "tsx",
                    "source_code": "export const A = 1;",
                }
            }
        },
        {
            "view_model": {
                "primitive": {
                    "__typename": "GenAIVideoPrimitive",
                    "video": {"url": "https://cdn.example/v.mp4"},
                }
            }
        },
    ]
    media = extract_from_sections(sections)
    assert media["images"][0]["url"] == "https://cdn.example/a.webp"
    assert media["videos"][0]["url"] == "https://cdn.example/v.mp4"
    assert media["artifacts"][0]["language"] == "tsx"
    assert media["artifacts"][0]["extension"] == "tsx"
    assert media["artifacts"][0]["source_code"] == "export const A = 1;"


def test_extract_conversation_dedupes_and_finds_container_links():
    from metaaichat.core.media import extract_from_conversation

    conv = {
        "messages": {
            "edges": [
                {
                    "node": {
                        "content": "[Ball](container:///mnt/data/ball.html)\nhello",
                        "contentRenderer": {
                            "unified_response": {
                                "sections": [
                                    {
                                        "view_model": {
                                            "primitive": {
                                                "__typename": "GenAICodeUXPrimitive",
                                                "language": "css",
                                                "source_code": "body { color: red }",
                                            }
                                        }
                                    },
                                    {
                                        "view_model": {
                                            "primitive": {
                                                "__typename": "GenAICodeUXPrimitive",
                                                "language": "css",
                                                "source_code": "body { color: red }",
                                            }
                                        }
                                    },
                                ]
                            }
                        },
                    }
                }
            ]
        }
    }
    media = extract_from_conversation(conv)
    assert len(media["artifacts"]) == 1
    assert media["files"][0]["name"] == "Ball"
    assert media["files"][0]["container_path"] == "/mnt/data/ball.html"


def test_build_prompt_frame_includes_attachment():
    from metaaichat.transport.frames import build_attachment

    cid = conv.generate_conversation_id()
    blob = build_attachment("1783245286099358", "text/plain", "note.txt")
    frame = frames.build_prompt_frame(
        "read this", cid, META_WS_HOME_TEMPLATE_B64, attachments=[blob], request_id="r1"
    )
    envelope = json.loads(frame[8:].decode())
    inner = base64.b64decode(envelope["payload"])
    top = frames.parse_proto_fields(inner)
    prompt = next(f for f in top if f["number"] == 2)["value"]
    nested = frames.parse_proto_fields(prompt)
    attachments = [f for f in nested if f["number"] == 3]
    assert len(attachments) == 1
    fields = {f["number"]: f["value"] for f in frames.parse_proto_fields(attachments[0]["value"])}
    assert fields[6] == b"text/plain"
    assert fields[7] == b"note.txt"
    ident = frames.parse_proto_fields(fields[1])
    assert ident[0]["value"] == 1783245286099358


def test_normalize_cookie_json_and_netscape():
    from metaaichat.core.store import normalize_cookie

    js = '[{"domain":".meta.ai","name":"ecto_1_sess","value":"abc123"},{"domain":".meta.ai","name":"datr","value":"xyz"}]'
    header = normalize_cookie(js)
    assert "ecto_1_sess=abc123" in header and "datr=xyz" in header

    obj = '{"cookies":[{"domain":".meta.ai","name":"ecto_1_sess","value":"objval"}]}'
    assert normalize_cookie(obj) == "ecto_1_sess=objval"

    netscape = "# Netscape HTTP Cookie File\n#HttpOnly_.meta.ai\tTRUE\t/\tTRUE\t0\tecto_1_sess\tnetscapeval\n.meta.ai\tTRUE\t/\tFALSE\t0\tdatr\td1\n"
    header = normalize_cookie(netscape)
    assert "ecto_1_sess=netscapeval" in header and "datr=d1" in header


# ── speech-to-text (Shortwave) ──────────────────────────────────────────────


def test_decode_pcm16_resamples_to_16k_mono(tmp_path):
    import shutil

    from metaaichat.transport.backend import _decode_pcm16

    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not installed")
    wav = tmp_path / "tone.wav"
    os.system(f"ffmpeg -v error -y -f lavfi -i sine=frequency=440:duration=1 -ac 2 -ar 44100 {wav}")
    pcm = _decode_pcm16(str(wav))
    assert len(pcm) == 16000 * 2  # 1 s of 16 kHz 16-bit mono
    assert any(pcm)  # not silence


def test_decode_pcm16_missing_input_raises(tmp_path):
    from metaaichat.transport.backend import TransportError, _decode_pcm16

    with pytest.raises(TransportError):
        _decode_pcm16(str(tmp_path / "nope.wav"))


def test_fetch_asr_token_uses_session_and_errors_on_401(monkeypatch):
    from metaaichat.transport import backend as be

    client = be.MetaAiClient("ecto_1_sess=abc", timeout=5)

    class Resp:
        def __init__(self, status, payload):
            self.status_code = status
            self._payload = payload

        def json(self):
            return self._payload

    seen = {}

    def fake_get(url, **kwargs):
        seen["url"] = url
        return Resp(200, {"accessToken": "ecto1:tok"})

    monkeypatch.setattr(client.http, "get", fake_get)
    assert client.fetch_asr_token() == "ecto1:tok"
    assert seen["url"].endswith("/api/asr-token")

    monkeypatch.setattr(client.http, "get", lambda url, **kw: Resp(401, {}))
    with pytest.raises(be.AuthError):
        client.fetch_asr_token()

    monkeypatch.setattr(client.http, "get", lambda url, **kw: Resp(200, {}))
    with pytest.raises(be.AuthError):
        client.fetch_asr_token()


def test_transcribe_aggregates_partials_and_final(monkeypatch):
    from metaaichat.transport import backend as be

    client = be.MetaAiClient("ecto_1_sess=abc", timeout=5)
    monkeypatch.setattr(be, "_decode_pcm16", lambda path: b"\x00\x00" * 16000)
    monkeypatch.setattr(client, "fetch_asr_token", lambda: "ecto1:tok")

    async def fake_stream(token, pcm, *, chunk_ms, pace):
        yield ("preamble", {"shortwaveId": "sw-1"})
        yield ("partial", {"transcription": "hello"})
        yield ("partial", {"transcription": "hello world"})
        yield ("final", {"transcription": "Hello, world."})

    monkeypatch.setattr(client, "_ws_transcribe", fake_stream)
    result = client.transcribe("x.wav")
    assert result["text"] == "Hello, world."
    assert result["partials"] == ["hello", "hello world"]
    assert result["shortwave_id"] == "sw-1"
    assert result["duration_ms"] == 1000
