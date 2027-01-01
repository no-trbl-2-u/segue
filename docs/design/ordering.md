# Design: profiles, chapters, order, rulings, proposal, report

Implements PLAN.md phases 3 and 4. Terms are defined in PLAN.md. Dependencies:
numpy and scikit-learn only, imported inside functions, never at module top of
a stage. Everything is deterministic: no randomness anywhere, and tracks are
always processed sorted by `video_id` unless a step says otherwise.

Common conventions

- Files are read and written with `store.read_json` / `store.write_json`. Floats are rounded to 4 decimals when written, never during computation.
- User errors are `raise SystemExit("segue: ...")`, one plain sentence saying what to do.
- Titles printed to the console go through `.encode("ascii", "replace").decode()` (Windows consoles). Files keep full Unicode.
- YouTube ids can start with `-`, so ids only appear inside `key:value` flag values.

## 1. Which tracks go where

Start from `playlist.json` `tracks`, in position order. Each video id lands in exactly one of places 2 to 5:

1. A second or later copy of an id is noted in `duplicates` and otherwise ignored.
2. Excluded by a ruling: `excluded`.
3. No file in `data/tracks/`: `unmeasured`. Kept in original order after the parked tracks.
4. Longer than `order.park_over_minutes`: `parked`, unless a `chapter` ruling names a chapter. Length is the measurement's `duration_s`, or the playlist's if that is missing or 0; strictly greater than the limit, as in `describe`. A ruling can also place a shorter track in `parked`.
5. Everything else is **sequenced** and belongs to a chapter.

`playlist.json` `failed` is used only to print the reason beside an unmeasured track, and to list failures that are not in `tracks`.

## 2. Sound profile: `profiles/<name>.md`

