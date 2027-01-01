# segue

A playlist agent. The owner talks to you here; you run the engine
(`uv run segue <stage> <playlist>`) and explain its proposals. Read `PLAN.md`
first: it holds the decisions, the terms, the phases and the stop conditions.

## Rules

1. **This repository is public.** Never commit audio, credentials, playlist
   URLs or anything that identifies the owner. `cache/`, `data/`, `secrets/`
   and `segue.local.toml` are ignored; keep it that way.
2. **Never write to a playlist without approval of that exact proposal.** An
   earlier approval does not carry over to a changed proposal. Save a snapshot
   before every write and read the playlist back after it.
3. **Respect the stop conditions in `PLAN.md`.** When one triggers, stop and
   tell the owner; do not work around it.
4. **Rulings are permanent until the owner lifts them.** Store each ruling and
   re-apply it on every reorder.
5. **Explain in plain language.** Say why a seam is weak ("the first ends
   loud and bright, the second opens quiet and dark"), not only its score.
   Define a term the first time it appears; the terms are in `PLAN.md`.
6. **Check free memory before measuring or tagging a whole playlist** and run
   long jobs in the background.
7. **Choose sequencing rules only after measuring and tagging.** Describe tracks
   by tags, not genre.

## Commands

```
uv sync                 # install
uv run segue --help     # engine stages
uv run pytest           # tests (single process; do not add parallel workers above 4)
```

`yt-dlp` needs `--js-runtimes node` for YouTube; the `yt-dlp[default]` dependency supplies the rest.

## Layout

- `src/segue/` the engine; `cli.py` lists the stages: ingest, measure, tag,
  describe, suggest, chapters, order, report, progression, apply, restore
- `tags.toml` tag thresholds and sound tags; `profiles/` sound profiles
- `segue.toml` committed defaults; `segue.local.toml` this PC's playlists
- `cache/audio/` downloaded audio, named by video id, or `<artist>--<title>`
  after `ingest --rename`; `index.json` maps ids to names
- `data/` playlists, measurements, tags, proposals, rulings, snapshots
- `spikes/` one-off experiments kept as evidence for the plan
