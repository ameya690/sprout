# Naturalness: tuned vs baseline mouth-sync

The question: does the tuned mouth and body-language timing make Sprout feel more natural than the obvious implementation? The app ships both, and a blind A/B to answer it.

## The two arms

| | `baseline` | `tuned` |
|---|---|---|
| Mouth | Jaw opens with audio loudness (20 ms windows), no shapes, no smoothing | Visemes from TTS character timestamps (`tts.segment`), drawn against the playback clock |
| Timing | Sound and mouth simultaneous | Mouth leads audio by 40 ms (lips are seen before sounds are heard) |
| Motion | Instant | Eased: opens over ~45 ms, closes over ~28 ms; m/b/p snap shut (~14 ms), because a "b" without a closed mouth looks wrong |
| Pauses | Mouth just stops | Mid-reply rests ≥ 220 ms trigger a breath and usually a blink |
| Thinking | Shown the moment the server is thinking | Shown only if the reply takes > 300 ms |
| Turn hand-off | Straight to listening | 350 ms "settling" (mouth closes, eyes return to the child) |
| Child talking | No reaction | Leans in ("attentive"), held 600 ms across word gaps |
| Interrupted | Back to listening | Brief "oh!" (brows up, blink), then attentive |

All values are constructor parameters in `mouth_driver.dart`, `presence.dart` and `sprout_animator.dart`, so each can be tested on its own.

## Protocol

1. Build with `--dart-define=SPROUT_MOUTH_SYNC=ab` (the default): each session picks an arm at random. The arm goes to the server in `session.start` and is stored with the session.
2. Testers are not told there are two versions. The rating sheet asks only *"How natural did Sprout feel?"* (1–5, faces) after each session.
3. Same server config (providers, voice, model) for both arms; only the client-side presentation differs. That isolates the effect to mouth and body timing.
4. Aim for at least ~20 rated sessions per arm before reading anything. Each tester should see both arms across sessions, in random order.

Ratings land in the Redis stream `sprout:metrics:ratings` (via the socket or `POST /v1/sessions/{id}/rating`).

## Analysis

```bash
uv run python bench/naturalness.py                 # from Redis
uv run python bench/naturalness.py --csv ratings.csv   # columns: mouth_sync,score
```

Reports per arm `n`, mean score, and the share of sessions rated natural (4–5), plus tuned/baseline ratios for both, each with a bootstrap 95% interval. The share rated natural is the more interpretable headline ("how often did it feel natural?"). Means on a 5-point scale compress differences. Report both, and the interval, and the n.

## Caveats

* Ratings of "natural" also pick up voice, content and latency. Randomising the arm per session spreads those across arms rather than removing them.
* Testers who notice the mouth difference are no longer blind. Ask afterwards and report how many noticed.
* Children and adults rate differently. If testers are parents watching their kids, say so.
