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
```

`metaaichat` itself handles uploads, generated media download, code-artifact
extraction and conversation history.
