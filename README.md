# segue

Talk to an agent to curate, create and edit playlists. The agent orders tracks
by sound it has measured from the audio itself: key, tempo, loudness,
brightness and an overall sound fingerprint, compared between the end of one
track and the start of the next.

Status: skeleton. See [PLAN.md](PLAN.md) for what is decided, what has been
checked and what gets built in which order.

## How it works

1. **Ingest** a playlist and download its audio to a local cache.
2. **Measure** each track: whole, first 20 seconds, last 20 seconds.
3. **Chapter** tracks into moods.
4. **Order** tracks inside each chapter for the smoothest transitions.
5. **Review** the proposal with the agent; give rulings in plain language.
6. **Write** the approved order back to the playlist, after a snapshot.

You drive it by talking to Claude Code in this folder. The engine underneath
is a command-line tool:

```
uv sync
uv run segue --help
uv run pytest
```

## Requirements

- Python 3.12 (installed by `uv`)
- `ffmpeg` on the PATH
- Node.js, used by `yt-dlp` for YouTube

## Audio stays local

Downloaded audio lives in `cache/`, which is not committed. Measuring tracks
therefore only works on a machine that has downloaded them. Downloading audio
from YouTube is against YouTube's terms of service; that choice and its
consequences belong to whoever runs the tool.
