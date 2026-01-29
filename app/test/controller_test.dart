import 'dart:async';
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:sprout/audio/mic.dart';
import 'package:sprout/audio/player.dart';
import 'package:sprout/character/mouth_driver.dart';
import 'package:sprout/character/viseme.dart';
import 'package:sprout/conversation/conversation_controller.dart';
import 'package:sprout/conversation/presence.dart';
import 'package:sprout/net/session_client.dart';
import 'package:sprout/protocol/messages.dart';
import 'package:sprout/ui/talk_screen.dart';

class FakeTransport implements SessionTransport {
  final messagesCtrl = StreamController<ServerMessage>.broadcast(sync: true);
  final audioCtrl = StreamController<AudioFrame>.broadcast(sync: true);
  final closer = Completer<int?>();
  final sent = <Map<String, Object?>>[];
  int audioBytesSent = 0;

  @override
  Future<void> connect() async {}
  @override
  Stream<ServerMessage> get messages => messagesCtrl.stream;
  @override
  Stream<AudioFrame> get audio => audioCtrl.stream;
  @override
  Future<int?> get closed => closer.future;
  @override
  void send(Map<String, Object?> message) => sent.add(message);
  @override
  void sendAudio(Uint8List pcm) => audioBytesSent += pcm.length;
  @override
  Future<void> close() async {}

  List<String> get sentTypes => [for (final m in sent) m['type']! as String];
}

class FakeMic implements MicSource {
  FakeMic({this.permitted = true});
  final bool permitted;
  final ctrl = StreamController<Uint8List>.broadcast(sync: true);
  @override
  Future<bool> start() async => permitted;
  @override
  Stream<Uint8List> get chunks => ctrl.stream;
  @override
  Future<void> stop() async {}
  @override
  Future<void> dispose() async {}
}

class FakeSink implements AudioSink {
  final queued = <Uint8List>[];
  final startedCtrl = StreamController<double>.broadcast(sync: true);
  final drainedCtrl = StreamController<void>.broadcast(sync: true);
  bool playing = false;
  bool ended = false;
  double position = 0;
  int turnsBegun = 0;

  @override
  Future<void> beginTurn() async {
    turnsBegun++;
    queued.clear();
    ended = false;
  }

  @override
  void enqueue(Uint8List pcm) {
    queued.add(pcm);
    playing = true;
  }

  @override
  void markEnd() => ended = true;
  @override
  Future<double> stop() async {
    playing = false;
    return position;
  }

  @override
  double get playedMs => position;
  @override
  bool get isPlaying => playing;
  @override
  Stream<double> get started => startedCtrl.stream;
  @override
  Stream<void> get drained => drainedCtrl.stream;
  @override
  Future<void> dispose() async {}
}

Uint8List frame(int turn, int bytes) {
  final out = Uint8List(4 + bytes);
  ByteData.sublistView(out).setUint32(0, turn, Endian.little);
  return out;
}

Uint8List loud(double ms) {
  final n = (16000 * ms / 1000).round();
  final s = Int16List(n);
  for (var i = 0; i < n; i++) {
    s[i] = (0.3 * 32767 * math.sin(2 * math.pi * 300 * i / 16000)).round();
  }
  return s.buffer.asUint8List();
}

