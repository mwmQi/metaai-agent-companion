# Meta AI web protocol (Dec 2026)

Meta AI web ("Ecto", Muse Spark) has no public API. MetaAIChat wraps the same
private endpoints the web app uses.

## Endpoints

| Layer | Endpoint | Purpose |
|---|---|---|
| Page / token | `GET https://www.meta.ai/` | Renders the app and embeds a short-lived `accessToken` (`ecto1:…`) |
| GraphQL | `POST https://www.meta.ai/api/graphql` | Persisted queries: warm-up, mode switch, cookie refresh, history |
| Data Gateway | `wss://gateway.meta.ai/ws/clippy` | Proto-framed prompt submission + streamed answers |
| ASR token | `GET https://www.meta.ai/api/asr-token` | Short-lived token for the dictation socket (same session) |
| Shortwave | `wss://shortwave.meta.ai/v2/transcription` | Streaming speech-to-text used by the mic button |

## Authentication

- Cookie `ecto_1_sess` (formerly `abra_sess`).
- The page embeds an `ecto1:` access token valid for ~5 minutes. MetaAIChat
  loads the page (solving the small `/__rd_verify_*` challenge when present)
  and reads the token before each send.
- Persisted query ids (resolved from the live JS bundle):
  - warm-up `e7f802582dbfed8e181b012e010993eb`
  - mode switch `c32bbe999c48e64e855dc63177d5153f`
  - cookie refresh `954e9b193487fa4af750af87906e4313`
  - conversation list `54be821cb879d03c3bbd2e3c8bdb56d5`
  - message list `e1fc297dae86b8ec6dcf9dfb3c071e45`

## Send flow

1. Generate `c.<19 base62>` conversation id and a numeric message id.
2. GraphQL warm-up (`{conversationId}`), then mode switch
   (`{input:{conversationId, mode}}`).
3. Open the gateway WebSocket with `x-dgw-*` params and `Authorization`.
4. Send an intro frame (0x0f) and a prompt frame (0x0d) built from a captured
   protobuf template; patch prompt, ids and timestamps at field paths.
5. Fold gateway text frames: typed `full` snapshots and `patch` deltas update
   the answer; the final untyped snapshot marks the turn complete.

## History

- `EctoConversationListWithPaginationRouterQuery` returns pinned/unpinned
  conversation edges (`conversationId`, `title`, `updatedAt`).
- `EctoMergedMessageListPreloadQuery` with `{conversationId}` returns messages;
  assistant messages carry `content` plus
  `contentRenderer.unified_response.sections`.

## Speech-to-text (dictation)

The web app's mic button does not go through the chat gateway. It uses a
separate streaming ASR service ("Shortwave"):

1. `GET /api/asr-token` → `{"accessToken": "ecto1:…"}`. Authenticated by the
   same `ecto_1_sess` session; not tied to a conversation.
2. Open `wss://shortwave.meta.ai/v2/transcription`. The socket checks only the
   token — no cookies, no `Origin` (verified: foreign/absent Origin accepted;
   bad or missing token → close `1008 Error 403 Unauthorized`).
3. Send one JSON config, then raw **16 kHz mono PCM** frames (the app sends
   100 ms = 1600 samples), then the literal string `End of audio`.

```json
{"accessToken":"…","graphDomain":"abra","audioEncoding":"audio/raw",
 "domain":"avocado_c50_dictation_fp4","enableMultiphrase":true,
 "uttType":"DICTATION","puncMode":"EXPLICIT","enableITN":true,
 "endpoint":false,"singleSegment":false,"saveAudio":false,"detailed":false}
```

Events (text frames): `preamble` (`shortwaveId`) → `intermediateTranscription`
(`transcription`, `audioDurationMs`) → `finalTranscription`. The transcript
auto-detects language (Hindi/Devanagari and Latin script both observed).

## CLI mapping

| UI action | CLI |
|---|---|
| Cookie login | `auth login` / `status` / `logout` |
| Prompt + send | `chat send "…"` |
| New thread | omit `--conversation` or pass `--new` |
| Continue thread | `chat send --conversation <id>` |
| Mode picker | `--model muse-spark\|muse-spark-thinking` |
| History | `conversations list\|show\|delete [--remote]` |
| Mic button (dictation) | `transcribe <audio>` |
| REPL | `chat repl` (default) |

## Limits

- Text chat only; image/video generation and Meta AI app tools are not exposed.
- `branch_path` is assumed linear (`0`).
- Transcription needs `ffmpeg` locally to decode input; it streams a file, not a
  live microphone.
- Meta AI refuses some network regions; upstream messages are passed through.
