import 'dart:math' as math;
import 'dart:ui' show lerpDouble;

import 'package:flutter/material.dart';

import 'sprout_animator.dart';

/// Sprout: a round seedling with two leaves. Drawn in a 200x240 design space
/// and scaled to fit, so there are no image assets to license or ship.
class SproutPainter extends CustomPainter {
  SproutPainter(this.pose);

  final SproutPose pose;

  static const _body = Color(0xFF7BC67B);
  static const _bodyShade = Color(0xFF5FA85F);
  static const _leaf = Color(0xFF4E9F50);
  static const _leafVein = Color(0xFF3B7F3D);
  static const _stem = Color(0xFF4A8F45);
  static const _pot = Color(0xFFD9825B);
  static const _potRim = Color(0xFFC46F49);
  static const _ink = Color(0xFF2E3A2F);
  static const _cheek = Color(0x66FF8A8A);
  static const _mouthDark = Color(0xFF5A2630);
  static const _tongue = Color(0xFFE77A86);

  @override
  void paint(Canvas canvas, Size size) {
    final scale = math.min(size.width / 200, size.height / 240);
    canvas
      ..save()
      ..translate((size.width - 200 * scale) / 2, (size.height - 240 * scale) / 2)
      ..scale(scale);

    _drawPot(canvas);

    // Everything above the pot leans and breathes together.
    canvas
      ..save()
      ..translate(100, 175)
      ..rotate(pose.lean * 0.06)
      ..translate(-100, -175 + pose.bob * 2.5 - pose.lean * 4);
    _drawLeaves(canvas);
    _drawHead(canvas);
    _drawFace(canvas);
    canvas
      ..restore()
      ..restore();
  }

  void _drawPot(Canvas canvas) {
    final pot = Path()
      ..moveTo(55, 185)
      ..lineTo(145, 185)
      ..lineTo(132, 238)
      ..lineTo(68, 238)
      ..close();
    canvas
      ..drawPath(pot, Paint()..color = _pot)
      ..drawRRect(
        RRect.fromRectAndRadius(const Rect.fromLTWH(48, 176, 104, 16), const Radius.circular(6)),
        Paint()..color = _potRim,
      );
  }

  void _drawLeaves(Canvas canvas) {
    final stem = Paint()
      ..color = _stem
      ..strokeWidth = 5
      ..strokeCap = StrokeCap.round
      ..style = PaintingStyle.stroke;
    final perk = pose.leafPerk;
    canvas.drawLine(const Offset(100, 62), const Offset(100, 36), stem);
    for (final side in const [-1.0, 1.0]) {
      // Droopy leaves hang ~50 degrees lower than perky ones.
      final angle = side * (lerpDouble(1.35, 0.55, perk)!) - math.pi / 2;
      canvas
        ..save()
        ..translate(100, 38)
        ..rotate(angle + math.pi / 2);
      final leaf = Path()
        ..moveTo(0, 0)
        ..quadraticBezierTo(side * 22, -10, side * 46, 0)
        ..quadraticBezierTo(side * 22, 16, 0, 0)
        ..close();
      canvas
        ..drawPath(leaf, Paint()..color = _leaf)
        ..drawLine(
          Offset.zero,
          Offset(side * 38, 1),
          Paint()
            ..color = _leafVein
            ..strokeWidth = 1.5,
        )
        ..restore();
    }
  }

  void _drawHead(Canvas canvas) {
    const head = Rect.fromLTWH(30, 58, 140, 124);
    canvas
      ..drawOval(head, Paint()..color = _body)
      ..drawOval(
        const Rect.fromLTWH(40, 140, 120, 40),
        Paint()..color = _bodyShade.withValues(alpha: 0.35),
      );
  }

  void _drawFace(Canvas canvas) {
    final ink = Paint()..color = _ink;
    final lid = 1 - pose.blink.clamp(0.0, 1.0);
    for (final x in const [76.0, 124.0]) {
      final eye = Rect.fromCenter(center: Offset(x, 112), width: 18, height: 22 * lid + 1.5);
      canvas.drawOval(eye, ink);
      if (lid > 0.4) {
        canvas.drawCircle(
          Offset(x + 3 + pose.gazeX * 4, 108 + pose.gazeY * 4),
          3.2,
          Paint()..color = Colors.white,
        );
      }
      // Brows.
      final browY = 94 - pose.brow * 6;
      canvas.drawLine(
        Offset(x - 8, browY + 1),
        Offset(x + 8, browY - 1),
        Paint()
          ..color = _ink
          ..strokeWidth = 3
          ..strokeCap = StrokeCap.round,
      );
    }
    canvas
      ..drawCircle(const Offset(62, 134), 9, Paint()..color = _cheek)
      ..drawCircle(const Offset(138, 134), 9, Paint()..color = _cheek);
    _drawMouth(canvas);
  }

  void _drawMouth(Canvas canvas) {
    final m = pose.mouth;
    const center = Offset(100, 142);
    final width = 14 + 22 * m.width - 10 * m.round;
    final height = 1.5 + 24 * m.open;
    if (m.open < 0.04) {
      // Closed: a small smile line.
      final smile = Path()
        ..moveTo(center.dx - width / 2, center.dy - 1)
        ..quadraticBezierTo(center.dx, center.dy + 5, center.dx + width / 2, center.dy - 1);
      canvas.drawPath(
        smile,
        Paint()
          ..color = _ink
          ..style = PaintingStyle.stroke
          ..strokeWidth = 3
          ..strokeCap = StrokeCap.round,
      );
      return;
    }
    final rect = Rect.fromCenter(
      center: center.translate(0, height / 4),
      width: width,
      height: height,
    );
    final radius = Radius.elliptical(width / 2, lerpDouble(height / 3, height / 2, m.round)!);
    final mouth = RRect.fromRectAndRadius(rect, radius);
    canvas
      ..save()
      ..clipRRect(mouth)
      ..drawRRect(mouth, Paint()..color = _mouthDark);
    if (m.teeth > 0.05) {
      canvas.drawRect(
        Rect.fromLTWH(rect.left, rect.top, rect.width, 4 * m.teeth + 1),
        Paint()..color = Colors.white,
      );
    }
    final tongueH = height * (0.35 + 0.25 * m.tongue);
    canvas
      ..drawOval(
        Rect.fromCenter(
          center: Offset(center.dx, rect.bottom - tongueH / 4),
          width: width * 0.7,
          height: tongueH,
        ),
        Paint()..color = _tongue,
      )
      ..restore();
  }

  @override
  bool shouldRepaint(SproutPainter oldDelegate) => true; // repainted every frame by the ticker
}
