---
name: meta-ai-web-chat
description: Use when an agent needs Meta AI web chat (meta.ai) through the metaaichat CLI — chatting, continuing sessions, uploads, research, media and artifacts.
---

# Meta AI web chat (`metaaichat`)

`metaaichat` connects a Meta AI account to an agent as a CLI. Meta AI has no
public API; this wraps meta.ai's private GraphQL + WebSocket protocol.

## Install & auth

```bash
pip install -e .
metaaichat auth login          # guided: sign in at meta.ai → F12 → Application →
                               # Cookies → https://www.meta.ai → copy ecto_1_sess
metaaichat doctor             # verify cookie + access token
```

Cookie formats accepted by `--cookie` / `--cookie-file`: bare value, Cookie
header, curl copy, JSON export (Cookie-Editor / Cookie Master), Netscape
`cookies.txt`. Users can also grab cookies with a cookie-grabber extension.

## Sessions (important)

- **Default:** every `chat send` starts a **new** Meta AI conversation.
- **Continue an old one:** pass `--conversation <id>`. Ids come from
  `conversations list --remote` (account history) or local `conversations list`.
- **REPL** (`metaaichat` with no args) keeps one current thread until `/new`
  or `/use <id>`.
- Verified: `Remember the codeword BLUEFOX` → then
  `What was the codeword? --conversation <id>` → `BLUEFOX`.

## Commands

```bash
metaaichat --json chat send "prompt" [--model muse-spark|muse-spark-thinking]
metaaichat --json chat send "prompt" --conversation <id>
metaaichat --json chat send "prompt" --file note.txt --file photo.jpg --file clip.mp4
metaaichat --json chat send "prompt" --save-media out/
metaaichat --json conversations list --remote
metaaichat --json conversations show <id> --remote
metaaichat --json media list <id>
metaaichat --json media save <id> --out out/
metaaichat --json transcribe voice_note.mp3 [--partials] [--pace]
metaaichat --json capabilities
metaaichat doctor
```

`--json` returns `{ok, conversation_id, content, media{images,videos,artifacts},
attachments, elapsed_ms}`. Exit codes: 0 ok · 1 backend · 2 usage · 3 auth/region.
`transcribe` returns `{ok, audio, text, partials, shortwave_id, duration_ms, elapsed_ms}`
and needs `ffmpeg` locally (any audio/video it decodes; no conversation involved).

## What Meta AI can do (trigger with prompts)

Python sandbox (no shell/internet inside), workspace files persisted across
turns, live web research with citations, up to **16 parallel subagents**, image
generation (up to 10/response), ~10s video with audio, previewable HTML
artifacts, reading PDFs/docs/sheets/code/images, audio/music/song generation and
understanding, and combined multimodal workflows (vocal/song -> scenes + karaoke
captions + MP4 with original audio, reference search -> generated scene, photo ->
sprites -> HTML game, document -> slides, parallel production across subagents).

This list is not exhaustive: ask Meta AI what it can do for a task with
`metaaichat --json chat send "List the capabilities and tools you would use for: <task>"`.
See `docs/CAPABILITIES.md`.

## Outputs

- Images → `image_N.webp`, videos → `video_N.mp4`, code artifacts →
  `artifact_N.<ext>`.
- Uploads: images, video, PDF, Office docs and text/code; sent via Meta's
  upload service and prompt attachment frames.
- Account history is readable without the CLI's local state.

## Notes

- Meta blocks some hosting/VPN regions with "This service is not available in
  your region"; report it verbatim.
- Never print or commit the stored cookie (`~/.config/metaaichat/session.json`).
