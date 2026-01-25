import 'dart:ui' show lerpDouble;

import 'package:flutter/foundation.dart';

/// Mouth shapes. IDs match server/src/sprout/speech/visemes.py.
enum Viseme {
  rest,
  mbp,
  fv,
  th,
  l,
  wq,
  o,
  u,
  e,
  ai,
  etc;

  static Viseme parse(String id) =>
      Viseme.values.firstWhere((v) => v.name == id, orElse: () => Viseme.etc);
}

@immutable
class VisemeKey {
  const VisemeKey(this.t, this.viseme);

  /// Milliseconds from the start of the turn's audio.
  final double t;
  final Viseme viseme;

  @override
  bool operator ==(Object other) => other is VisemeKey && other.t == t && other.viseme == viseme;

  @override
  int get hashCode => Object.hash(t, viseme);

  @override
  String toString() => 'VisemeKey($t, ${viseme.name})';
}

/// The handful of parameters the painter needs to draw a mouth.
@immutable
class MouthShape {
  const MouthShape({
    required this.open,
    required this.width,
    required this.round,
    this.teeth = 0,
    this.tongue = 0,
  });

  /// 0 = lips together, 1 = wide open.
  final double open;

  /// 0 = narrow, 1 = wide (smile-ish).
  final double width;

  /// 0 = relaxed, 1 = fully rounded lips ("oo").
  final double round;

  /// Upper teeth showing (f, v, th).
  final double teeth;

  /// Tongue tip visible (l, th).
  final double tongue;

  static const closed = MouthShape(open: 0, width: 0.45, round: 0);

  static MouthShape lerp(MouthShape a, MouthShape b, double t) => MouthShape(
    open: lerpDouble(a.open, b.open, t)!,
    width: lerpDouble(a.width, b.width, t)!,
    round: lerpDouble(a.round, b.round, t)!,
    teeth: lerpDouble(a.teeth, b.teeth, t)!,
    tongue: lerpDouble(a.tongue, b.tongue, t)!,
  );

  @override
  bool operator ==(Object other) =>
      other is MouthShape &&
      other.open == open &&
      other.width == width &&
      other.round == round &&
      other.teeth == teeth &&
      other.tongue == tongue;

  @override
  int get hashCode => Object.hash(open, width, round, teeth, tongue);

  @override
  String toString() =>
      'MouthShape(open: ${open.toStringAsFixed(2)}, width: ${width.toStringAsFixed(2)}, '
      'round: ${round.toStringAsFixed(2)})';
}

const Map<Viseme, MouthShape> kMouthShapes = {
  Viseme.rest: MouthShape.closed,
  Viseme.mbp: MouthShape(open: 0, width: 0.4, round: 0.1),
  Viseme.fv: MouthShape(open: 0.15, width: 0.55, round: 0, teeth: 1),
  Viseme.th: MouthShape(open: 0.25, width: 0.5, round: 0, teeth: 0.6, tongue: 1),
  Viseme.l: MouthShape(open: 0.4, width: 0.5, round: 0, tongue: 0.8),
  Viseme.wq: MouthShape(open: 0.2, width: 0.15, round: 0.9),
  Viseme.o: MouthShape(open: 0.65, width: 0.3, round: 0.8),
  Viseme.u: MouthShape(open: 0.3, width: 0.1, round: 1),
  Viseme.e: MouthShape(open: 0.35, width: 0.85, round: 0),
  Viseme.ai: MouthShape(open: 0.9, width: 0.6, round: 0.1),
  Viseme.etc: MouthShape(open: 0.3, width: 0.55, round: 0.1, teeth: 0.3),
};
