# Sound profile: beatless and slow-moving

## What this profile is for

Rules for music with no beat, or almost none, that moves slowly: long held tones
(drones), tape loops, sparse piano, organ and choral pieces and the like. It is
not tied to a genre: a chapter gets it when most of its tracks are tagged
`beatless` by measurement, whatever their titles say. A chapter with a steady
beat gets `default` instead.

A **seam** is the join between two neighbouring tracks. You start anywhere, so
every seam counts equally. YouTube plays one track after another with no
blending, so the only tool here is choosing which track follows which.

## How this music is sequenced

**Sourced** means the linked page gives the advice; most are DJ blogs, forum
posts and mastering guides, so they are opinion, not proof. **Judgement** means
the research found nothing and this is a reasoned default you can overrule.

1. **With no beat, match keys rather than speed.** Key is the family of notes a piece is built on. *Sourced:* [Pioneer DJ](https://blog.pioneerdj.com/djtips/how-to-be-a-background-dj). Speed counts a little when both tracks do have a clear beat; that is *judgement*.
2. **Key is a guide, not a rule.** The right next track beats the perfect match, and clashes matter less when there is little harmony. *Sourced:* [Digital DJ Tips](https://www.digitaldjtips.com/to-mix-in-key-or-not/), [Pioneer DJ](https://blog.pioneerdj.com/?p=711)
3. **Keep similar sounds together to hold a mood.** *Sourced:* [LANDR](https://blog.landr.com/album-sequencing/)
4. **Check each ending against the next beginning, and match their levels.** *Sourced:* [psy-amb](https://psy-amb.blogspot.com/2012/07/how-to-mix-ambient-music.html?m=1)
5. **Treat a fade as the way into the next track.** Let echoes die away. *Sourced:* [LANDR](https://blog.landr.com/album-sequencing/). Pairing a slow fade with a slow start, and a sudden stop with a sudden start, is *judgement*.
6. **Silence is a signal.** Little or none keeps a mood going; a longer one marks a big change. *Sourced:* [iZotope](https://www.izotope.com/en/learn/album-sequencing-in-the-age-of-streaming), [LANDR](https://blog.landr.com/album-sequencing/)
7. **Bridge a bad pair.** The source uses a short ambient snippet ([psy-amb](https://psy-amb.blogspot.com/2012/07/how-to-mix-ambient-music.html?m=1)); pieces with no melody bridge most easily ([Pioneer DJ](https://blog.pioneerdj.com/djtips/how-to-be-a-background-dj)). *Sourced.* Here the bridge has to be a whole track from the playlist.
8. **Contrast is allowed on purpose.** Calm after intense makes the intensity land harder. *Sourced:* [Djrum interview](https://toneglow.substack.com/p/tone-glow-187-djrum?open=false). The engine only looks for smoothness, so it will not plan contrast; ask for a pair and it is kept as a ruling (a lasting instruction from you).

Not used: advice to open quiet, peak in the middle and close quiet
([psy-amb](https://psy-amb.blogspot.com/2012/07/how-to-mix-ambient-music.html?m=1)).
It assumes a listener who starts at the beginning.

The research found **no sequencing advice** for these, so all are *judgement*:

- **Sacred organ and choral:** place by sound, like everything else, but avoid leaving one alone between two synthetic drones.
- **Hauntology and tape loops:** crackle and hiss are part of the texture, so prefer neighbours that share them.
- **Slowed-and-reverb:** treat as soft, blurred ambient. If a known song shows through, treat it as a vocal track.
- **Vocals or piano among drones:** a clear voice or bare piano pulls attention forward. Prefer two or three together, or a sparse track on either side.

## Root notes and tuning

Both are *judgement*: the research found no sequencing advice for either.

- **Root notes.** Where a passage has no dependable key but a clear note it rests
  on (its root), the two roots are compared instead. This matters because drones
  a semitone apart grind against each other; a fourth or fifth sits easily.
- **Tuning.** Some recordings sit between the notes of concert pitch, measured in
  cents (hundredths of a semitone). A tape-slowed track beside a concert-pitch
  one sounds sour even when their keys "match".

## What to avoid

- Abrupt full swaps of sound, called "too jarring" on a [DJ forum](https://forum.djtechtools.com/t/any-tips-on-mixing-chill-out-and-ambient/52296). *Sourced.*
- Too much harsh or very loud material: "a little goes a long way" ([Djrum](https://toneglow.substack.com/p/tone-glow-187-djrum?open=false)). *Sourced.*
- One unbroken stretch of the same calm. All-beatless sets can be too chill, so vary the energy ([Pioneer DJ](https://blog.pioneerdj.com/djtips/how-to-be-a-background-dj)). *Sourced.* Here the change comes between chapters.
- A loud ending into near silence, or a long fade into a hard start, unless you asked for it. *Judgement.*

## How moods connect

All *judgement*. The agent uses this to name chapters and explain weak seams;
the engine does not read it.

| From / to | Fit | Why, or what to put between |
| --- | --- | --- |
| Liminal and dreamy | Comfortable | Both soft, blurred and distant |
| Dreamy and melancholic | Comfortable | Same softness, sadder notes |
| Melancholic and devout | Comfortable | Both slow and solemn; piano or strings sit near organ |
| Liminal and creepy | Comfortable | Empty spaces turn uneasy without a big change in sound |
| Devout and creepy | Depends | Low organ sits near dark drone; bright choir does not |
| Melancholic and creepy | Bridge | A worn tape loop or out-of-tune piano |
| Dreamy and creepy | Bridge | A plain, tuneless liminal drone |
| Loud post-rock and anything quiet | Bridge | A track that starts full and ends thin |

## What the measurements cannot hear

- **Mood and meaning.** The fingerprint (numbers describing overall texture) can place devout and creepy together because both are slow and dark.
- **Voices, words, faith and memory.** It does not reliably know a hymn from a synthetic choir, or that a sample is familiar.
- **The middle.** Except for the fingerprint, a seam compares only the last 20 seconds with the first 20. A swell in the middle goes unseen.
- **Key in blurred or out-of-tune music.** A drone can have a clear central note, but tape wobble and detuned piano confuse the reading. Unclear keys are skipped.
- **Whether a beat matters.** The engine scores how regular a beat is, from 0 to 1, and skips speed when either track is below 0.6. It cannot tell a faint tick from a beat that drives the track.
- **Final volume.** Levels are measured from the audio file; a streaming service may change them on playback.

## Settings

```toml
approved = "2026-12-31, by the agent under the owner's standing go-ahead for test runs; the owner has not read this profile yet"

[applies_to]
tags = ["beatless"]
min_share = 0.6

[weights]
key = 0.15
tempo = 0.05
loudness = 0.25
brightness = 0.10
edges = 0.20
fingerprint = 0.35
tuning = 0.10

[limits]
key_margin_min = 0.05
pulse_min = 0.6
root_confidence_min = 0.5
tuning_confidence_min = 0.3

[scales]
tempo_full_pct = 20
loudness_full_db = 15
brightness_full_octaves = 1.5
fade_full_s = 14
tuning_full_cents = 40
```

Weights are relative importance and need not add up to 1. They are informed by
an early sample of 82 measured tracks, but not yet by anyone's ears. An
earlier version (`key` 0.10, `tempo` 0, `fade_full_s` 12) cut the average seam
cost (0 is seamless, 1 is roughest) from 0.51 to 0.32 in a draft order; 20 of
81 seams were still weak.

- `key` 0.15: 80% of those tracks have a dependable key, so it earns more than a token share; still below the default 0.25, because key is a guide here.
- `tempo` 0.05: only 32% have a dependable beat and the rest are skipped, so a small value separates mismatched beats without steering the order.
- `loudness` 0.25: with no beat to carry you across, a volume jump is the most obvious jolt.
- `brightness` 0.10: a dark-to-sharp change matters, but the fingerprint partly covers it.
- `edges` 0.20: how gradually tracks end and begin is most of what you hear at an unblended seam.
- `fingerprint` 0.35: holding a mood is the main aim, so overall texture counts most.
- `key_margin_min` 0.05: the default for how clear a key must be; 80% of tracks pass it.
- `pulse_min` 0.6: the default; in tests steady clicks score above 0.9, drones and isolated hits below 0.3.
- `tempo_full_pct` 20: the default; nothing suggests changing it.
- `loudness_full_db` 15: above the default 12, because whole tracks range from -33 to -7 dB and the engine must still tell bad from worse.
- `brightness_full_octaves` 1.5: the default; nothing suggests changing it.
- `fade_full_s` 14: half of measured opening fades last over 7 seconds and one in ten over 14, so only the longest count as fully gradual.
- `tuning` 0.10: enough to separate a sour pair without outranking level or texture; *judgement*.
- `root_confidence_min` 0.5 and `tuning_confidence_min` 0.3: a doubtful note or tuning reading is skipped rather than trusted. A root comparison counts with the weight of `key`.
- `tuning_full_cents` 40: a gap of 40 cents (most of the way to halfway between two notes) counts as the worst case.

## Open to your correction

1. Is a hard cut from a loud track into near silence ever welcome? If often, `loudness` and `edges` drop.
2. Should organ and choral pieces sit together, or be scattered as islands? Together raises `fingerprint` or gives them their own chapter; scattered lowers it.
3. When two held tones clash, is that unpleasant or part of the creepiness? Unpleasant raises `key`; welcome takes it towards 0.
4. Which bothers you more: a sudden volume change, or a smooth join into a different mood? The first raises `loudness`, the second `fingerprint`.
5. Should tracks with clear voices be kept together? The engine cannot hear this, so it would become rulings, and `fingerprint` could drop slightly.
