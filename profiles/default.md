# Sound profile: default

The standard DJ rules. A seam is the join between two neighbouring tracks. The
numbers below say how much each comparison counts when the engine scores a seam.

```toml
approved = ""

[weights]
key = 0.25
tempo = 0.25
loudness = 0.15
brightness = 0.10
edges = 0.05
fingerprint = 0.20

[limits]
key_margin_min = 0.05
pulse_min = 0.6

[scales]
tempo_full_pct = 20
loudness_full_db = 12
brightness_full_octaves = 1.5
fade_full_s = 8
```

## Use it for

Music with a steady beat and clear harmony. It is also the starting point for
any new profile: copy it, then change what the genre needs.

## Key neighbours

A key is the family of notes a track is built on. The Camelot wheel numbers the
24 keys 1 to 12 like a clock face, with A for minor and B for major. Two tracks
blend when they have the same code (8A into 8A), sit one step round (8A into
9A), or share the number with the other letter (8A into 8B). The wheel wraps, so
12 is next to 1. Keys far apart on the wheel clash. When a track has no
dependable key, the comparison is skipped.

## Tempo

Tempo is speed in beats per minute. Within about 6%, two tracks feel like the
same speed. Half and double time (70 into 140) also work, slightly less well.
When a track has no dependable beat, the comparison is skipped.

## Energy flow

Avoid sudden jumps in loudness, or in brightness (how much high, sharp sound
there is compared with low, dull sound). There is no opener and no build to a
peak, because the owner starts anywhere and every seam counts equally.

## What the measurements miss

Vocals, lyrics, language, era, recording quality, and quiet moments in the
middle of a track. When one of these matters, the agent says so and the owner
decides.
