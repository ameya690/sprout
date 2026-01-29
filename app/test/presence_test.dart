import 'dart:math' as math;
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:sprout/audio/local_vad.dart';
import 'package:sprout/conversation/presence.dart';

Uint8List tone(double ms, {double amplitude = 0.3}) {
  final n = (16000 * ms / 1000).round();
  final s = Int16List(n);
  for (var i = 0; i < n; i++) {
    s[i] = (amplitude * 32767 * math.sin(2 * math.pi * 300 * i / 16000)).round();
  }
  return s.buffer.asUint8List();
}

Uint8List silence(double ms) => Uint8List((16000 * ms / 1000).round() * 2);

List<VadEvent> feed(LocalVad vad, Uint8List pcm, {bool playing = false}) => [
  for (var i = 0; i < pcm.length; i += 640)
    ?vad.process(
      Uint8List.sublistView(pcm, i, math.min(i + 640, pcm.length)),
      playbackActive: playing,
    ),
];

void main() {
  group('PresenceMachine (tuned)', () {
    late PresenceMachine m;
    setUp(() => m = PresenceMachine(tuned: true)..connected(0));

    test('fast replies skip the thinking face', () {
      m.serverState('thinking', 0);
      expect(m.tick(200), Presence.listening);
      m.serverState('speaking', 250);
      expect(m.tick(260), Presence.speaking);
    });

    test('slow replies show thinking after the delay', () {
      m.serverState('thinking', 0);
      expect(m.tick(299), Presence.listening);
      expect(m.tick(300), Presence.thinking);
    });

    test('settles before handing the turn back', () {
      m.serverState('speaking', 0);
      m.playbackFinished(1000);
      expect(m.tick(1100), Presence.settling);
      expect(m.tick(1350), Presence.listening);
    });

    test('leans in while the child talks, without twitching between words', () {
      m.childVoice(true, 0);
      expect(m.tick(10), Presence.attentive);
      m.childVoice(false, 500);
      expect(m.tick(900), Presence.attentive); // short gap between words
      m.childVoice(true, 950);
      m.childVoice(false, 1500);
      expect(m.tick(2100), Presence.listening);
    });

    test('an interruption reacts, then attends to the child', () {
      m.serverState('speaking', 0);
      m.childVoice(true, 400);
      m.interrupted(400);
      expect(m.tick(500), Presence.interrupted);
      expect(m.tick(900), Presence.attentive);
    });
  });

  test('baseline maps server state straight through', () {
    final m = PresenceMachine(tuned: false)..connected(0);
    m.serverState('thinking', 0);
    expect(m.tick(1), Presence.thinking);
    m.serverState('speaking', 2);
    m.playbackFinished(3);
    expect(m.tick(4), Presence.listening);
    m.childVoice(true, 5);
    expect(m.tick(6), Presence.listening);
  });

  group('LocalVad', () {
    test('detects speech start and end', () {
      expect(
        feed(LocalVad(), Uint8List.fromList([...silence(200), ...tone(300), ...silence(500)])),
        [VadEvent.start, VadEvent.end],
      );
    });

    test('needs more onset and level while Sprout is playing (echo)', () {
      final quiet = tone(300, amplitude: 0.02); // about -37 dBFS: echo-level
      expect(feed(LocalVad(), quiet), [VadEvent.start]);
      expect(feed(LocalVad(), quiet, playing: true), isEmpty);
      expect(feed(LocalVad(), tone(120), playing: true), isEmpty); // too short
      expect(feed(LocalVad(), tone(300), playing: true), [VadEvent.start]);
    });
  });
}
