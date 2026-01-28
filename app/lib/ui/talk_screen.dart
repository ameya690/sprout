import 'dart:async';

import 'package:flutter/material.dart';

import '../audio/mic.dart';
import '../audio/player.dart';
import '../character/sprout_character.dart';
import '../config.dart';
import '../conversation/conversation_controller.dart';
import '../conversation/presence.dart';
import '../net/session_client.dart';
import 'rating_sheet.dart';

typedef ControllerFactory = ConversationController Function();

ConversationController _defaultController() {
  final config = AppConfig.conversation();
  return ConversationController(
    config: config,
    transport: WebSocketSession(config.url),
    mic: RecordMic(),
    sink: PcmPlayer(),
  );
}

class TalkScreen extends StatefulWidget {
  const TalkScreen({super.key, this.createController = _defaultController});

  final ControllerFactory createController;

  @override
  State<TalkScreen> createState() => _TalkScreenState();
}

class _TalkScreenState extends State<TalkScreen> {
  late ConversationController _c = widget.createController();
  bool _ratingShown = false;

  @override
  void initState() {
    super.initState();
    _c.addListener(_onChange);
  }

  void _onChange() {
    if (_c.status == SessionStatus.ended && !_ratingShown && _c.sessionId != null) {
      _ratingShown = true;
      unawaited(_askForRating());
    }
  }

  Future<void> _askForRating() async {
    final score = await showRatingSheet(context);
    if (score != null) await _c.rate(score);
  }

  Future<void> _toggle() async {
    switch (_c.status) {
      case SessionStatus.live || SessionStatus.connecting:
        await _c.stop();
      case SessionStatus.idle:
        await _c.start();
      case SessionStatus.ended || SessionStatus.failed:
        _c
          ..removeListener(_onChange)
          ..dispose();
        setState(() {
          _c = widget.createController()..addListener(_onChange);
          _ratingShown = false;
        });
        await _c.start();
    }
  }

  @override
  void dispose() {
    _c
      ..removeListener(_onChange)
      ..dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Scaffold(
      body: DecoratedBox(
        decoration: const BoxDecoration(
          gradient: LinearGradient(
            begin: Alignment.topCenter,
            end: Alignment.bottomCenter,
            colors: [Color(0xFFEAF7FF), Color(0xFFFFF8E7)],
          ),
        ),
        child: SafeArea(
          child: ListenableBuilder(
            listenable: _c,
            builder: (context, _) => Column(
              children: [
                const SizedBox(height: 12),
                _LessonChip(controller: _c),
                Expanded(
                  child: Padding(
                    padding: const EdgeInsets.all(24),
                    child: SproutCharacter(source: _c),
                  ),
                ),
                _Caption(controller: _c),
                if (AppConfig.debugOverlay) _DebugLine(controller: _c),
                const SizedBox(height: 16),
                _TalkButton(status: _c.status, onPressed: _toggle),
                const SizedBox(height: 12),
                Text(_statusText(), style: theme.textTheme.bodyMedium),
                const SizedBox(height: 20),
              ],
            ),
          ),
        ),
      ),
    );
  }

  String _statusText() {
    if (_c.error case final error?) return error;
    return switch (_c.status) {
      SessionStatus.idle => 'Tap to talk to Sprout',
      SessionStatus.connecting => 'Waking Sprout up…',
      SessionStatus.live => switch (_c.presence.presence) {
        Presence.thinking => 'Sprout is thinking…',
        Presence.speaking => 'Sprout is talking. You can jump in any time!',
        _ =>
          _c.childName == null ? 'Sprout is listening' : 'Sprout is listening to ${_c.childName}',
      },
      SessionStatus.ended => 'Bye for now! Tap to talk again.',
      SessionStatus.failed => 'Something went wrong. Tap to try again.',
    };
  }
}

class _TalkButton extends StatelessWidget {
  const _TalkButton({required this.status, required this.onPressed});

  final SessionStatus status;
  final VoidCallback onPressed;

  @override
  Widget build(BuildContext context) {
    final live = status == SessionStatus.live || status == SessionStatus.connecting;
    return SizedBox.square(
      dimension: 84,
      child: FloatingActionButton.large(
        onPressed: onPressed,
        tooltip: live ? 'Stop talking' : 'Start talking',
        backgroundColor: live ? const Color(0xFFFF8A65) : const Color(0xFF66BB6A),
        child: Icon(live ? Icons.stop_rounded : Icons.mic_rounded, size: 40, color: Colors.white),
      ),
    );
  }
}

class _Caption extends StatelessWidget {
  const _Caption({required this.controller});

  final ConversationController controller;

  @override
  Widget build(BuildContext context) {
    final speaking = controller.presence.presence == Presence.speaking;
    final text = speaking ? controller.caption : controller.heard;
    return AnimatedOpacity(
      opacity: text == null ? 0 : 1,
      duration: const Duration(milliseconds: 200),
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 28),
        child: Text(
          text ?? '',
          textAlign: TextAlign.center,
          maxLines: 3,
          overflow: TextOverflow.ellipsis,
          style: Theme.of(context).textTheme.titleLarge?.copyWith(
            color: speaking ? const Color(0xFF2E5D32) : const Color(0xFF555555),
          ),
        ),
      ),
    );
  }
}

class _LessonChip extends StatelessWidget {
  const _LessonChip({required this.controller});

  final ConversationController controller;

  @override
  Widget build(BuildContext context) {
    final lesson = controller.lesson;
    if (lesson == null) return const SizedBox(height: 32);
    final done = lesson.status == 'completed';
    return Chip(
      avatar: Icon(done ? Icons.emoji_events_rounded : Icons.menu_book_rounded, size: 18),
      label: Text(
        done
            ? '${lesson.title}: finished!'
            : '${lesson.title}  ${lesson.step}/${lesson.totalSteps}',
      ),
    );
  }
}

class _DebugLine extends StatelessWidget {
  const _DebugLine({required this.controller});

  final ConversationController controller;

  @override
  Widget build(BuildContext context) {
    final m = controller.lastMetrics;
    if (m == null) return const SizedBox.shrink();
    String f(String k) => m[k]?.toStringAsFixed(0) ?? '–';
    return Padding(
      padding: const EdgeInsets.only(top: 8),
      child: Text(
        'turn ${controller.turn} · ${controller.config.mouthSync.name} · '
        'llm ${f('llm_first_token')} · tts ${f('tts_first_audio')} · e2e ${f('e2e')} ms',
        style: const TextStyle(fontFamily: 'monospace', fontSize: 12),
      ),
    );
  }
}
