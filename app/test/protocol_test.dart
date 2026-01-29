import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:sprout/character/viseme.dart';
import 'package:sprout/protocol/messages.dart';

void main() {
  test('parses a speech segment with visemes', () {
    final msg = ServerMessage.parse(
      jsonEncode({
        'type': 'tts.segment',
        'turn': 3,
        'start_ms': 1200.0,
        'duration_ms': 400,
        'text': 'moo',
        'visemes': [
          {'t': 1200, 'v': 'mbp'},
          {'t': 1260.5, 'v': 'u'},
          {'t': 1600, 'v': 'rest'},
        ],
      }),
    );
    expect(msg, isA<SpeechSegment>());
    final seg = msg as SpeechSegment;
    expect(seg.turn, 3);
    expect(seg.visemes, [
      const VisemeKey(1200, Viseme.mbp),
      const VisemeKey(1260.5, Viseme.u),
      const VisemeKey(1600, Viseme.rest),
    ]);
  });

  test('parses every server message type the server sends', () {
    final samples = <Map<String, Object?>>[
      {
        'type': 'session.ready',
        'session_id': 's',
        'child_name': null,
        'sample_rate': 16000,
        'mouth_sync': 'tuned',
        'v': 1,
      },
      {'type': 'state', 'state': 'thinking', 'turn': 1},
      {'type': 'transcript', 'text': 'hi', 'final': false},
      {'type': 'agent.text', 'turn': 1, 'text': 'Hello!'},
      {'type': 'tts.end', 'turn': 1, 'total_ms': 900.5},
      {'type': 'turn.interrupted', 'turn': 1, 'heard_text': 'Hel', 'source': 'server'},
      {
        'type': 'lesson.update',
        'lesson_id': 'a',
        'title': 'A',
        'step': 0,
        'total_steps': 4,
        'status': 'started',
      },
      {
        'type': 'metrics.turn',
        'turn': 1,
        'marks': {'eou': 0, 'e2e': 512.3},
      },
      {'type': 'error', 'code': 'x', 'message': 'y'},
    ];
    for (final s in samples) {
      expect(
        ServerMessage.parse(jsonEncode(s)),
        isNot(isA<UnknownMessage>()),
        reason: '${s['type']}',
      );
    }
    expect(ServerMessage.parse('{"type": "future.thing"}'), isA<UnknownMessage>());
  });

  test('splits the turn header off audio frames', () {
    final frame = Uint8List.fromList([7, 0, 0, 0, 1, 2, 3, 4]);
    final audio = AudioFrame.parse(frame);
    expect(audio.turn, 7);
    expect(audio.pcm, [1, 2, 3, 4]);
    expect(() => AudioFrame.parse(Uint8List(2)), throwsFormatException);
  });

  test('client messages match the server schema', () {
    expect(ClientMessages.interrupt(2, 830.5), {
      'type': 'interrupt',
      'turn': 2,
      'played_ms': 830.5,
    });
    final start = ClientMessages.sessionStart(token: 't', childId: 'kid', mouthSync: 'baseline');
    expect(start['type'], 'session.start');
    expect(start['v'], protocolVersion);
  });
}
