"""HTTP + WebSocket transport for Meta AI's Ecto web backend.

The site is a private GraphQL API plus a binary Data-Gateway WebSocket.  This
module speaks both protocols; all higher layers go through ``MetaAiClient``.
"""

from __future__ import annotations

import asyncio
import json
import mimetypes
import re
import time
import urllib.parse
import uuid
from dataclasses import dataclass, field
from typing import Any

import requests
import websockets

from .frames import (
    build_attachment,
    build_intro_frame,
    build_prompt_frame,
    collect_answer,
    collect_sections,
)
from ..core.media import extract_from_sections
from .templates import META_WS_CHAT_TEMPLATE_B64, META_WS_HOME_TEMPLATE_B64

META_HOST = "https://www.meta.ai"
GRAPHQL_URL = f"{META_HOST}/api/graphql"
ASR_TOKEN_URL = f"{META_HOST}/api/asr-token"
SHORTWAVE_URL = "wss://shortwave.meta.ai/v2/transcription"

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/149.0.0.0 Safari/537.36"
)
ORIGIN = "https://meta.ai"

# Persisted-query ids resolved from the live web bundle (2026-12).
DOC_WARMUP = "e7f802582dbfed8e181b012e010993eb"
DOC_MODE_SWITCH = "c32bbe999c48e64e855dc63177d5153f"
DOC_HEISENBERG = "954e9b193487fa4af750af87906e4313"
DOC_CONVERSATION_LIST = "54be821cb879d03c3bbd2e3c8bdb56d5"
DOC_MESSAGE_LIST = "e1fc297dae86b8ec6dcf9dfb3c071e45"

WS_APP_ID = "1522763855472543"
WS_APP_VERSION = "1.0.0"
WS_AUTH_TYPE = "15:0"
WS_DGW_VERSION = "5"
WS_DGW_UUID = "0"
WS_TIER = "prod"

TOKEN_RE = re.compile(r'accessToken[^:]{0,10}:\s*\\*"?(ecto1:[A-Za-z0-9_\-]+)')
CHALLENGE_RE = re.compile(r"(/__rd_verify_[A-Za-z0-9_?=&%\-]+)")


class MetaAiError(RuntimeError):
    """Base error for every backend failure."""


class AuthError(MetaAiError):
    """Cookie is missing, invalid or expired."""


class RegionError(MetaAiError):
    """Meta AI refuses requests from this network region."""


class TransportError(MetaAiError):
    """Network/WebSocket failure."""


@dataclass
class ChatResult:
    content: str
    deltas: list[str]
    conversation_id: str
    request_id: str
    branch_path: str
    elapsed_ms: int
    media: dict = field(default_factory=dict)


