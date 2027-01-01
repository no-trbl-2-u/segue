# segue

Talk to an agent to curate, create and edit playlists. The agent orders tracks
by sound it has measured from the audio itself: key, tempo, loudness,
brightness and an overall sound fingerprint, compared between the end of one
track and the start of the next.

Status: the engine and the `dj` skill are built. Writing to YouTube has been
tried on a private copy playlist. See [PLAN.md](PLAN.md) for what is decided,
what has been checked and what is still open.

## How it works

1. **Ingest** a playlist and download its audio to a local cache. Cached files
   can be renamed to artist and title.
2. **Measure** each track: whole, first 20 seconds, last 20 seconds.
3. **Tag** each track: words describing its sound, from the measurements, the
   fingerprint, the uploader and you.
4. **Chapter** tracks into moods. Each chapter gets a sound profile, a file in
   `profiles/` saying how that kind of sound is sequenced, picked by its tags.
   Sound that no profile fits gets a research pass and a new one.
5. **Order** tracks inside each chapter for the smoothest transitions.
6. **Review** the proposal with the agent; give rulings in plain language.
7. **Write** the approved order back to the playlist, after a snapshot.

You drive it by talking to Claude Code in this folder; the agent follows
`.claude/skills/dj/SKILL.md`. Writing to YouTube needs a one-time Google
setup, described in `docs/google-setup.md`. The engine underneath is a
command-line tool (`segue progression <playlist>` draws a proposal as one local page of
charts):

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
