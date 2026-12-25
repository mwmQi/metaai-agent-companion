# MetaChat

Meta AI web chat from the terminal and from AI agents.

Two surfaces over the same meta.ai backend:

- **`metachat`** — CLI + REPL (chat, history, cookie auth)
- **`metachat-router`** — OpenAI-compatible API (`/v1/models`,
  `/v1/chat/completions`, streaming, emulated tool calling) so coding agents
  such as pi can use a Meta AI account as their model provider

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
metachat auth login --cookie "ecto_1_sess=..."
metachat doctor
```

State lives in `~/.config/metachat/session.json` (0600).

## CLI

```bash
metachat chat send "Explain the Ecto gateway in two lines"
metachat --json chat send "hello"
metachat chat send "prove it" --model muse-spark-thinking
metachat chat send "and step two?" --conversation c.XXXXXXXXXXXXXXX
metachat                                  # REPL
metachat models list
metachat conversations list               # local
metachat conversations list --remote      # meta.ai account history
metachat conversations show <id> --remote # fetch transcript from meta.ai
metachat auth status | logout
metachat doctor
```

Global flags: `--json`, `--state-dir`.
Exit codes: `0` ok · `1` backend error · `2` usage · `3` auth/region.

Models: `muse-spark` (Instant), `muse-spark-thinking` (Thinking),
`muse-spark-contemplating` (Thinking).

## Router (for agents)

```bash
metachat-router --port 8790 --api-key sk-metachat-local
```

- `GET /v1/models`
- `POST /v1/chat/completions` — `stream: true|false`, `tools` supported
- Tool calling is emulated: tool schemas are injected into the prompt, the
  model is instructed to answer with a JSON `tool_calls` object, and the
  router converts that into standard OpenAI `tool_calls`.

Conversation continuity: the router caches conversation ids by a hash of the
chat history (persisted in `~/.config/metachat/router_cache.json`), so every
tool step and follow-up turn in one agent session stays in a single meta.ai
conversation. The full folded transcript is still sent each turn because
meta.ai's continuation path does not reliably reload earlier messages.

The router is stateless apart from that cache: no chat history is stored in
memory between restarts beyond the id map.

## Pair with pi

`~/.pi/agent/models.json`:

```json
{
  "providers": {
    "metachat": {
      "baseUrl": "http://127.0.0.1:8790/v1",
      "api": "openai-completions",
      "apiKey": "sk-metachat-local",
      "compat": { "supportsDeveloperRole": false, "supportsReasoningEffort": false },
      "models": [
        { "id": "muse-spark", "name": "Muse Spark (Instant)", "input": ["text"], "contextWindow": 262144, "maxTokens": 8192 },
        { "id": "muse-spark-thinking", "name": "Muse Spark (Thinking)", "input": ["text"], "reasoning": true, "contextWindow": 262144, "maxTokens": 16384 }
      ]
    }
  }
}
```

`~/.pi/agent/settings.json`:

```json
{ "defaultProvider": "metachat", "defaultModel": "muse-spark" }
```

Then `pi` or `pi -p "task"` uses Meta AI with pi's read/bash/edit/write tools.

## Tests

```bash
python3 -m pytest metachat/tests/ -v
META_AI_LIVE=1 META_AI_COOKIE='ecto_1_sess=...' \
  python3 -m pytest metachat/tests/test_full_e2e.py -k live -s
```

## Notes

- Meta AI refuses some hosting/VPN regions; errors are reported verbatim.
- Cookies and access tokens are credentials — never commit `session.json`.
- Text chat only: image/video generation and Meta AI app tools are not exposed.
- `docs/PROTOCOL.md` documents the meta.ai GraphQL + WebSocket protocol.
