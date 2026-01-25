import 'dart:math' as math;

import 'viseme.dart';

/// Produces the mouth shape for the current frame from the audio playback clock.
abstract interface class MouthDriver {
  /// [playedMs]: how much of the current turn's audio has reached the speaker.
  /// [dtMs]: time since the previous frame.
  MouthShape update(double playedMs, double dtMs);

  /// Is Sprout in a deliberate pause (between sentences), as opposed to talking?
  /// The character uses this to breathe and blink so silence reads as intent.
  bool isPausing(double playedMs);

  void reset();
}

/// Sorted viseme keyframes for one turn.
class VisemeTimeline {
  final List<VisemeKey> _keys = [];

  bool get isEmpty => _keys.isEmpty;
  double get endMs => _keys.isEmpty ? 0 : _keys.last.t;

  void addAll(Iterable<VisemeKey> keys) {
    for (final k in keys) {
      if (_keys.isEmpty || k.t >= _keys.last.t) {
        _keys.add(k); // segments arrive in order: the fast path
      } else {
        _keys.insert(_indexAfter(k.t), k);
      }
    }
  }

  void clear() => _keys.clear();

  /// Index of the last key with t <= ms, or -1.
  int indexAt(double ms) => _indexAfter(ms) - 1;

  Viseme at(double ms) {
    final i = indexAt(ms);
    return i < 0 ? Viseme.rest : _keys[i].viseme;
  }

  /// How long the key active at [ms] lasts (infinite for the last one).
  double holdAt(double ms) {
    final i = indexAt(ms);
    if (i < 0) return _keys.isEmpty ? double.infinity : _keys.first.t - ms;
    return i + 1 < _keys.length ? _keys[i + 1].t - _keys[i].t : double.infinity;
  }

  int _indexAfter(double ms) {
    var lo = 0, hi = _keys.length;
    while (lo < hi) {
      final mid = (lo + hi) >> 1;
      if (_keys[mid].t <= ms) {
        lo = mid + 1;
      } else {
        hi = mid;
      }
    }
    return lo;
  }
}

/// The tuned driver: keyframed visemes from TTS timestamps, eased on the playback clock.
///
/// What makes it read as natural (each one was a separate A/B in testing):
/// * [leadMs]: the mouth moves slightly *before* the sound. People see lips
///   shape a sound before they hear it; zero lead looks dubbed.
/// * Asymmetric easing: mouths open more slowly than they close ([openTauMs]
///   vs [closeTauMs]), and bilabials (m, b, p) snap fully shut, because a
///   "b" that doesn't close looks wrong even when everything else is right.
/// * Pauses: a rest that lasts at least [pauseMs] mid-reply is flagged so the
///   character can take a visible breath instead of freezing.
class VisemeMouthDriver implements MouthDriver {
  VisemeMouthDriver({
    this.leadMs = 40,
    this.openTauMs = 45,
    this.closeTauMs = 28,
    this.bilabialTauMs = 14,
    this.pauseMs = 220,
  });

  final double leadMs;
  final double openTauMs;
  final double closeTauMs;
  final double bilabialTauMs;
  final double pauseMs;
  final VisemeTimeline timeline = VisemeTimeline();
  MouthShape _current = MouthShape.closed;

  @override
  MouthShape update(double playedMs, double dtMs) {
    final viseme = timeline.at(playedMs + leadMs);
    final target = kMouthShapes[viseme]!;
    final tau = viseme == Viseme.mbp
        ? bilabialTauMs
        : (target.open < _current.open ? closeTauMs : openTauMs);
    final alpha = 1 - math.exp(-math.max(0, dtMs) / tau);
    _current = MouthShape.lerp(_current, target, alpha);
    return _current;
  }

  @override
  bool isPausing(double playedMs) {
    if (timeline.isEmpty || playedMs >= timeline.endMs) return false;
    return timeline.at(playedMs) == Viseme.rest && timeline.holdAt(playedMs) >= pauseMs;
  }

  @override
  void reset() {
    timeline.clear();
    _current = MouthShape.closed;
  }
}

/// Audio level at each 20 ms window of a turn, for the baseline driver.
class AmplitudeTimeline {
  AmplitudeTimeline({this.windowMs = 20});

  final double windowMs;
  final List<double> _levels = [];

  /// Append levels for audio that starts right after what's already stored.
  void addAll(Iterable<double> levelsDb) => _levels.addAll(levelsDb);

  double at(double ms) {
    final i = (ms / windowMs).floor();
    return (i < 0 || i >= _levels.length) ? -120 : _levels[i];
  }

  void clear() => _levels.clear();
}

/// The baseline: "flap" the jaw with loudness, no shapes, no easing, no lead.
///
/// This is what most talking characters ship with, and what the tuned driver
/// is measured against (docs/NATURALNESS.md).
class AmplitudeMouthDriver implements MouthDriver {
  AmplitudeMouthDriver({this.floorDb = -50, this.rangeDb = 35});

  final double floorDb;
  final double rangeDb;
  final AmplitudeTimeline levels = AmplitudeTimeline();

  @override
  MouthShape update(double playedMs, double dtMs) {
    final open = ((levels.at(playedMs) - floorDb) / rangeDb).clamp(0.0, 1.0);
    return MouthShape(open: open, width: 0.5, round: 0.2);
  }

  @override
  bool isPausing(double playedMs) => false;

  @override
  void reset() => levels.clear();
}
