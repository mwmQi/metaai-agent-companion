# Meta AI chat capabilities

Sourced from asking Meta AI itself in a live chat (muse-spark, Dec 2026).

## What the assistant can do in a chat

- **Python sandbox** — run Python for computation, data analysis, plotting,
  image/video processing, and generating PDF, DOCX, PPTX, XLSX and CSV files
  with common data/document/media libraries.
- **Shell and workspace files** — no interactive terminal and no internet or
  package installs inside the sandbox; files can be created, read, edited,
  searched and persisted in the conversation workspace across turns.
- **Web search and research** — search the live web, open and read pages,
  search for real photos, and search public Instagram, Facebook and Threads
  posts, with citations.
- **Subagents and parallelism** — split independent work across up to **16
  parallel subagents** at once (e.g. one per city/product/document/topic), then
  synthesize the results.
- **Image generation and editing** — text-to-image, edit uploaded or generated
  images, reference photos for people/places/products, up to 10 separate images
  in one response.
- **Video generation and editing** — text-to-video and image-to-video with
  motion and audio, video editing, speech/singing/music/SFX, up to about 10
  seconds per clip.
- **Artifacts** — previewable interactive web apps, games, dashboards,
  visualizations and editorial pages, including maps and embedded public social
  reels.
- **File reading and analysis** — PDFs page by page, documents, spreadsheets,
  text/code files, search within uploads, image understanding (describe,
  locate, count objects).

## How to use it from metaaichat

```bash
metaaichat capabilities                  # human summary
metaaichat --json capabilities           # machine-readable

# trigger capabilities with prompts
metaaichat chat send "Run a python notebook analysis of this CSV" --file data.csv
metaaichat chat send "Research the top 5 competitors with sources"
metaaichat chat send "Use 16 parallel subagents to compare one city each"
metaaichat chat send "Generate an image of a red panda astronaut"
metaaichat chat send "Generate a 10s video of ocean waves at sunset"
metaaichat chat send "Build a single-file HTML dashboard artifact"

# collect results
metaaichat --json chat send "..." --save-media out/
metaaichat --json media save <conversation-id> --out out/

# speech-to-text via the mic button's engine (separate from chat; needs ffmpeg)
metaaichat --json transcribe voice_note.mp3
metaaichat --json transcribe meeting.mp4 --partials
```

`metaaichat` itself handles uploads, generated media download, code-artifact
extraction and conversation history.

## Extra and combined capabilities

Meta AI also handles multimodal combinations:

- **Vocal/song → video**: analyze the beat, generate ~10s scenes, cut on the
  chorus, add karaoke captions and assemble one MP4; the original audio is
  muxed in code (generated singing is a new performance, not the exact voice).
- **Reference + generation**: search a real place/product/person, then generate
  a scene from it.
- **Social + artifact**: embed public reels/posts in a travel guide, lookbook or
  trend dashboard.
- **Photo → sprite → game/app**: cut out/generate transparent sprites and build
  a playable HTML game.
- **Parallel production**: split research, scenes, characters or topics across
  up to 16 subagents, then assemble the final output.
- **Document → presentation**: extract PDF/spreadsheet, summarize, generate
  visuals and slides.
- **Audio**: analyze uploaded audio, generate music/songs/speech/singing/SFX.

Limits: generative video clips are ~10 seconds each (long videos are assembled
from multiple clips); exact voice preservation requires editing/muxing the
original audio; the Python sandbox has no shell, internet or package installs.

## Discover more by using it

This list is not exhaustive. Ask about a specific task:

```bash
metaaichat --json chat send "List the capabilities and tools you would use for: turn my song into a lyric video"
metaaichat --json chat send "Here's my song and lyrics. Analyze the beat, make 5 vertical scenes, cut on the chorus, add karaoke captions, and export one MP4 with my original audio."
```

Start with a probe prompt; Meta AI reports which tools it will use before doing
the work, so an agent can plan the pipeline.
