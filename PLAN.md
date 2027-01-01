# Plan

segue is a playlist agent: the owner talks to Claude Code in this folder, and
the agent curates, creates and edits playlists using sound measured from the
audio itself. The first test is a 165-track YouTube playlist ("the liminal
playlist").

## Decisions

| Topic | Decision |
| --- | --- |
| Architecture | One DJ agent, one skill. A single Claude Code conversation follows the `dj` skill and runs engine commands step by step (chosen 2026-12-31 from `docs/pipeline-options.html`, option A) |
| Audio | Downloaded to `cache/` on the owner's PC and kept. Never committed |
| Repository | Public on GitHub. Measuring audio only works on a PC that holds the cache |
| Budget | $0 beyond the Claude subscription: free local tools only |
| Shape | Mood chapters first. Inside a chapter, DJ ordering: same or neighbouring key, similar vibe, similar tempo |
| Chapters | The agent proposes them from measured sound; the owner renames, merges and moves |
| Sound profiles | One file per kind of sound, saying how it is sequenced, keyed to tags. Only a draft order is possible until the owner has approved every profile in use |
| Describing tracks | Tags, not genre |
| Choosing rules | Only after measuring and tagging, never from titles or a guessed genre |
| Listening | In order from a random starting point, so every neighbouring pair counts and no track is "the opener" |
| Numbered series | Free to scatter |
| Long tracks | Over 15 minutes (a setting) parked at the end, ordered among themselves by the same rules |
| Write-back | An existing playlist is reordered in place after a snapshot. A new playlist is created. Either only after the owner approves that exact proposal |
| New tracks | The agent suggests candidates; the owner approves each one |
| Seam preview | Not needed; the owner judges by listening in YouTube |
| Spotify | After YouTube works |

## Terms

- **Tag:** a short word describing a track. It comes from its measurements
  (measured), its fingerprint against the fixed vocabulary in `tags.toml`
  (sound), the uploader's YouTube tags (source) or the owner (owner).
- **Sound fingerprint:** a list of numbers describing a track's texture and
  mood. Tracks that sound alike have similar numbers.
- **Seam:** the join between two neighbouring tracks.
- **Seam cost:** a score for one seam. It compares the last 20 seconds of a
  track with the first 20 seconds of the next on key relation, tempo, loudness
  and brightness jumps, fades and fingerprint distance, and the two tracks'
  tuning. Root notes stand in for keys when a key is unclear. Lower is smoother.
- **Key margin:** how clearly one key beats the runner-up for a track. A low
  margin means the track has no dependable key and key rules are skipped.
- **Pulse:** how strongly a beat is present. Low pulse means tempo rules are
  skipped.
- **Root:** the note a passage rests on.
- **Mode:** which of seven scales is used around the root.
- **Tuning offset:** how far a recording sits from standard pitch, in cents
  (hundredths of a semitone).
- **Distinctive tags:** the tags a chapter has more often than the playlist as a
  whole.
- **Sound profile:** a file describing how one kind of sound is sequenced:
  what its selectors do, which seam measurements count and how much, and what
  the measurements cannot capture.
- **Ruling:** an instruction from the owner that the engine must respect, such
  as leaving a track out or "keep these two together".
- **Gate:** a point where nothing continues without the owner's approval.

## Architecture

```
owner  <->  DJ agent (Claude Code, following the dj skill)
                 |  runs
                 v
            segue engine (Python, this PC)
            ingest -> measure -> tag -> describe -> chapters -> order -> report -> apply / restore
            (suggest finds new tracks when wanted)                              |
                 |                                                              |
            cache/audio, data/                                           YouTube API
```

What gets built:

| Part | Where | Purpose |
| --- | --- | --- |
| Engine commands | `src/segue/` | `ingest`, `measure`, `tag`, `describe`, `suggest`, `chapters`, `order`, `report`, `apply`, `restore` |
| Tag vocabulary | `tags.toml` | Tag thresholds and the sound tags |
| The skill | `.claude/skills/dj/SKILL.md` | The whole workflow: intake questions, when to run which command, the three gates, how to research a genre, how to explain a proposal |
| Sound profiles | `profiles/<name>.md` | Prose for the agent plus a block of seam-cost weights, and the tags it applies to, that the engine reads |
| Playlist data | `data/playlists/<id>/` | `playlist.json`, `chapters.json`, `proposal.json`, `rulings.json`, `log.md`, `snapshots/` |
| Track data | `data/tracks/<video id>.json` | Names, measurements and tags, shared by every playlist that contains the track |
| Audio | `cache/audio/`, with `index.json` | Downloaded audio; the index maps video ids to file names |

This architecture keeps progress in the conversation and enforces gates by
instruction. Two cheap guards offset that:

- **Progress log.** At every gate the agent appends one line to the playlist's
  `log.md` (what was decided, what comes next), so a new session can pick up.
- **Proposal code.** `segue report` prints a short code for the proposal.
  `segue apply` only runs when given that code, and the skill tells the agent
  to pass it only after the owner approved that proposal. A changed proposal
  has a new code.

## What is already checked

| Check | Result (2026-12-31) |
| --- | --- |
| Listing the playlist with `yt-dlp` | Works: 165 tracks with title, channel and duration |
| Downloading audio | Works for one track (Opus, about 1 MB per minute). Needs the `yt-dlp[default]` package and `--js-runtimes node`; with both there are no warnings |
| Measuring with librosa on Windows, Python 3.12 | Works: `spikes/measure_one.py` reported key, tempo, loudness and brightness for whole, intro and outro |
| YouTube API allowance | 10,000 units a day, resetting at midnight Pacific. A playlist insert, move or delete costs 50; a list call costs 1. Search is capped at 100 calls a day |
| Google sign-in in test mode | The saved sign-in expires after 7 days |
| Fingerprint model | CLAP (`laion/clap-htsat-unfused`) runs on this PC's processor: about 1 second per track, 19 seconds to load, about 1.4 GB of memory |
| Measuring speed | About half a second per minute of audio; peak memory about 1.2 GB |
| Ordering speed | 165 tracks are grouped, ordered and reported in under 5 seconds |
| Write-back on YouTube | On a private 20-track copy: create, dry run, reorder, interrupted run and resume, removal, addition and restore all worked |

## Status (2026-12-31)

Everything through phase 8 is built. What "built" means differs by part:

| Part | State |
| --- | --- |
| `ingest`, `measure`, `tag`, `describe` | Run on the real liminal playlist: 165 tracks ingested, renamed, measured with analysis, and tagged |
| `chapters`, `order`, `report` | Run on the real playlist as a draft. The order awaits the owner's listening |
| Sound profiles | `default.md` and `beatless.md` written, with research notes in `profiles/research/`. Both carry a provisional approval that the agent recorded for test runs; **the owner has read neither**, and approval is still theirs to give |
| `apply`, `restore` | Verified on a real copy playlist (see the table above). Not run on the liminal playlist |
| `suggest` | One live search run; accepting and rejecting candidates tested offline only |
| `dj` skill | Written; not yet followed by a fresh session (the phase 7 check) |
| Spotify | Not started |

Still unverified against real YouTube: how it reports a private or deleted
video, how a playlist not sorted "Manual" answers, a real out-of-quota error,
and signing in again after 7 days.

### Test rounds (2026-12-31)

Three fresh agents ran the workflow on small playlists using only the `dj`
skill, with the owner's decisions delegated for test playlists.

| Round | Result |
| --- | --- |
| Reorder an existing private playlist of 20 in place | Done on YouTube; read-back matched; average seam cost 0.51 to 0.33, 5 weak seams |
| Create a playlist from a mixed pile of 24 | Done on YouTube; read-back matched; 3 chapters; average seam cost 0.50 to 0.37, 9 weak seams |
| Grow a playlist from 6 seeds with `suggest` | First attempt blocked by YouTube's bot check after the day's download volume; it cleared within about two hours. Then: 9 candidates found, downloaded and ranked; the 4 best fits accepted; done on YouTube with 10 tracks; read-back matched; average seam cost 0.52 to 0.33, 2 weak seams. The fit score put organ pieces at the top and a spoken lecture at the bottom |

What the rounds changed: a private playlist is now listed through the
signed-in API; a failed lookup no longer blanks titles; `suggest` stops with an
error code and explains the bot check; regrouping numbers chapters from ch01;
dry runs name tracks and `apply` prints the units it spent.

### Known gaps

- After many downloads in a day YouTube can refuse new ones with a bot check.
  It usually clears in hours. The opt-in `cookies_from_browser` setting in
  `segue.local.toml` is the owner's decision.
- `suggest` can offer a second recording of a piece already in the playlist;
  nothing detects that two uploads are the same composition.
- Nobody has judged any order by ear yet. Seam cost went down in every test,
  but whether a lower cost sounds better is unproven.

- Sound tags are limited to two (`organ`, `synth-pad`). Mood and most
  instrument tags need the owner.
- `tag --add` and `--drop` take one track per command.
- No seam term uses mode yet.
- The real playlist was reordered on 2027-01-01 at the owner's request (146 moves over two quota days; read-back matched). The owner has not yet judged the order by ear.
- `suggest` needs at least one measured track in the playlist to rank against;
  a playlist started from a described vibe needs anchor tracks first.
- No ruling sets the sequence of chapters, and a chapter cannot be empty.
- New playlists are created private; the owner changes that in YouTube.
- Reports show titles, not video ids, so two uploads of one song look alike.
- `apply --new` on a long playlist can take more than one day's allowance; it
  resumes when the same command is run again.
- A candidate whose download failed is remembered and only retried with
  `suggest --retry-failed`.
- An unavailable added track stops a normal `apply`; only `--new` and
  `restore` skip it.

## Phases

Each phase ends with a check. A phase is not done until its check passes. The
code for phases 1 to 8 exists (see Status); the checks that need the owner's
ears or approval are still open. The phases give the order things were built; in
use, sound profiles are chosen after measuring and tagging.

### Phase 0: skeleton (done)

Repository, settings, command-line shell, tests, this plan.

### Phase 1: ingest

`segue ingest <playlist>` reads the playlist into
`data/playlists/<id>/playlist.json` and downloads audio to
`cache/audio/<video id>.<ext>`.

- Skips tracks already cached, so a stopped run resumes and audio the owner
  downloaded by hand with the same file naming is reused.
- Records each failed download with its reason.
- Fetches each track's artist, title, album, year and uploader tags.
- `--rename` (with `--dry-run` to preview) names cached audio
  `<artist>--<title>.<ext>`; `--name` stores the owner's correction.
- Accepts a playlist URL, a name from `segue.local.toml`, or a list of track
  links (for seed tracks).
- Check: all 165 tracks of the liminal playlist are cached or listed as failed.
- **Stop condition:** if more than 10% of tracks fail to download, pause and
  find another way to get audio.

### Phase 2: measure, tag and describe

`segue measure <playlist>` writes `data/tracks/<video id>.json` per track.
`segue tag <playlist>` adds tags to each record, and `segue describe <playlist>`
prints a summary the agent reads.

- Key, key margin, tempo, pulse, loudness and brightness for the whole track,
  the first 20 seconds and the last 20 seconds, using librosa. Audio is decoded
  through ffmpeg.
- A deeper `analysis` section holds root, mode, tuning offset, dynamics,
  timbre, rhythm and file facts, with a confidence or "dependable" flag where a
  value can be doubtful. An ordinary run upgrades older records. The intro and
  outro are measured on sound: silence at either end is skipped.
- Tags come in four kinds (see Terms). The owner's are never overwritten. A
  sound tag is kept in `tags.toml` only if it stays stable when its wording
  changes.
- Tracks over the park threshold are measured on their edges and a sample of
  the middle, not end to end.
- Fingerprint model: test CLAP against a lighter option on the pilot set for
  install size, memory use and whether its nearest neighbours sound alike to
  the owner. Pick one and record why.
- `describe` reports the share of tracks with a dependable key and a
  dependable tempo, the loudness and brightness spread, and rough groupings.
- Check free memory before a full run; run it in the background.
- Check: the 20-track pilot set is measured and described.

### Phase 3: sound profiles and the first research pass

The profile format, and the first profile: `profiles/beatless.md`.

- A profile has two parts: plain-language guidance (how selectors in this
  genre sequence tracks, what to avoid, what the measurements miss) and a
  weights block the engine reads (how much key, tempo, loudness, brightness
  and fingerprint each count toward seam cost, and the margins below which key
  and tempo are ignored). An `applies_to` table lists the tags it applies to.
- `segue chapters` picks each chapter's profile from its tags and records why;
  `default.md` is the fallback. `--profile` overrides; `auto` lifts that.
- Research pass for beatless, slow-moving music, aimed at what the
  pilot's `describe` output shows standard DJ rules cannot cover. Findings go
  into the profile with their sources, so the pass is never repeated.
- A general DJ profile (`profiles/default.md`) holds the standard rules: key
  neighbours, tempo matching, energy flow.
- A playlist may use different profiles for different chapters.
- A new research pass is run when no profile's tags fit a chapter well, or the
  owner says this music has conventions the rules miss. A profile is never named
  after a genre guess.
- If a sound needs a measurement the engine lacks, the profile says so and the
  gap becomes build work.
- **Gate:** the owner reads and approves each new profile.
- Check: the owner has approved `beatless.md`.

### Phase 4: chapters, order and report, on the pilot

`segue chapters`, `segue order`, `segue report`.

- Chapters: group by fingerprint; the agent proposes each name from the
  chapter's distinctive tags and artists, and the owner renames.
- Order: lowest total seam cost inside each chapter, using the chapter's
  profile weights; neighbouring chapters are those closest in sound, joined at
  their best-matching edge tracks.
- Report: chapters, order, every seam cost, the weakest seams with reasons in
  plain language, and the proposal code.
- Rulings from the owner are stored in `rulings.json` and re-applied on every
  reorder.
- Check: the owner reviews the pilot report.
- **Stop condition:** if the owner rejects the pilot's chapters twice after
  tuning, pause; chapter definition moves to the owner naming chapters first.

### Phase 5: full proposal for the liminal playlist

Run phases 1 to 4 on all 165 tracks: 158 sequenced, 7 parked. Iterate with the
owner through rulings.

- **Gate:** the owner approves one specific proposal.

### Phase 6: write-back

`segue apply <playlist> <proposal code>`, `segue restore`.

- The owner creates a Google Cloud project and sign-in credentials once
  (about 15 minutes, with step-by-step guidance). Credentials live in
  `secrets/`, never committed.
- Two modes: reorder an existing playlist in place, or create a new playlist
  and add tracks in order.
- Before reordering, save a snapshot of the current order. Reorder with the
  fewest moves that produce the approved order. Worst case for 165 tracks is
  164 moves, 8,200 units, inside one day's allowance.
- After any write, read the playlist back and compare it with the proposal.
- First test: build a 20-track copy playlist (about 1,050 units), reorder it,
  restore it. Done on a private copy (see Status).
- **Stop condition:** nothing is written to the original playlist until a
  reorder and a restore have both succeeded on the copy.
- Check: the liminal playlist matches the approved order, confirmed by reading
  it back.

### Phase 7: the `dj` skill

One skill that carries the workflow so any fresh session can run it.

- Intake: what the owner is starting from (an existing playlist, seed tracks,
  a described vibe, or a pile), plus length, mood and what to avoid.
- The step order, which command each step runs, and what to tell the owner
  after each.
- The three gates (profile, each added track, final order) and the proposal
  code rule.
- The profile gate: how to check the profile picked by tags, and how
  to run and record a research pass when none does.
- The progress log, and how to resume from it.
- How to explain seams and chapters in plain language.
- Check: a fresh Claude Code session reorders a second, different existing
  playlist using only the skill and this repository.

### Phase 8: suggesting tracks and creating playlists

`segue suggest <playlist>` plus the creation half of the skill.

- Candidates come from `yt-dlp` search (the API allows only 100 searches a
  day), are downloaded and measured, then ranked by fit to a chapter or to
  the seeds.
- **Gate:** the owner accepts or rejects each candidate.
- Three starting points, all handled by the same skill: seed tracks, a
  described vibe (research first, then anchor tracks the owner picks), or a
  pile of tracks (group, cut misfits, fill thin chapters).
- Check: one new playlist in a genre with no existing profile is built from a
  described vibe to a finished YouTube playlist.

### Phase 9: Spotify

A second connection that reads and edits Spotify playlists. Spotify provides
neither audio nor measurements to new apps, so each Spotify track is matched
to the same recording on YouTube and measured from that.

## Open questions

1. Should playlist contents, measurements and rulings (`data/`) be committed
   to this public repository? They are ignored until the owner decides.
2. Which licence, if any, should the repository carry?
