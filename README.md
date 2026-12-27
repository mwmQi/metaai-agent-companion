# MetaAIChat

Meta AI web chat for terminals and AI agents.

Meta AI (meta.ai, "Ecto" / Muse Spark) has no public API. `metaaichat` speaks
the same private GraphQL + Data-Gateway WebSocket protocol the browser uses and
gives an agent a simple JSON CLI for chatting, attachments, research, media and
artifacts.

## Install

```bash
pip install -e .
# PEP 668 systems: pip install --break-system-packages -e .
```

Requires Python ≥ 3.10, `click`, `requests`, `websockets`.

## Authenticate

1. Open <https://www.meta.ai/> in a logged-in browser.
2. DevTools → Network → any `meta.ai` request → copy the `Cookie` header (or
   just the `ecto_1_sess` value).
3. Save it:

```bash
metaaichat auth login --cookie "ecto_1_sess=..."
metaaichat doctor
```

State lives in `~/.config/metaaichat/session.json` (0600).

## Agent usage

Every command supports `--json`; exit codes: `0` ok · `1` backend · `2` usage ·
`3` auth/region.

```bash
# one-shot chat
metaaichat --json chat send "Research the top 5 competitors with sources"

# continue the same thread
metaaichat --json chat send "now compare pricing" --conversation c.XXXX

# attach photos, videos or files
metaaichat --json chat send "Summarize this PDF" --file report.pdf
metaaichat --json chat send "Describe this photo" --file photo.jpg
metaaichat --json chat send "What does this clip show?" --file clip.mp4

# save generated images/videos and code artifacts
metaaichat --json chat send "Generate an image of a red panda astronaut" --save-media out/
metaaichat --json chat send "Build a single-file HTML canvas artifact" --save-media out/

# inspect an existing chat
metaaichat --json conversations list --remote
metaaichat --json conversations show <id> --remote
metaaichat --json media list <id>
metaaichat --json media save <id> --out out/

# what Meta AI can do
metaaichat capabilities
```

Typical `chat send --json` result:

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

Images download to `image_N.webp`, videos to `video_N.mp4`, and code artifacts
to `artifact_N.<ext>`.

## What Meta AI can do

- Python sandbox (no shell/internet/installs inside), workspace files persisted
  across turns
- Live web research with citations
- Up to 16 parallel subagents
- Image generation/editing and ~10s video with audio
- Previewable HTML artifacts (apps, dashboards, visualizations)
- Reads PDFs, docs, spreadsheets, code, and images

See [`docs/CAPABILITIES.md`](docs/CAPABILITIES.md). Trigger capabilities with
normal prompts; use `--file` and `--save-media` to move data in and out.

## Models

- `muse-spark` — Instant (`think_fast`)
- `muse-spark-thinking` — Thinking (`think_hard`)
- `muse-spark-contemplating` — Thinking (`think_hard`)

```bash
metaaichat chat send "prove it" --model muse-spark-thinking
metaaichat models list
```

## Interactive REPL

```bash
metaaichat
```

Commands: `/new`, `/use <id>`, `/history`, `/model <name>`, `/help`, `/quit`.

## Other commands

| Command | Purpose |
|---|---|
| `auth login\|status\|logout` | cookie management |
| `conversations list\|show\|delete [--remote]` | local or Meta AI account history |
| `media list\|save <id>` | download images/videos, extract code artifacts |
| `capabilities` | list Meta AI chat capabilities |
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
  `container://` file itself is referenced by link, while the embedded code
  sources are extracted locally.
- Protocol details: [`docs/PROTOCOL.md`](docs/PROTOCOL.md).
