# Sprout app

Flutter, iOS and Android. Needs a real microphone (with the platform's echo cancellation), so desktop and web aren't targets.

## Setup

```bash
./tool/bootstrap.sh     # flutter create for ios/ + android/, then patches:
                        #   iOS: NSMicrophoneUsageDescription, local-network ATS exception
                        #   Android: RECORD_AUDIO, INTERNET, MODIFY_AUDIO_SETTINGS, cleartext, minSdk 24
```

Platform folders are generated rather than committed, so they always match your Flutter version. Built and tested on Flutter 3.38.

## Run

Start the server first (see the root README). Then:

```bash
# Android emulator (the host machine is 10.0.2.2):
flutter run --dart-define=SPROUT_URL=ws://10.0.2.2:8000/v1/session

# iOS simulator:
flutter run --dart-define=SPROUT_URL=ws://localhost:8000/v1/session

# Device on your LAN, with the latency overlay:
flutter run --dart-define=SPROUT_URL=ws://192.168.1.20:8000/v1/session --dart-define=SPROUT_DEBUG=true
```

| dart-define | Default | |
|---|---|---|
| `SPROUT_URL` | `ws://10.0.2.2:8000/v1/session` | |
| `SPROUT_TOKEN` | `dev-token` | must match the server's `SPROUT_API_TOKEN` |
| `SPROUT_CHILD_ID` | `demo-child` | memory is keyed by this |
| `SPROUT_MOUTH_SYNC` | `ab` | `tuned`, `baseline`, or `ab` (random per session, for the [naturalness study](../docs/NATURALNESS.md)) |
| `SPROUT_DEBUG` | `false` | on-screen line with the arm and per-turn latency marks |

Simulators have no echo cancellation worth the name. Use headphones there, or the mic will hear Sprout and interrupt it.

## How it fits together

```
lib/
  audio/
    mic.dart              record: PCM16 16 kHz stream, echoCancel + noiseSuppress
    player.dart           flutter_pcm_sound, pull model, small native buffer, release() on barge-in
    playback_clock.dart   fed - remaining at each callback, extrapolated between them
    local_vad.dart        energy VAD; stricter while Sprout is playing (echo)
  character/
    viseme.dart           viseme ids (match the server) and mouth shapes
    mouth_driver.dart     tuned: keyframes + lead + easing + pause detection; baseline: loudness flap
    sprout_animator.dart  blinks, breathing, lean, gaze, leaves: springs toward per-presence targets
    sprout_painter.dart   the character, all CustomPainter (no image assets)
  conversation/
    conversation_controller.dart   mic → socket, socket → player, barge-in, playback reports
    presence.dart                  listening / attentive / thinking / speaking / settling / interrupted
  net/session_client.dart          WebSocket + the post-session rating POST
  protocol/messages.dart           wire messages (mirrors server/src/sprout/protocol.py)
  ui/                              talk screen, rating sheet
```

The mic stays open while Sprout talks. Each mic chunk goes to the server (for STT and server-side barge-in) and through the local VAD. If the child starts talking during playback, the app silences playback in the same frame and tells the server exactly how many milliseconds were played.

The mouth is drawn against **the playback clock**, not against when audio arrived over the network, so jitter in delivery never shows up as lip-sync drift.

## Test

```bash
flutter analyze
flutter test
```

Tests cover the protocol, viseme timeline and both drivers, the playback clock, the presence machine, the VAD, and the controller (with fake transport, mic and speaker), plus a widget smoke test.