Prose for the agent plus exactly one fenced block opened by a line reading ` ```toml `. The directory is `config.ROOT / "profiles"`, or `SEGUE_PROFILES_DIR` if set (tests). Committed.

Parsing: `re.findall(r"^```toml[ \t]*\n(.*?)^```[ \t]*$", text, re.M | re.S)`. Zero or several matches is an error. Parse with `tomllib`. A missing key takes its default. An unknown table or key, a negative or non-numeric value, a non-positive scale, or weights summing to 0 is an error naming the file and key (catches typos).

| Key | Default | Meaning |
| --- | --- | --- |
| `approved` | `""` | Date the owner approved this profile. Empty means not approved (see 6, drafts) |
| `weights.key` | 0.25 | Importance of key relation |
| `weights.tempo` | 0.25 | Importance of tempo match |
| `weights.loudness` | 0.15 | Importance of a loudness jump |
| `weights.brightness` | 0.10 | Importance of a brightness jump |
| `weights.edges` | 0.05 | Importance of matching how gradually A ends and B begins |
| `weights.fingerprint` | 0.20 | Importance of overall texture and mood |
| `weights.tuning` | 0.10 | Importance of matching tuning |
| `limits.key_margin_min` | 0.05 | Below this key margin on either side, key is skipped |
| `limits.pulse_min` | 0.6 | Below this pulse on either side, tempo is skipped |
| `limits.root_confidence_min` | 0.5 | Below this on either edge, the root note is not compared |
| `limits.tuning_confidence_min` | 0.3 | Below this on either track, tuning is skipped |
| `scales.tempo_full_pct` | 20 | Tempo difference, in percent, that counts as the worst case |
| `scales.loudness_full_db` | 12 | Loudness jump that counts as the worst case |
| `scales.brightness_full_octaves` | 1.5 | Brightness jump that counts as the worst case |
| `scales.fade_full_s` | 8 | Fade length, in seconds, that counts as fully gradual |
| `scales.tuning_full_cents` | 40 | Tuning gap that counts as the worst case |

An optional table says which chapters the profile is picked for (see 5, Profile choice): `[applies_to]` with `tags = ["beatless"]` (required, not empty) and `min_share = 0.6` (above 0, at most 1; default 0.6). It fits when at least that share of the tracks carry all the listed tags. `default.md` has none and is the fallback.

Weights are relative and need not sum to 1. The two limits match the constants in `describe.py`. The profile's name is its file name.

`profiles/default.md` contains the block above with every key written out, `approved = ""` (only the owner's approval fills it in), and these prose sections:

- **Use it for:** music with a steady beat and clear harmony; the starting point for any new profile.
- **Key neighbours:** the Camelot wheel numbers the 24 keys 1 to 12, A for minor, B for major. Same code, one step round, or the same number with the other letter all blend; far apart clashes.
- **Tempo:** within about 6% feels like the same speed. Half and double time also work, slightly less well.
- **Energy flow:** avoid sudden jumps in loudness or brightness. There is no opener and no peak-time arc, because the owner starts anywhere.
- **What the measurements miss:** vocals, lyrics, language, era, recording quality, and quiet moments in the middle of a track.

`profiles/beatless.md` (applies to `beatless`) should raise `edges`, `loudness` and `fingerprint`, lower `key`, and set `tempo` to 0 (see 11).

## 3. Seam cost

Compares A's `outro` window with B's `intro` window. Each term gives a distance `d` from 0 (no difference) to 1 (worst), or a skip reason. `clip` is to 0..1.

**Silence.** If either window's `loudness_db` is at or below -60, skip key, tempo and brightness with reason `silent`. Loudness is clamped to at least -60 before comparing, so digital silence does not dominate. Any missing or non-finite input skips its term with reason `missing`.

**Key.** Skip as `no_clear_key` if either `key_margin < key_margin_min`. Parse `"<note> <major|minor>"`, accepting sharps and flats; anything else is `missing`. With pitch class `pc` (C = 0):

- major: number `(pc * 7 + 7) % 12 + 1`, letter B. (C major is 8B, G major 9B.)
- minor: number `((pc + 3) * 7 + 7) % 12 + 1`, letter A. (A minor is 8A, C# minor 12A.)

`steps = min((n1 - n2) % 12, (n2 - n1) % 12)`, 0 to 6:

| steps | 0 | 1 | 2 | 3 | 4 | 5 | 6 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| same letter | 0 | 0.15 | 0.40 | 0.65 | 0.85 | 0.95 | 1.0 |
| other letter | 0.10 | 0.35 | 0.55 | 0.75 | 0.90 | 1.0 | 1.0 |

**Root.** Only when key was skipped as `no_clear_key` or `missing`, and `analysis.outro` of A and `analysis.intro` of B both have a `root` with `root_confidence >= root_confidence_min` (else `no_clear_root` or `missing`; `key_used` when key counted). It takes the `key` weight. By the gap between the roots in semitones, folded to 0..6:

| semitones | 0 | 1 | 2 | 3 | 4 | 5 | 6 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| d | 0 | 0.9 | 0.6 | 0.4 | 0.4 | 0.2 | 1.0 |

Its record has `a`, `b` (root names) and `semitones`.

**Tuning.** From the top-level `tuning_cents` and `tuning_confidence` of both records (`unsure_tuning` below the limit). `c = |b - a| % 100`, `c = min(c, 100 - c)`, `d = clip(c / tuning_full_cents)`. Its record has `a`, `b` and `cents` (c).

**Tempo.** Skip as `no_clear_beat` if either `pulse < pulse_min`; `missing` if either tempo is not above 0. Let `x = log2(tempo_b / tempo_a)`. For each `k` in (0, -1, 1): `pct = (2 ** abs(x + k) - 1) * 100`, candidate `pct / tempo_full_pct + (0.15 if k else 0)`. `d = clip(smallest candidate)`. Record which `k` won (first wins ties).

**Loudness.** `d = clip(abs(b - a) / loudness_full_db)`, in both directions alike.

**Brightness.** `d = clip(abs(log2(max(b, 50) / max(a, 50))) / brightness_full_octaves)`.

**Edges.** Uses the optional window field `fade_s`: seconds A's outro takes to decay, seconds B's intro takes to rise. Read it with `.get`; absent or None skips the term as `missing`. `soft = clip(fade_s / fade_full_s)`, `d = abs(soft_a - soft_b)`. A long fade into a hard start is a jolt, and a hard stop into a slow rise is a hole. A plain bonus for gradual edges would be useless: each track's edges add the same amount in every order, so only a comparison can change the order. This formula is a design judgement, not a sourced rule.

**Fingerprint.** A 512-number CLAP vector of length 1, for the whole track rather than a window. Skip as `no_fingerprint` if either is None. `d = clip((1 - dot(a, b)) / fingerprint_full)`. `fingerprint_full` is the 95th percentile of `1 - dot` over all pairs of sequenced and parked tracks that have fingerprints, at least 0.02; 1.0 if there are fewer than two. It is relative to the playlist because tracks of one genre sit close together. It is stored in the proposal.

**Total.** Over terms that are not skipped and have weight above 0:

```
share_t = weight_t * d_t / sum(weights of the counted terms)
cost    = sum(share_t)              # always 0..1
```

If no term counts, cost is 0.5 and the seam is marked `"unjudged": true`. A skipped term hands its importance to the rest, so a drone seam and a beat-driven seam both use the full 0..1 range. A zero-weight term is recorded as skipped with reason `not_used`.

Term record (written to the proposal; `a` and `b` are the compared values):

```json
{"d": 0.15, "share": 0.05, "a": "C# minor (12A)", "b": "G# minor (1A)"}
{"skipped": "no_clear_beat"}
```

`a` and `b` are strings for key and numbers for tempo, loudness, brightness and edges (`fade_s`); fingerprint has neither. Tempo adds `"fold": 0 | -1 | 1`.

## 4. Rulings: `rulings.json`

```json
{
  "next_id": 3,
  "rulings": [
    {"id": "r1", "type": "before", "tracks": ["idA", "idB"], "said": "keep A right before B", "added": "2026-12-31"},
    {"id": "r2", "type": "chapter", "tracks": ["idC"], "chapter": "ch03", "said": "C belongs with the dark ones", "added": "2026-12-31"}
  ]
}
```

A missing file means no rulings. `said` holds the owner's words.

| Type | Tracks | Meaning | Enforced by |
| --- | --- | --- | --- |
| `before` | 2 or more | Each directly before the next | Fused into one unit with fixed inner order |
| `apart` | 2 or more | No two of them ever neighbours, in either order, including across chapter joins | 1000 added to that seam in the search matrix, then a final check |
| `together` | 2 or more | One unbroken run, any inner order | Solved as a small path first, then fused into one unit |
| `chapter` | 1 or more, plus `chapter` | Placed in that chapter, or in `"parked"` | Placement step |
| `exclude` | 1 or more | Left out, and removed from an existing playlist on apply | Never enters the sequence |

Resolving, in `rulings.resolve`:

1. Drop excluded tracks from every other ruling. For `before`, keep only the original adjacent pairs with both tracks present; do not link across the gap. A ruling with nothing left to do is ignored.
2. Build chains from the `before` pairs. Error if a track has two different successors or predecessors, or there is a cycle.
3. Merge `together` sets that share a track. Each set absorbs the whole chain of any member; merge again if that makes sets overlap. The merged group is one unbroken run.
4. A ruling other than `exclude` that names an unmeasured track or an id not in the playlist is an error.

Placing, in `rulings.sections`: each chain or set is a **bundle** and must sit in one section. First match wins: the section named by a `chapter` ruling on any member (two different ones is an error); if every member is parked by length, parked; if only some are, an error suggesting a `chapter` ruling; otherwise the chapter holding most members, ties to the chapter listed first in `chapters.json`. A `chapter` ruling naming a chapter that does not exist is an error.

Every error names the ruling id and quotes `said`. After ordering, if any chosen seam is an `apart` pair, stop with `segue: could not satisfy r5 ("...")` and write nothing. Rulings are never silently dropped.

## 5. Chapters: `segue chapters`

### Feature space

`F`, always available, one row per sequenced track, from the `whole` window: `loudness_db` (at least -60), `log2(max(brightness_hz, 50))`, `log1p(pulse)`. Standardise each column (subtract mean, divide by standard deviation; a column with deviation under 1e-6 becomes 0), then clip to -3..3. Key is left out because it is not mood; tempo because it is often undependable.

`X`, used when at least 80% of sequenced tracks have a fingerprint: the fingerprints themselves. They have length 1, so Euclidean distance ranks pairs exactly as cosine does. Tracks without one have no row. If used, `features` is `"fingerprint"`, otherwise `"measurements"`.

Distance from a track to chapters: Euclidean to each chapter's mean row, in `X` if the track has a row and every chapter has at least one, otherwise in `F`. Ties go to the earlier chapter.

### Grouping

Ward agglomerative clustering (`AgglomerativeClustering(linkage="ward")`): no seed, and the same input always gives the same groups. With `n` rows in the chosen space, sorted by id:

1. `n < 16`: one chapter. Skip to step 5.
2. Candidate counts: `k_max = min(12, n // 8)`, `k_min = min(k_max, ceil(n / 25))`. For 158 tracks, 7 to 12; for 20, 1 to 2. `--count N` tries only N, limited to 1..`max(1, n // 5)`, at any `n`.
3. For each k, cluster, then dissolve small groups: while the smallest group has fewer than 5 tracks and more than one group remains, move each of its tracks to the nearest other group (means taken before the moves).
4. Score by `silhouette_score` on the result. A result with one group scores 0.10, so a split must be clearly better than none. Take the highest score; scores within 0.01 of the best go to the smallest k.
5. Attach tracks that have no row in `X` to the nearest chapter using `F`.
6. While a group has more than 40 tracks, split it in two with Ward in the chosen space (`F` if any member lacks a row in `X`). If either half has fewer than 5, leave it whole and do not retry it. Skip this step with `--count`.
7. Number groups `ch01`, `ch02`... by their smallest original playlist position.

### `chapters.json`

```json
{
  "playlist_id": "PL...",
  "features": "fingerprint",
  "default_profile": "default",
  "parked_profile": "default",
  "parked_profile_by": "auto",
  "parked_profile_reason": "no profile's tags cover enough of these tracks",
  "next_chapter": 9,
  "chapters": [
    {
      "id": "ch01",
      "name": "Chapter 1",
      "name_by": "engine",
      "locked": false,
      "profile": "beatless",
      "profile_by": "auto",
      "profile_reason": "82% of tracks are beatless",
      "distinctive_tags": ["beatless", "dark"],
      "tracks": ["id1", "id2"],
      "summary": {"tracks": 17, "loudness_db": -24.1, "brightness_hz": 910.0,
                  "clear_key": 9, "clear_beat": 2, "typical": ["id2", "id7", "id1"]}
    }
  ]
}
```

- `profile` is filled on every run; see Profile choice below. `parked_profile` likewise, for the parked section.
- `distinctive_tags`: up to 5 tags with the largest share in the chapter minus share in the whole playlist (sequenced and parked), only if positive and on at least 2 of the chapter's tracks. Uploader-only tags and `root-*`, `key-*`, `mode-*` are ignored.
- `name_by` is `engine`, `agent` or `owner`. Chapter ids are never reused.
- `summary` helps the agent name the chapter: medians, counts of dependable key and beat on the `whole` window by the chapter's own profile limits, and the 3 tracks nearest the chapter's mean. Recomputed on every run.
- `tracks` is membership, sorted by original position. It is not the play order.

### Profile choice

1. A chapter the owner set by hand (`--profile ch03:NAME`, `profile_by: owner`) keeps it.
2. Else, if the owner set a playlist default (`--profile NAME`, `default_profile_by: owner`), that (`profile_by: playlist`).
3. Else picked by tags (`profile_by: auto`): of the profiles whose `applies_to` fits, the one with the most tags, then the highest `min_share`, then by name; otherwise `default`. Uploader-only tags do not count. `profile_reason` says why.

`--profile [ch03:|parked:]auto` lifts a choice. If no track has tags, `default` is used and one line says to run `segue tag`. An older `chapters.json` naming `ambient-drone` is read as follows: a chapter or parked setting becomes `beatless`; the playlist-wide setting is dropped in favour of tags, with a printed note. Older settings without `*_by` count as the owner's.

### Re-running

- **Default run, file exists:** membership is kept. Tracks now gone, parked or excluded are removed; new ones join the nearest chapter; empty unlocked chapters are deleted. All names, merges and profiles survive.
- **`--regroup`:** chapters that are `locked`, have a profile set by hand, or are named by any `chapter` ruling, are kept as they are. All other tracks are grouped afresh with new ids. If fewer than 5 remain and a kept chapter exists, they join the nearest kept chapter instead.
- Bundles and `chapter` rulings are applied after both, so the stored membership always obeys the rulings.

### Flags

| Flag | Effect |
| --- | --- |
| `--regroup`, `--count N` | As above. `--count` requires `--regroup`, except on a first run |
| `--rename ch03:Name` (repeatable) | Set the name, `name_by: agent` |
| `--owner` | With `--rename`: `name_by: owner` and lock the chapter. An agent rename of an owner-named chapter is refused |
| `--merge ch03,ch05` (repeatable) | Move the later chapters' tracks into the first and lock it. `chapter` rulings naming a merged-away id are rewritten to the first |
| `--move ch03:ID[,ID]` (repeatable) | The owner's move, stored as `chapter` rulings (one per track, replacing any earlier one for that track). `parked` is allowed as the target |
| `--said "..."` | Owner's words stored with `--move` |
| `--profile NAME` or `--profile ch03:NAME` or `--profile parked:NAME` (repeatable) | Set the playlist default, one chapter's or the parked section's profile. The profile must parse; `auto` goes back to picking by tags |
| `--lock ch03`, `--unlock ch03` (repeatable) | Protect a chapter from `--regroup`, or stop protecting it |

Flags apply in this order: regroup, merge, move, rename, lock and unlock, profile. An unknown chapter id is an error and nothing is written. The stage prints one line per chapter: id, name, track count, summary, typical titles, distinctive tags, profile and reason; then the parked section's profile.

## 6. Order: `segue order`

Flags: `--rule TYPE:ID,ID[,...]` (for `chapter`, `--rule chapter:ch03:ID,ID`), repeatable; `--said "..."` for the rules being added; `--unrule r3`, repeatable; `--rules` prints the rulings and exits; `--draft`. Rule changes are saved only if the whole run succeeds.

**Preconditions.** `chapters.json` exists. Every sequenced track has a chapter from membership or a ruling, otherwise the error says to run `segue chapters`. Every profile in use has a non-empty `approved`, unless `--draft`. With `--draft`, the proposal is a draft only if a profile in use is unapproved. A draft can be reported but has no proposal code, so it cannot be applied. This is PLAN.md's profile gate.

**Matrices.** For each profile in use, build `raw[i][j]`, the seam cost from track i to track j, over all sequenced and parked tracks, with the diagonal unused. `search` is `raw` plus 1000 for each `apart` pair in both directions. A seam is always scored with the profile of the section containing its second track, joins included.

**Path solver.** One function serves everything. `solve(units, cost, head, tail)`, where a unit is a list of track indices with fixed inner order:

1. Reduce to units: `A[u][v] = cost[last of u][first of v]`, `h[u] = head[first of u]`, `t[u] = tail[last of u]`. A path's cost is `h[first unit] + sum(A) + t[last unit]`.
2. Build a nearest-neighbour path from every unit (ties to the lowest index). Keep the 3 cheapest distinct paths by path cost.
3. Improve each by repeated passes: reverse any stretch of units (2-opt; units themselves are never reversed), then move any run of 1 to 3 units elsewhere without reversing it (or-opt). Accept a change that lowers the full path cost by more than 1e-9 and continue. Stop after a pass with no change, or 50 passes.
4. Return the cheapest result, ties to the first found.

Costs are not symmetric, so recompute the whole path cost for each candidate with numpy indexing (`A[p[:-1], p[1:]].sum()`). Target: under a minute at 165 tracks.

**Steps**

1. Resolve rulings and place tracks in sections. For each `together` set, solve its chains with zero `head` and `tail` and the section's profile, and fuse the result into one unit. Every other chain is a unit; every remaining track is a unit of one.
2. Chapter sequence: distances between chapter means (in `X` if every chapter has a row there, otherwise `F`), solved as single-item units with zero `head` and `tail`. Reversing gives the same cost, so use the direction whose first chapter id is smaller. Empty chapters are left out. The parked section, if any, goes last.
3. Forward pass through the sections. `head[j]` is `search[previous section's last track][j]` with this section's profile (zero for the first). `tail[i]` is the smallest `search[i][b]` over tracks b in the next section with that section's profile (zero for the last). This makes chapters end on tracks that join cheaply.
4. Two refining sweeps: re-solve each section with its real neighbours fixed, and keep the result only if the total cost falls by more than 1e-9.
5. Check every ruling against the final sequence, then write `proposal.json`. Print the average seam cost against the original order, and the number of weak seams.

The owner cannot currently rule on chapter sequence. Add that only if asked for.

## 7. `proposal.json` and the proposal code

`playlist_id`, `code` and `order` are a fixed contract with the write-back stage.

```json
{
  "schema": 1,
  "playlist_id": "PL...",
  "code": "3fa9c1d2",
  "order": ["id1", "id2", "id8", "id9"],
  "draft": false,
  "title": "...",
  "created_at": "2026-12-31T12:00:00Z",
  "chapters": [
    {"id": "ch04", "name": "Slow fog", "profile": "beatless", "tracks": ["id1", "id2"], "mean_cost": 0.21}
  ],
  "parked": {"profile": "beatless", "tracks": ["id8"], "mean_cost": null},
  "unmeasured": [{"video_id": "id9", "reason": "video unavailable"}],
  "excluded": ["id10"],
  "duplicates": ["id2"],
  "seams": [
    {"from": "id1", "to": "id2", "kind": "inside", "profile": "beatless",
     "cost": 0.21, "unjudged": false,
     "terms": {"key": {"skipped": "no_clear_key"}, "tempo": {"skipped": "not_used"},
               "loudness": {"d": 0.31, "share": 0.14, "a": -24.0, "b": -20.3},
               "brightness": {"d": 0.1, "share": 0.03, "a": 900.0, "b": 1000.0},
               "edges": {"skipped": "missing"},
               "fingerprint": {"d": 0.08, "share": 0.04}}}
  ],
  "stats": {"mean_cost": 0.2, "original_mean_cost": 0.41, "weak_seams": 6},
  "scales": {"fingerprint_full": 0.62},
  "rulings_applied": ["r1", "r2"],
  "inputs": {"playlist": "<sha256>", "chapters": "<sha256>", "rulings": "<sha256>",
             "measurements": "<sha256>", "profiles": {"beatless": "<sha256>"}, "park_over_minutes": 15}
}
```

- `order` is the final playlist: sequenced tracks, then parked, then any unmeasured. Unmeasured tracks are included so that write-back never mistakes them for removals. Each id appears once.
- `seams` covers every neighbouring pair of sequenced and parked tracks, in order. `kind` is `inside`, `chapter_join` (the second track starts a chapter) or `parked_join`. Unmeasured tracks have no seams.
- A section's `mean_cost` averages its inside seams, null if it has none. `original_mean_cost` scores the same tracks in their original order, with the same profile rule. A weak seam costs 0.40 or more. `raw` costs are stored, never the 1000 penalty.
- `inputs` hashes are SHA-256 of canonical JSON (`json.dumps(x, sort_keys=True, separators=(",", ":"))`, UTF-8) of: the playlist's `[video_id, duration_s]` list in order; `chapters.json`; the rulings list; `{video_id: measurement}` for this playlist without `measured_at`. A profile's hash is of its file text with line endings normalised to `\n`.

**Code.** The first 8 hex characters of the SHA-256 of canonical JSON of `{"playlist_id": ..., "order": [...], "removed": sorted(excluded)}`. Removals are included because approval must cover them. Costs, names and timestamps are not, so re-running with the same result keeps the same code. A draft's `code` is the empty string.

**For `segue apply` (phase 6).** Refuse if `draft` is true or the code is empty, if the code recomputed from the file differs from the stored code or from the one given, or if `proposal.is_stale` returns anything. Remove only ids in `excluded`. Extra copies in `duplicates`, and videos on YouTube that the proposal does not mention, are left at the end, never deleted.

## 8. Report: `segue report`

Reads `proposal.json`, checks `inputs` against the files on disk, and stops with "run `segue order` again" if any differ. Writes `report.md` in the playlist folder and prints its path, the summary and the code. Flag: `--weakest N` (default 10).

Sections, for a reader who is not a musician:

1. **Summary.** Title; tracks in chapters, parked, unmeasured, excluded; average seam cost now and before, as "0.20, was 0.41 (0 is seamless, 1 is the roughest possible)"; number of weak seams. A draft says at the top that it cannot be applied until its profiles are approved, naming them.
2. **Chapters.** Table: number, name, tracks, minutes, first track, last track, profile, distinctive tags ("Stands out for"). Proposal chapters carry `distinctive_tags`.
3. **The order.** One table per chapter, then parked, then unmeasured: position in the playlist, title, channel, length, and "Into the next track": `smooth` under 0.20, `fine` under 0.40, `rough` from 0.40, `not judged` if unjudged, blank where there is no seam. Escape `|` in titles.
4. **Weakest seams.** The N most expensive, most expensive first: positions, both titles, cost, and a reason.
5. **What could not be measured.** Of the sequenced and parked tracks, how many have no dependable key and how many no dependable beat (whole window, their own profile's limits), and one sentence saying those comparisons were skipped and the rest counted for more. Tracks without a fingerprint, if any. Unmeasured tracks with reasons, and failures not in the playlist.
6. **Your rulings.** Each with the owner's words. Excluded tracks are listed by title as "will be removed from the playlist". Duplicates are listed as "extra copy, left at the end".
7. **Proposal code.** The code, and "Approving this report approves exactly this order and these removals."

**Reasons.** Take the terms with `d >= 0.25`, largest `share` first, at most two, joined with "; ". If none qualify, use the largest share. Unjudged: "Nothing could be compared here." Phrases, where A is the first track and B the second:

| Term | Phrase |
| --- | --- |
| loudness, B louder | "A ends quiet and B starts much louder (8 dB)" |
| loudness, B quieter | "A ends loud and B starts much quieter (8 dB)" |
| brightness, B brighter | "A ends dark and B opens much brighter" |
| brightness, B darker | "A ends bright and B opens much darker" |
| edges, A more gradual | "A fades away slowly but B starts abruptly" |
| edges, B more gradual | "A stops abruptly but B takes a while to build" |
| root | "both are held tones a semitone apart (C into C#)" |
| tuning | "B is tuned about 45 cents (hundredths of a semitone) away from A" |
| key | "their keys clash (C# minor into G major)"; under d 0.5, "their keys are only loosely related (...)" |
| tempo | "the speed changes (92 to 118 beats per minute)" |
| fingerprint | "they have a different overall texture and mood" |

Use "somewhat" instead of "much" when `d` is under 0.5.

## 9. Modules

`rulings.py` and `proposal.py` are additions to the requested layout: rulings are shared by three stages, and the code and stale check by `order`, `report` and `apply`.

```python
# src/segue/profile.py
TERMS = ("key", "tempo", "loudness", "brightness", "edges", "fingerprint", "tuning")  # weighted
@dataclass(frozen=True)
class Profile:
    name: str; approved: str; weights: dict[str, float]
    key_margin_min: float; pulse_min: float; tempo_full_pct: float
    loudness_full_db: float; brightness_full_octaves: float; fade_full_s: float
    root_confidence_min: float; tuning_confidence_min: float; tuning_full_cents: float
    applies_tags: tuple[str, ...]; min_share: float
def pick(records: list[dict]) -> tuple[str, str]   # (name, reason)
def profiles_dir() -> Path
def parse(name: str, text: str) -> Profile
def load(name: str) -> Profile

# src/segue/seam.py   (measurements are the dicts from store.load_measurement)
def camelot(key: str) -> tuple[int, str] | None
def fingerprint_full(measurements: list[dict]) -> float
def seam(a: dict, b: dict, profile: Profile, fp_full: float) -> dict   # {"cost", "unjudged", "terms"}
def matrix(measurements: list[dict], profile: Profile, fp_full: float) -> np.ndarray   # loops over seam()

# src/segue/rulings.py
@dataclass
class Resolved:
    excluded: set[str]
    chains: list[list[str]]              # length >= 2, not inside a set
    sets: list[list[list[str]]]          # each set is a list of chains, singles included
    apart: dict[tuple[str, str], str]    # sorted pair -> ruling id
    placed: dict[str, str]               # video id -> chapter id or "parked", from chapter rulings
def load(playlist_id: str) -> dict
def save(playlist_id: str, data: dict) -> None
def add(data: dict, type: str, tracks: list[str], said: str, chapter: str | None = None) -> dict
def remove(data: dict, ruling_id: str) -> dict
def resolve(data: dict, playlist_ids: set[str], unmeasured: set[str]) -> Resolved
def sections(data: dict, resolved: Resolved, chapter_order: list[str], member: dict[str, str]) -> dict[str, str]
    # member: video id -> chapter id or "parked" before rulings; returns it after placement. data is for error text

# src/segue/proposal.py
def split(playlist: dict, excluded: set[str], placed: dict[str, str], park_minutes: float) -> dict   # section 1
def code_for(playlist_id: str, order: list[str], excluded: list[str]) -> str
def inputs(playlist_id: str, profile_names: list[str]) -> dict
def load(playlist_id: str) -> dict
def is_stale(proposal: dict) -> list[str]        # names of inputs that changed

# src/segue/stages/chapters.py
def add_arguments(parser) -> None
def features(measurements: list[dict]) -> tuple[str, np.ndarray, np.ndarray]   # mode, X (NaN rows where missing), F
def means(X, F, groups: list[list[int]]) -> tuple[str, np.ndarray]             # which space, one row per group
def group(X, F, mode: str, count: int | None = None) -> list[list[int]]
def run(args) -> int

# src/segue/stages/order.py
def add_arguments(parser) -> None
def solve(units: list[list[int]], cost, head, tail) -> list[list[int]]
def build(playlist_id: str, rulings_data: dict, draft: bool) -> dict           # the proposal, not yet written
def run(args) -> int

# src/segue/stages/report.py
def add_arguments(parser) -> None
def reason(seam: dict) -> str
def render(proposal: dict, playlist: dict, measurements: dict, rulings_data: dict, weakest: int) -> str
def run(args) -> int
```

`resolve` runs before `split`, because exclusions and placements decide the split. The unmeasured ids it needs depend only on which track files exist. When `order` adds or removes rulings, `inputs["rulings"]` must hash the new list, so save `rulings.json` just before computing `inputs` and writing the proposal.

Rough size: profile 60, seam 110, rulings 100, proposal 60, chapters 160, order 140, report 100.

## 10. Tests that must pass

- Camelot: C major 8B, A minor 8A, C# minor 12A, Db major 3B. 60 against 120 bpm gives tempo `d` 0.15.
- Every cost is in 0..1; a seam with key and tempo skipped equals the weighted mean of the remaining terms; two silent windows give loudness 0; windows without `fade_s` work.
- Profile parsing: defaults filled in; unknown key, zero blocks and two blocks are errors.
- No fingerprints at all, and no dependable key or tempo at all: chapters, order and report all complete.
- One of 20 tracks without a fingerprint still gets a chapter.
- Two runs on the same inputs give the same `chapters.json`, `order` and code.
- Owner rename, merge and move survive both a default run and `--regroup`.
- Each ruling type holds in the output; contradictions exit naming the ruling and write nothing.
- `order` plus `excluded` equals the playlist's distinct ids, with no repeats.
- On 8 units, `solve` is never worse than the best nearest-neighbour path.
- An unapproved profile is refused without `--draft`; a draft's code is empty. Changing a ruling by hand makes the report refuse until `order` is run again.

## 11. Measurement changes this design wants

**`Window.fade_s: float | None = None`** (new, optional). Take the RMS level in dB, smoothed over 0.5 seconds. The reference is the window's 90th-percentile level. For an intro, `fade_s` is the time from the start until the level first comes within 6 dB of the reference; for an outro, the time from the last such moment to the end. Leading or trailing silence therefore counts. None for `whole`, and for a window whose reference is at or below -60 dB. Until it exists the `edges` term is skipped and everything else works.

**`Window.pulse`** is currently the spread of onset strength divided by its mean. That measures spikiness, not a steady beat. On synthetic 20-second clips a beatless drone scored 1.14 and three isolated hits scored 8.3, both above the 1.0 limit, while the one real cached track scored 0.61. It should become a measure of regularity, such as the normalised autocorrelation of onset strength at the detected beat interval (0 to 1). Until then, set tempo weight 0 in profiles for beatless music rather than relying on `pulse_min`. When it changes, recalibrate `pulse_min` here, in the profiles and in `describe.py` together.

Done 2026-12-31: `pulse` is now the peak normalised autocorrelation of onset strength in the 40 to 200 bpm range (0 to 1, zeroed when onset variation is tiny), `fade_s` is measured, and `pulse_min` is 0.6 everywhere, calibrated on 62 real tracks (24 passed).
