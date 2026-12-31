# Plan

segue is a playlist agent: the owner talks to Claude Code in this folder, and
the agent curates, creates and edits playlists using sound measured from the
audio itself. The first test is a 165-track YouTube playlist ("the liminal
playlist").

## Decisions (interview, 2026-12-31)

| Topic | Decision |
| --- | --- |
| Build | Claude Code workbench: a Python command-line engine plus project skills. A connector or a review board can be layered on the same engine later |
| Audio | Downloaded to `cache/` on the owner's PC and kept. Never committed |
| Repository | Public on GitHub. Measuring audio only works on a PC that holds the cache |
| Budget | $0 beyond the Claude subscription: free local tools only |
| Shape | Mood chapters first. Inside a chapter, DJ ordering: same or neighbouring key, similar vibe, similar tempo |
| Chapters | The agent proposes them from measured sound; the owner renames, merges and moves |
| Listening | In order from a random starting point, so every neighbouring pair counts and no track is "the opener" |
| Numbered series | Free to scatter |
| Long tracks | Over 15 minutes (a setting) parked at the end, ordered among themselves by the same rules |
| Write-back | Reorder the original playlist in place, after a snapshot, and only after the owner approves that proposal |
| New tracks | The agent suggests candidates; the owner approves each one |
| Seam preview | Not needed; the owner judges by listening in YouTube |
| Spotify | After YouTube works |

## Terms

- **Sound fingerprint:** a list of numbers describing a track's texture and
  mood. Tracks that sound alike have similar numbers.
- **Seam:** the join between two neighbouring tracks.
- **Seam cost:** a score for one seam. It compares the last 20 seconds of a
  track with the first 20 seconds of the next on key relation, tempo, loudness
  jump and fingerprint distance. Lower is smoother.
- **Key margin:** how clearly one key beats the runner-up for a track. A low
  margin means the track has no dependable key and key rules are skipped.
- **Pulse:** how strongly a beat is present. Low pulse means tempo rules are
  skipped.
- **Ruling:** an instruction from the owner that the engine must respect, such
  as a pin, a veto or "keep these two together".

## What is already checked

| Check | Result (2026-12-31) |
| --- | --- |
| Listing the playlist with `yt-dlp` | Works: 165 tracks with title, channel and duration |
| Downloading audio with `yt-dlp` | Works for one track (Opus, 138 kbps, about 1 MB per minute). It warns that no JavaScript runtime is set; phase 1 passes `--js-runtimes node` |
| Measuring with librosa on Windows, Python 3.12 | Works: `spikes/measure_one.py` reported key, tempo, loudness and brightness for whole, intro and outro |
| YouTube API allowance | 10,000 units a day, resetting at midnight Pacific. A playlist insert, move or delete costs 50; a list call costs 1. Search is capped at 100 calls a day |
| Google sign-in in test mode | The saved sign-in expires after 7 days |

Not yet checked: the fingerprint model, key and tempo quality on drone and
ambient tracks, and time and memory needed to measure about 20 hours of audio.

## Phases

Each phase ends with a check. A phase is not done until its check passes.

### Phase 0: skeleton (done)

Repository, settings, command-line shell with one subcommand per stage, tests,
this plan.

### Phase 1: ingest

`segue ingest <playlist>` reads the playlist into `data/playlists/<id>/playlist.json`
and downloads audio to `cache/audio/<video id>.<ext>`.

- Skips tracks already cached, so a stopped run resumes.
- Records each failed download with its reason.
- Check: the 20-track pilot set and then all 165 tracks are cached.
- **Stop condition:** if more than 10% of tracks fail to download, pause and
  find another way to get audio.

### Phase 2: measure

`segue measure <playlist>` writes `data/tracks/<video id>.json` per track.

- Key, key margin, tempo, pulse, loudness and brightness for the whole track,
  the first 20 seconds and the last 20 seconds, using librosa. Audio is decoded
  through ffmpeg.
- Tracks over the park threshold are measured on their edges and a sample of
  the middle, not end to end.
- Fingerprint model: test CLAP against a lighter option on the pilot set for
  install size, memory use and whether its neighbours sound alike to the
  owner. Pick one and record why.
- Check free memory before a full run; run it in the background.
- Check: the pilot set is measured, and the share of tracks with a dependable
  key and a dependable tempo is reported.

### Phase 3: chapters, order and report, on the pilot

`segue chapters`, `segue order`, `segue report`.

- Chapters: group by fingerprint; the agent names each group.
- Order: lowest total seam cost inside each chapter; neighbouring chapters are
  those closest in sound, joined at their best-matching edge tracks. Key and
  tempo terms count only when both tracks have a dependable reading.
- Report: chapters, order, every seam cost, and the weakest seams with reasons
  in plain language.
- Rulings from the owner are stored and re-applied on every reorder.
- Check: the owner reviews the pilot report.
- **Stop condition:** if the owner rejects the pilot's chapters twice after
  tuning, pause; chapter definition moves to the owner naming chapters first.

### Phase 4: full proposal for the liminal playlist

Run phases 1 to 3 on all 165 tracks: 158 sequenced, 7 parked. Iterate with the
owner through rulings until the proposal is approved.

- Check: the owner approves one specific proposal.

### Phase 5: write-back

`segue apply`, `segue restore`.

- The owner creates a Google Cloud project and sign-in credentials once
  (about 15 minutes, with step-by-step guidance). Credentials live in
  `secrets/`, never committed.
- Before any write, save a snapshot of the current order.
- Reorder with the fewest moves that produce the approved order. Worst case
  for 165 tracks is 164 moves, 8,200 units, inside one day's allowance.
- First test: build a 20-track copy playlist (about 1,050 units), reorder it,
  restore it.
- **Stop condition:** nothing is written to the original playlist until a
  reorder and a restore have both succeeded on the copy.
- Check: the original playlist matches the approved order, confirmed by
  reading it back.

### Phase 6: agent skills

Project skills that teach the agent the workflow: reorder a playlist, edit a
playlist (add, remove, move with rulings), create a playlist.

- Check: a fresh Claude Code session reorders a second, different playlist
  using only the skills and this repository.

### Phase 7: suggesting tracks

The agent finds candidate tracks for a described vibe or for a chapter,
downloads and measures each, ranks them by fit, and adds only those the owner
approves. Search goes through `yt-dlp`, because the API allows 100 searches a
day.

- Check: for one chapter, the owner accepts at least some candidates and the
  accepted ones are placed by seam cost.

### Phase 8: Spotify

A second connection that reads and edits Spotify playlists. Spotify provides
neither audio nor measurements to new apps, so each Spotify track is matched
to the same recording on YouTube and measured from that.

## Open questions

1. Should playlist contents, measurements and rulings (`data/`) be committed
   to this public repository? They are ignored until the owner decides.
2. Which licence, if any, should the repository carry?
