import 'dart:math' as math;

import '../conversation/conversation_controller.dart';
import '../conversation/presence.dart';
import 'viseme.dart';

/// Everything the painter needs for one frame.
class SproutPose {
  const SproutPose({
    required this.mouth,
    required this.blink,
    required this.bob,
    required this.lean,
    required this.leafPerk,
    required this.gazeX,
    required this.gazeY,
    required this.brow,
  });

  static const rest = SproutPose(
    mouth: MouthShape.closed,
    blink: 0,
    bob: 0,
    lean: 0,
    leafPerk: 0.3,
    gazeX: 0,
    gazeY: 0,
    brow: 0,
  );

  final MouthShape mouth;
  final double blink; // 0 open .. 1 shut
  final double bob; // vertical breathing offset, -1..1
  final double lean; // toward the child, 0..1
  final double leafPerk; // 0 droopy .. 1 up
  final double gazeX; // -1..1
  final double gazeY; // -1..1 (negative = up)
  final double brow; // 0 neutral .. 1 raised
}

/// Secondary motion: the things that make a character look alive between words.
///
/// Spring-smoothed toward per-presence targets so state changes never snap.
/// Blinks are randomised (seeded, so tests are deterministic), plus an extra
/// blink and a breath at deliberate pauses, which is most of what makes a
/// pause read as "thinking about what to say" rather than "lagging".
class SproutAnimator {
  SproutAnimator({int seed = 1}) : _rng = math.Random(seed) {
    _nextBlinkMs = _blinkGap();
  }

  final math.Random _rng;
  double _t = 0;
  double _nextBlinkMs = 0;
  double _blinkStart = -1e9;
  double _breathStart = -1e9;
  bool _wasPausing = false;
  Presence _lastPresence = Presence.idle;

  double _lean = 0;
  double _perk = 0.3;
  double _gx = 0;
  double _gy = 0;
  double _brow = 0;

  static const double blinkMs = 150;
  static const double breathMs = 600;

  double _blinkGap() => 2500 + _rng.nextDouble() * 3000;

  SproutPose step(CharacterFrame f, double dtMs) {
    _t += dtMs;
    final p = f.presence;

    if (_t >= _nextBlinkMs) _blink();
    if (f.pausing && !_wasPausing) {
      _breathStart = _t;
      if (_rng.nextDouble() < 0.6) _blink();
    }
    if (p != _lastPresence && (p == Presence.interrupted || p == Presence.settling)) _blink();
    _wasPausing = f.pausing;
    _lastPresence = p;

    final (lean, perk, gx, gy, brow) = switch (p) {
      Presence.idle => (0.0, 0.2, 0.0, 0.3, 0.0),
      Presence.listening => (0.3, 0.9, 0.0, 0.0, 0.0),
      Presence.attentive => (1.0, 1.0, 0.0, 0.0, 0.3),
      Presence.thinking => (0.0, 0.5, 0.6, -0.7, 0.4),
      Presence.speaking => (0.15, 0.75, 0.0, 0.0, 0.1),
      Presence.settling => (0.25, 0.85, 0.0, 0.0, 0.0),
      Presence.interrupted => (0.6, 1.0, 0.0, 0.0, 1.0),
    };
    _lean = _spring(_lean, lean, dtMs, 180);
    _perk = _spring(_perk, perk, dtMs, 250);
    _gx = _spring(_gx, gx, dtMs, 120);
    _gy = _spring(_gy, gy, dtMs, 120);
    _brow = _spring(_brow, brow, dtMs, p == Presence.interrupted ? 50 : 200);

    final sinceBlink = _t - _blinkStart;
    final blink = sinceBlink < blinkMs ? math.sin(math.pi * sinceBlink / blinkMs) : 0.0;
    final sinceBreath = _t - _breathStart;
    final breath = sinceBreath < breathMs ? math.sin(math.pi * sinceBreath / breathMs) : 0.0;
    final idleBob = math.sin(_t / 1000 * 2 * math.pi * 0.25); // ~4 s breathing cycle
    final talkBob = p == Presence.speaking ? 0.4 * f.mouth.open : 0.0;

    return SproutPose(
      mouth: f.mouth,
      blink: blink,
      bob: (0.5 * idleBob + talkBob + breath).clamp(-1.0, 1.0),
      lean: _lean,
      leafPerk: _perk,
      gazeX: _gx,
      gazeY: _gy,
      brow: _brow,
    );
  }

  void _blink() {
    _blinkStart = _t;
    _nextBlinkMs = _t + _blinkGap();
  }

  static double _spring(double value, double target, double dtMs, double tauMs) =>
      value + (target - value) * (1 - math.exp(-math.max(0, dtMs) / tauMs));
}
