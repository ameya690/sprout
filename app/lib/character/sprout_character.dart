import 'package:flutter/scheduler.dart';
import 'package:flutter/widgets.dart';

import '../conversation/conversation_controller.dart';
import 'sprout_animator.dart';
import 'sprout_painter.dart';

/// Draws Sprout every frame from a [CharacterSource] (normally the conversation).
class SproutCharacter extends StatefulWidget {
  const SproutCharacter({super.key, required this.source});

  final CharacterSource source;

  @override
  State<SproutCharacter> createState() => _SproutCharacterState();
}

class _SproutCharacterState extends State<SproutCharacter> with SingleTickerProviderStateMixin {
  late final Ticker _ticker;
  final SproutAnimator _animator = SproutAnimator();
  SproutPose _pose = SproutPose.rest;
  Duration _last = Duration.zero;

  @override
  void initState() {
    super.initState();
    _ticker = createTicker(_onTick)..start();
  }

  void _onTick(Duration elapsed) {
    final dtMs = (elapsed - _last).inMicroseconds / 1000.0;
    _last = elapsed;
    setState(() => _pose = _animator.step(widget.source.frame(dtMs), dtMs));
  }

  @override
  void dispose() {
    _ticker.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => Semantics(
    label: 'Sprout, a smiling seedling',
    child: RepaintBoundary(
      child: CustomPaint(painter: SproutPainter(_pose), size: Size.infinite),
    ),
  );
}