void main() {
  late FakeTransport transport;
  late FakeMic mic;
  late FakeSink sink;
  late double now;

  ConversationController make({MouthSync sync = MouthSync.tuned, bool permitted = true}) {
    transport = FakeTransport();
    mic = FakeMic(permitted: permitted);
    sink = FakeSink();
    now = 0;
    return ConversationController(
      config: ConversationConfig(
        url: Uri.parse('ws://localhost:8000/v1/session'),
        token: 't',
        childId: 'kid',
        mouthSync: sync,
      ),
      transport: transport,
      mic: mic,
      sink: sink,
      clock: () => now,
    );
  }

  Future<void> settle() => Future<void>.delayed(Duration.zero);

  test('starts a session and streams mic audio', () async {
    final c = make();
    await c.start();
    expect(transport.sent.first['type'], 'session.start');
    expect(transport.sent.first['mouth_sync'], 'tuned');
    transport.messagesCtrl.add(
      const SessionReady(sessionId: 's1', childName: 'Maya', sampleRate: 16000, mouthSync: 'tuned'),
    );
    expect(c.status, SessionStatus.live);
    expect(c.childName, 'Maya');
    mic.ctrl.add(Uint8List(640));
    expect(transport.audioBytesSent, 640);
    await c.stop();
    expect(transport.sentTypes.last, 'session.end');
  });

  test('fails cleanly without mic permission', () async {
    final c = make(permitted: false);
    await c.start();
    expect(c.status, SessionStatus.failed);
    expect(c.error, contains('microphone'));
  });

  test('routes a turn: visemes to the driver, audio to the speaker, done back to server', () async {
    final c = make();
    await c.start();
    transport.messagesCtrl
      ..add(
        const SessionReady(sessionId: 's', childName: null, sampleRate: 16000, mouthSync: 'tuned'),
      )
      ..add(const StateChanged('thinking', 1))
      ..add(
        const SpeechSegment(
          turn: 1,
          startMs: 0,
          durationMs: 300,
          text: 'hi',
          visemes: [VisemeKey(0, Viseme.e), VisemeKey(300, Viseme.rest)],
        ),
      );
    transport.audioCtrl.add(AudioFrame.parse(frame(1, 9600)));
    transport.messagesCtrl.add(const SpeechEnd(1, 300));
    await settle();
    expect(sink.turnsBegun, 1);
    expect(sink.queued.single.length, 9600);
    expect(sink.ended, isTrue);
    expect((c.driver as VisemeMouthDriver).timeline.at(10), Viseme.e);

    sink.startedCtrl.add(42);
    sink.drainedCtrl.add(null);
    expect(transport.sent.where((m) => m['type'] == 'playback.started').single['delay_ms'], 42);
    expect(transport.sentTypes, contains('playback.done'));
  });

  test('drops audio from a turn that was already superseded', () async {
    make();
    final c = make();
    await c.start();
    transport.messagesCtrl.add(const StateChanged('thinking', 2));
    transport.audioCtrl.add(AudioFrame.parse(frame(1, 100)));
    await settle();
    expect(sink.queued, isEmpty);
    expect(c.turn, 2);
  });

  test('child talking over Sprout stops playback and reports what was heard', () async {
    final c = make();
    await c.start();
    transport.messagesCtrl
      ..add(
        const SessionReady(sessionId: 's', childName: null, sampleRate: 16000, mouthSync: 'tuned'),
      )
      ..add(const StateChanged('thinking', 1))
      ..add(const StateChanged('speaking', 1));
    transport.audioCtrl.add(AudioFrame.parse(frame(1, 32000)));
    await settle();
    sink.position = 730;
    final pcm = loud(300);
    for (var i = 0; i < pcm.length; i += 640) {
      mic.ctrl.add(Uint8List.sublistView(pcm, i, i + 640));
    }
    await settle();
    expect(sink.playing, isFalse);
    final interrupt = transport.sent.singleWhere((m) => m['type'] == 'interrupt');
    expect(interrupt['turn'], 1);
    expect(interrupt['played_ms'], 730);
    expect(c.presence.presence, Presence.interrupted);
  });

  test('baseline arm uses loudness, not visemes', () async {
    final c = make(sync: MouthSync.baseline);
    await c.start();
    expect(c.driver, isA<AmplitudeMouthDriver>());
    expect(transport.sent.first['mouth_sync'], 'baseline');
  });

  testWidgets('talk screen renders and the character animates', (tester) async {
    late ConversationController c;
    await tester.pumpWidget(
      MaterialApp(
        home: TalkScreen(
          createController: () {
            c = make();
            return c;
          },
        ),
      ),
    );
    expect(find.text('Tap to talk to Sprout'), findsOneWidget);
    expect(find.bySemanticsLabel('Sprout, a smiling seedling'), findsOneWidget);
    await tester.tap(find.byTooltip('Start talking'));
    await tester.pump();
    transport.messagesCtrl.add(
      const SessionReady(sessionId: 's', childName: 'Maya', sampleRate: 16000, mouthSync: 'tuned'),
    );
    await tester.pump(const Duration(milliseconds: 100));
    expect(find.text('Sprout is listening to Maya'), findsOneWidget);
    expect(c.status, SessionStatus.live);
    await tester.tap(find.byTooltip('Stop talking'));
    await tester.pump(const Duration(milliseconds: 100));
    await tester.pumpWidget(const SizedBox()); // dispose the ticker
  });
}
