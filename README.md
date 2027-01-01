<p align="center">
  <img src="assets/banner.png" alt="MetaAIChat banner" width="100%">
</p>

<p align="center">
  <a href="https://github.com/mwmQi/metaai-agent-companion/actions"><img alt="tests" src="https://img.shields.io/badge/tests-28%20passing-2ea043?style=for-the-badge&labelColor=0d1117"></a>
  <img alt="python" src="https://img.shields.io/badge/python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white&labelColor=0d1117">
  <img alt="cli" src="https://img.shields.io/badge/interface-CLI%20%C2%B7%20JSON-22d3ee?style=for-the-badge&labelColor=0d1117">
  <img alt="license" src="https://img.shields.io/badge/license-Apache--2.0-8b5cf6?style=for-the-badge&labelColor=0d1117">
</p>

<p align="center">
  <strong>Connect your Meta AI account to your AI agent.</strong><br>
  <code>metaaichat</code> links your Meta AI account to any agent as a CLI: chat, research, uploads, generated media and code artifacts — with JSON output agents can drive.
</p>

<p align="center">
  <img src="assets/demo.png" alt="CLI demo" width="100%">
</p>

---

## Why

Meta AI (meta.ai, "Ecto" / Muse Spark) has no public API. `metaaichat` speaks
the same private GraphQL + Data-Gateway WebSocket protocol the web app uses and
wraps it in one agent-friendly CLI:

- **One command per turn** — `metaaichat --json chat send "..."`, stable JSON
- **Does everything the chat can** — uploads, research, 16 parallel subagents,
  image/video generation, artifacts, file reading
- **Brings results back** — downloads images/videos and extracts code artifacts
- **Never loses context** — `--conversation <id>` continues a thread; account
  history is readable with `conversations --remote`

## Install

```bash
git clone https://github.com/mwmQi/metaai-agent-companion.git
cd metaaichat
pip install -e .
# PEP 668 systems: pip install --break-system-packages -e .
```

Requires Python ≥ 3.10, `click`, `requests`, `websockets`.

## Authenticate (2 minutes)

```bash
metaaichat auth login       # prints a guide, then asks you to paste the cookie
metaaichat doctor           # validates cookie, page access and access token
```

The guide:

1. Sign in at <https://www.meta.ai/>.
2. Press **F12** → **Application** → **Cookies** → `https://www.meta.ai`.
3. Click `ecto_1_sess` and copy its **Value** (or copy the whole Cookie header).
4. Paste it when prompted.

**Easier:** use a cookie-grabber extension (Cookie-Editor, EditThisCookie,
Cookie Master, etc.), open meta.ai, and copy the `ecto_1_sess` value or export
cookies to a file.

Or pass it directly:

```bash
metaaichat auth login --cookie "ecto_1_sess=..."
metaaichat auth login --cookie-file cookie.txt
```

Accepted `--cookie` / `--cookie-file` formats:

- bare `ecto_1_sess` value
- full `Cookie: ...` header or `curl` copy
- JSON export — Cookie-Editor / Cookie Master (`[{"name":...}]` or `{"cookies":[...]}`)
- Netscape `cookies.txt`

State lives in `~/.config/metaaichat/session.json` (0600).

## Agent usage

Every command supports `--json`. Exit codes: `0` ok · `1` backend · `2` usage · `3` auth/region.

```bash
# chat
metaaichat --json chat send "Research the top 5 competitors with sources"
metaaichat --json chat send "now compare pricing" --conversation c.XXXX

# upload photos, videos, PDFs, docs or code
metaaichat --json chat send "Summarize this PDF" --file report.pdf
metaaichat --json chat send "Describe this photo" --file photo.jpg
metaaichat --json chat send "What does this clip show?" --file clip.mp4

# generate + save
metaaichat --json chat send "Generate an image of a red panda astronaut" --save-media out/
metaaichat --json chat send "Build a single-file HTML dashboard artifact" --save-media out/

# inspect an existing chat
metaaichat --json conversations list --remote
metaaichat --json conversations show <id> --remote
metaaichat --json media list <id>
metaaichat --json media save <id> --out out/

# speech-to-text (the mic button's engine) — any audio/video ffmpeg decodes
metaaichat --json transcribe voice_note.mp3
metaaichat --json transcribe meeting.mp4 --partials

# what Meta AI can do
metaaichat capabilities
```

Response shape:

```json
{
  "ok": true,
  "conversation_id": "c....",
  "content": "...",
  "media": {"images": [], "videos": [], "artifacts": []},
  "attachments": [],
  "elapsed_ms": 8000
}
```

Images save as `image_N.webp`, videos as `video_N.mp4`, code artifacts as
`artifact_N.<ext>`.

## Features

| | |
|---|---|
| 💬 **Chat** | one-shot or multi-turn (`--conversation`), 3 models |
| 📎 **Uploads** | images, video, PDF, Office docs, text/code (`--file`, repeatable) |
| 🖼 **Media out** | generated images/videos downloaded automatically or via `media save` |
| 🎙 **Transcribe** | speech-to-text for any audio/video file via Meta's mic-button engine (`transcribe`) |
| 🧩 **Artifacts** | embedded code sources extracted to real files |
| 🔎 **Research** | prompts trigger live web search, page reading, citations |
| 🤖 **Subagents** | up to 16 parallel subagents inside Meta AI chat |
| 🕘 **History** | local transcripts + full meta.ai account history |
| 🧪 **Agent-safe** | `--json`, deterministic exit codes, no interactive prompts |

## What Meta AI can do

- Python sandbox (no shell/internet/installs inside), workspace files persisted across turns
- Live web research with citations
- Up to 16 parallel subagents
- Image generation/editing and ~10s video with audio
- Previewable HTML artifacts (apps, dashboards, visualizations)
- Reads PDFs, docs, spreadsheets, code, and images

See [`docs/CAPABILITIES.md`](docs/CAPABILITIES.md). Trigger with normal prompts;
use `--file` and `--save-media` to move data in and out.

## Models

| Model | Mode | Best for |
|---|---|---|
| `muse-spark` | Instant (`think_fast`) | fast answers, chat |
| `muse-spark-thinking` | Thinking (`think_hard`) | reasoning, planning |
| `muse-spark-contemplating` | Thinking (`think_hard`) | deep analysis |

```bash
metaaichat chat send "prove it" --model muse-spark-thinking
metaaichat models list
```

## Interactive REPL

```bash
metaaichat
```

`/new` · `/use <id>` · `/history` · `/model <name>` · `/help` · `/quit`

## Other commands

| Command | Purpose |
|---|---|
| `auth login\|status\|logout` | cookie management |
| `conversations list\|show\|delete [--remote]` | local or Meta AI account history |
| `media list\|save <id>` | download images/videos, extract code artifacts |
| `transcribe <audio>` | speech-to-text for audio/video files (mic-button engine; needs ffmpeg) |
| `capabilities` | what Meta AI can do in chat |
| `doctor` | check cookie, page access, access token |

## Tests

```bash
python3 -m pytest metaaichat/tests/ -v
META_AI_LIVE=1 META_AI_COOKIE='ecto_1_sess=...' \
  python3 -m pytest metaaichat/tests/test_full_e2e.py -k live -s
```

## Notes

- Meta AI refuses some hosting/VPN regions; upstream errors are reported verbatim.
- Cookies and access tokens are credentials — never commit `session.json`.
- Text, uploads, generated media and artifacts are supported; the built
  `container://` file itself is referenced by link, while embedded code sources
  are extracted locally.
- Protocol details: [`docs/PROTOCOL.md`](docs/PROTOCOL.md).

## License

Apache-2.0