class MetaAiClient:
    def __init__(self, cookie: str, *, timeout: int = 60, ws_timeout: int = 180):
        self.cookie = cookie
        self.timeout = timeout
        self.ws_timeout = ws_timeout
        self.http = requests.Session()
        self.http.headers.update(
            {
                "User-Agent": USER_AGENT,
                "Cookie": cookie,
                "Origin": ORIGIN,
                "Referer": f"{META_HOST}/",
            }
        )

    # ── HTTP / GraphQL ──────────────────────────────────────────────────────

    def fetch_access_token(self) -> str:
        """Load the page (solving the tiny rd challenge) and read accessToken."""

        try:
            response = self.http.get(f"{META_HOST}/", timeout=self.timeout)
        except requests.RequestException as exc:
            raise TransportError(f"Could not reach meta.ai: {exc}") from exc

        challenge = CHALLENGE_RE.search(response.text or "")
        if challenge and response.status_code in (403, 429):
            try:
                self.http.post(f"{META_HOST}{challenge.group(1)}", timeout=self.timeout)
                response = self.http.get(f"{META_HOST}/", timeout=self.timeout)
            except requests.RequestException as exc:
                raise TransportError(f"meta.ai challenge failed: {exc}") from exc

        page = response.text or ""
        if "isn't available yet in your country" in page:
            raise RegionError(
                "Meta AI says it isn't available in this country for this network."
            )
        if "accessToken" not in page and "Meta AI" not in page:
            raise TransportError(f"meta.ai returned HTTP {response.status_code} without a usable page")

        match = TOKEN_RE.search(page)
        if not match:
            raise AuthError(
                "No accessToken in the meta.ai page. The ecto_1_sess cookie is likely "
                "missing or expired; paste a fresh cookie from a signed-in session."
            )
        return match.group(1)

    def graphql(self, doc_id: str, variables: dict[str, Any], label: str) -> dict[str, Any]:
        try:
            response = self.http.post(
                GRAPHQL_URL,
                json={"doc_id": doc_id, "variables": variables},
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise TransportError(f"{label} request failed: {exc}") from exc

        if response.status_code == 401:
            raise AuthError(f"{label}: HTTP 401 — ecto_1_sess cookie is expired.")
        if response.status_code == 403:
            raise RegionError(f"{label}: HTTP 403 — Meta AI refused this network/region.")
        if response.status_code >= 400:
            raise TransportError(f"{label}: HTTP {response.status_code}")

        try:
            payload = response.json()
        except ValueError:
            raise TransportError(f"{label}: non-JSON response from GraphQL")

        errors = payload.get("errors") if isinstance(payload, dict) else None
        if errors:
            message = errors[0].get("message", "unknown GraphQL error")
            if "not available in your region" in message.lower():
                raise RegionError(f"{label}: {message}")
            raise TransportError(f"{label}: {message}")

        error = (payload.get("data") or {}).get("error") if isinstance(payload, dict) else None
        if isinstance(error, dict) and "not available in your region" in str(error).lower():
            raise RegionError(f"{label}: {error}")
        return payload

    def warmup(self, conversation_id: str) -> None:
        self.graphql(DOC_WARMUP, {"conversationId": conversation_id}, "Warmup")

    def set_mode(self, conversation_id: str, mode: str) -> None:
        self.graphql(
            DOC_MODE_SWITCH,
            {"input": {"conversationId": conversation_id, "mode": mode}},
            "Mode switch",
        )


    # ── account history ────────────────────────────────────────────────────

    def list_conversations(self, limit: int = 50) -> list[dict[str, Any]]:
        payload = self.graphql(DOC_CONVERSATION_LIST, {}, "Conversation list")
        data = payload.get("data") or {}
        seen: set[str] = set()
        items: list[dict[str, Any]] = []
        for key in ("pinnedConversations", "unpinnedConversations"):
            for edge in (data.get(key) or {}).get("edges") or []:
                node = edge.get("node") or {}
                cid = node.get("conversationId") or node.get("id")
                if not cid or cid in seen:
                    continue
                seen.add(cid)
                items.append(
                    {
                        "conversation_id": cid,
                        "title": node.get("displayTitle") or node.get("title") or "",
                        "updated_at": node.get("updatedAt"),
                        "pinned": bool(node.get("pinned")),
                        "unread": bool(node.get("isUnread")),
                    }
                )
        return items[:limit]

    def conversation_messages(self, conversation_id: str) -> list[dict[str, Any]]:
        payload = self.graphql(
            DOC_MESSAGE_LIST, {"conversationId": conversation_id}, "Messages"
        )
        conv = (payload.get("data") or {}).get("conversation")
        if not conv:
            raise TransportError(
                "Meta AI returned no conversation — check the id and that the cookie owns it."
            )
        messages: list[dict[str, Any]] = []
        for edge in (conv.get("messages") or {}).get("edges") or []:
            node = edge.get("node") or {}
            role = "user" if node.get("__typename") == "UserMessage" else "assistant"
            content = node.get("content")
            if not isinstance(content, str):
                content = "" if content is None else str(content)
            messages.append(
                {
                    "role": role,
                    "content": content,
                    "id": node.get("id"),
                    "created_at": node.get("createdAt")
                    or node.get("userCreatedAt")
                    or node.get("assistantCreatedAt"),
                }
            )
        return messages

    def raw_conversation(self, conversation_id: str) -> dict[str, Any]:
        payload = self.graphql(
            DOC_MESSAGE_LIST, {"conversationId": conversation_id}, "Messages"
        )
        conv = (payload.get("data") or {}).get("conversation")
        if not conv:
            raise TransportError(
                "Meta AI returned no conversation — check the id and that the cookie owns it."
            )
        return conv

    def conversation_media(self, conversation_id: str) -> dict[str, Any]:
        from ..core.media import extract_from_conversation

        return extract_from_conversation(self.raw_conversation(conversation_id))

    def upload_file(self, path: str) -> dict[str, Any]:
        """Upload a local file to Meta's upload service and return its media id."""

        import os
        import uuid
        from urllib.parse import quote

        filename = os.path.basename(path)
        mime_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        with open(path, "rb") as handle:
            data = handle.read()
        token = self.fetch_access_token()
        url = f"https://rupload.meta.ai/gen_ai_document_gen_ai_tenant/{uuid.uuid4()}"
        headers = {
            "Content-Length": str(len(data)),
            "x-entity-length": str(len(data)),
            "x-entity-name": quote(filename),
            "x-entity-type": mime_type,
            "Offset": "0",
            "Authorization": f"OAuth {token}",
            "desired_upload_handler": "genai_document",
            "is_abra_user": "true",
            "ecto_auth_token": "true",
            "User-Agent": USER_AGENT,
        }
        response = requests.post(url, headers=headers, data=data, timeout=self.timeout)
        if response.status_code >= 400:
            raise TransportError(
                f"Upload failed for {filename}: HTTP {response.status_code} {response.text[:200]}"
            )
        try:
            payload = response.json()
        except ValueError:
            raise TransportError(f"Upload failed for {filename}: non-JSON response")
        media_id = (
            payload.get("media_id")
            or payload.get("h")
            or payload.get("file_id")
            or payload.get("fileId")
            or payload.get("id")
        )
        if not media_id:
            raise TransportError(f"Upload response had no media id: {str(payload)[:200]}")
        return {
            "media_id": str(media_id),
            "mime_type": mime_type,
            "filename": filename,
            "size": len(data),
        }

    def download(self, url: str, dest: str) -> int:
        response = self.http.get(url, timeout=self.timeout, stream=True)
        response.raise_for_status()
        size = 0
        with open(dest, "wb") as handle:
            for chunk in response.iter_content(65536):
                if chunk:
                    handle.write(chunk)
                    size += len(chunk)
        return size

    # ── WebSocket ───────────────────────────────────────────────────────────

    def _ws_url(self, access_token: str, request_id: str) -> str:
        params = {
            "x-dgw-appid": WS_APP_ID,
            "x-dgw-appversion": WS_APP_VERSION,
            "x-dgw-authtype": WS_AUTH_TYPE,
            "x-dgw-version": WS_DGW_VERSION,
            "x-dgw-uuid": WS_DGW_UUID,
            "x-dgw-tier": WS_TIER,
            "Authorization": access_token,
            "x-dgw-app-origin": "meta.ai",
            "x-dgw-app-clippy-request-id": request_id,
            "x-dgw-app-clippy-async": "true",
        }
        return "wss://gateway.meta.ai/ws/clippy?" + urllib.parse.urlencode(params)

    async def _ws_chat(
        self,
        prompt: str,
        conversation_id: str,
        access_token: str,
        template_b64: str,
        attachments: list[bytes] | None = None,
    ) -> tuple[str, list[str], str, dict[str, Any]]:
        request_id = str(uuid.uuid4())
        url = self._ws_url(access_token, request_id)
        headers = {
            "Cookie": self.cookie,
            "User-Agent": USER_AGENT,
            "Origin": ORIGIN,
        }
        try:
            async with websockets.connect(
                url,
                additional_headers=headers,
                open_timeout=20,
                max_size=None,
            ) as ws:
                await ws.send(build_intro_frame(conversation_id))
                await ws.send(
                    build_prompt_frame(
                        prompt,
                        conversation_id,
                        template_b64,
                        request_id=request_id,
                        attachments=attachments,
                    )
                )

                events: list[str] = []
                content = ""
                deltas: list[str] = []
                final_seen = False
                deadline = time.monotonic() + self.ws_timeout
                idle = 30.0
                close_code = None
                close_reason = ""

                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        if content:
                            break
                        raise TransportError("Meta AI WebSocket timed out")
                    wait = min(idle, remaining)
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=wait)
                    except asyncio.TimeoutError:
                        if final_seen and content:
                            break
                        if time.monotonic() >= deadline:
                            if content:
                                break
                            raise TransportError("Meta AI WebSocket timed out")
                        continue
                    except websockets.ConnectionClosed as exc:
                        close_code, close_reason = exc.code, exc.reason or ""
                        break

                    if isinstance(raw, bytes):
                        raw = raw.decode("utf-8", "replace")

                    # 0x0e frames are gateway rejections (stale token / bad frame).
                    if raw.startswith("\x0e"):
                        raise AuthError(
                            "Meta AI WebSocket rejected the session (0x0e). "
                            "Refresh the ecto_1_sess cookie or access token."
                        )

                    events.append(raw)
                    content, deltas = collect_answer({}, events)

                    for obj in _iter_objects(raw):
                        # The web client's final snapshot is untyped; typed
                        # "full"/"patch" events can still be followed by more
                        # answer text, so only an untyped snapshot ends the turn.
                        if (
                            obj.get("sections") or (obj.get("response") or {}).get("sections")
                        ) and obj.get("type") not in ("full", "patch"):
                            final_seen = True
                    if final_seen:
                        idle = 2.0

                if not content and close_code in (4001, 4003, 1008):
                    raise AuthError(
                        f"Meta AI gateway rejected the access token "
                        f"(close {close_code} {close_reason}). Refresh the ecto_1_sess cookie."
                    )
                return content, deltas, request_id, extract_from_sections(collect_sections(events))
        except websockets.InvalidStatus as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status in (401, 403):
                raise AuthError(
                    f"Meta AI WebSocket handshake rejected (HTTP {status})."
                ) from exc
            raise TransportError(f"Meta AI WebSocket handshake failed: {exc}") from exc
        except websockets.ConnectionClosed as exc:
            if exc.code in (4001, 4003, 1008):
                raise AuthError(
                    f"Meta AI gateway rejected the access token "
                    f"(close {exc.code} {exc.reason or ''}). Refresh the ecto_1_sess cookie."
                ) from exc
            raise TransportError(f"Meta AI WebSocket closed: {exc}") from exc
        except websockets.WebSocketException as exc:
            raise TransportError(f"Meta AI WebSocket error: {exc}") from exc

    def chat(
        self,
        prompt: str,
        *,
        conversation_id: str,
        is_new_conversation: bool,
        model_mode: str,
        attachments: list[dict[str, Any]] | None = None,
    ) -> ChatResult:
        started = time.time()
        access_token = self.fetch_access_token()
        self.warmup(conversation_id)
        self.set_mode(conversation_id, model_mode)
        template = (
            META_WS_HOME_TEMPLATE_B64 if is_new_conversation else META_WS_CHAT_TEMPLATE_B64
        )
        attachment_blobs = [
            build_attachment(item["media_id"], item["mime_type"], item["filename"])
            for item in (attachments or [])
        ]
        content, deltas, request_id, media = asyncio.run(
            self._ws_chat(
                prompt, conversation_id, access_token, template, attachment_blobs
            )
        )
        if not content and not deltas:
            raise TransportError("Meta AI returned no assistant content")
        if not content:
            content = "".join(deltas)
        return ChatResult(
            content=content,
            deltas=deltas,
            conversation_id=conversation_id,
            request_id=request_id,
            branch_path="0",
            elapsed_ms=int((time.time() - started) * 1000),
            media=media,
        )

    # ── Speech-to-text (dictation / "Shortwave") ───────────────────────────

    def fetch_asr_token(self) -> str:
        """Mint the short-lived ASR token the web app's mic button uses.

        Same signed-in session as the chat token, but a separate endpoint and
        not tied to a conversation.  Only this token authenticates the
        transcription socket; the socket itself checks no cookies or Origin.
        """

        try:
            response = self.http.get(
                ASR_TOKEN_URL, headers={"accept": "application/json"}, timeout=self.timeout
            )
        except requests.RequestException as exc:
            raise TransportError(f"Could not reach meta.ai asr-token: {exc}") from exc

        if response.status_code in (401, 403):
            raise AuthError(
                f"asr-token returned HTTP {response.status_code} — ecto_1_sess cookie is "
                "missing, expired or refused for this network."
            )
        if response.status_code >= 400:
            raise TransportError(f"asr-token returned HTTP {response.status_code}")

        try:
            token = response.json().get("accessToken")
        except (ValueError, AttributeError):
            token = None
        if not token:
            raise AuthError("asr-token response had no accessToken; paste a fresh cookie.")
        return token

    async def _ws_transcribe(self, token: str, pcm: bytes, *, chunk_ms: int, pace: bool):
        """Stream raw PCM to Shortwave and yield partial transcripts.

        Sends the same config dict the web app sends from its mic button, then
        16 kHz mono audio as fixed-size frames, then the literal end marker.
        ``pace`` sleeps between frames so the server sees real-time audio, which
        is how the web app behaves; with ``pace=False`` frames are pushed as
        fast as the socket accepts them.
        """

        frame = max(1, chunk_ms) * 32  # 16 kHz * 2 bytes / 1000 ms
        config = {
            "accessToken": token,
            "graphDomain": "abra",
            "audioEncoding": "audio/raw",
            "domain": "avocado_c50_dictation_fp4",
            "enableMultiphrase": True,
            "uttType": "DICTATION",
            "puncMode": "EXPLICIT",
            "enableITN": True,
            "endpoint": False,
            "singleSegment": False,
            "saveAudio": False,
            "detailed": False,
        }

        async with websockets.connect(SHORTWAVE_URL, max_size=None) as ws:
            await ws.send(json.dumps(config))

            events: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()

            async def reader() -> None:
                try:
                    async for raw in ws:
                        if not isinstance(raw, str):
                            continue
                        try:
                            event = json.loads(raw)
                        except ValueError:
                            continue
                        kind = event.get("type")
                        if kind == "preamble":
                            await events.put(("preamble", event))
                        elif kind in ("intermediateTranscription", "finalTranscription"):
                            yield_kind = (
                                "partial" if kind == "intermediateTranscription" else "final"
                            )
                            await events.put((yield_kind, event))
                except websockets.exceptions.ConnectionClosed:
                    pass
                finally:
                    await events.put(None)

            pump = asyncio.create_task(reader())
            try:
                for offset in range(0, len(pcm), frame):
                    await ws.send(pcm[offset : offset + frame])
                    if pace:
                        await asyncio.sleep(chunk_ms / 1000)
                try:
                    await ws.send("End of audio")
                except websockets.exceptions.ConnectionClosed:
                    pass
                # Emit whatever already arrived while we were sending, then wait
                # for the final transcript (server closes the socket afterwards).
                while True:
                    try:
                        item = await asyncio.wait_for(events.get(), timeout=15)
                    except asyncio.TimeoutError:
                        break
                    if item is None:
                        break
                    yield item
                    if item[0] == "final":
                        break
            finally:
                pump.cancel()

    def transcribe(
        self,
        audio_path: str,
        *,
        chunk_ms: int = 100,
        pace: bool = False,
        language: str | None = None,
    ) -> dict[str, Any]:
        """Transcribe an audio file with Meta's Shortwave ASR.

        Any input ``ffmpeg`` can decode is accepted (mp3, wav, m4a, ogg, mp4,
        webm, ...).  Returns ``{"text", "partials", "language", "duration_ms",
        "elapsed_ms"}``.  ``pace=True`` streams in real time like the mic
        button; the default pushes frames without sleeping, which is faster and
        what an agent wants for files.
        """

        pcm = _decode_pcm16(audio_path)
        started = time.time()
        token = self.fetch_asr_token()
        partials: list[str] = []
        finals: list[str] = []
        shortwave_id: str | None = None

        async def collect() -> None:
            nonlocal shortwave_id
            async for kind, event in self._ws_transcribe(token, pcm, chunk_ms=chunk_ms, pace=pace):
                if kind == "preamble":
                    shortwave_id = event.get("shortwaveId")
                elif kind == "partial":
                    partials.append(event.get("transcription", ""))
                elif kind == "final":
                    finals.append(event.get("transcription", ""))

        asyncio.run(collect())
        final_text = finals[-1] if finals else (partials[-1] if partials else "")
        return {
            "text": final_text,
            "partials": partials,
            "shortwave_id": shortwave_id,
            "language": language,
            "duration_ms": (len(pcm) // 2) // 16,  # 16 kHz mono, 2 bytes/sample
            "elapsed_ms": int((time.time() - started) * 1000),
        }


def _decode_pcm16(audio_path: str) -> bytes:
    """Decode any audio/video file to raw 16 kHz mono 16-bit PCM via ffmpeg."""

    import shutil
    import subprocess

    if not shutil.which("ffmpeg"):
        raise TransportError(
            "ffmpeg is required to decode audio for transcription; install it first."
        )
    try:
        result = subprocess.run(
            [
                "ffmpeg", "-v", "error", "-i", audio_path,
                "-ac", "1", "-ar", "16000", "-f", "s16le", "-",
            ],
            capture_output=True,
            check=False,
        )
    except OSError as exc:
        raise TransportError(f"could not run ffmpeg: {exc}") from exc
    if result.returncode != 0 or not result.stdout:
        detail = result.stderr.decode("utf-8", "replace").strip().splitlines()
        raise TransportError(
            "ffmpeg could not decode the audio" + (f": {detail[-1]}" if detail else "")
        )
    return result.stdout


def _iter_objects(payload: str):
    from .frames import parse_json_events

    yield from parse_json_events(payload)
