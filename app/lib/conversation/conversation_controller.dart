import 'dart:async';

import 'package:flutter/foundation.dart';

import '../audio/local_vad.dart';
import '../audio/mic.dart';
import '../audio/pcm.dart';
import '../audio/player.dart';
import '../character/mouth_driver.dart';
import '../character/viseme.dart';
import '../net/session_client.dart';
import '../protocol/messages.dart';
import 'presence.dart';

enum MouthSync { tuned, baseline }

enum SessionStatus { idle, connecting, live, ended, failed }

class ConversationConfig {
  const ConversationConfig({
    required this.url,
    required this.token,
    required this.childId,
    required this.mouthSync,
  });

  final Uri url;
  final String token;
  final String childId;
  final MouthSync mouthSync;
}

/// One frame of input for the character painter.
class CharacterFrame {
  const CharacterFrame(this.mouth, this.presence, {required this.pausing});
  final MouthShape mouth;
  final Presence presence;
  final bool pausing;
}

abstract interface class CharacterSource {
  CharacterFrame frame(double dtMs);
}

/// Runs one conversation: mic -> socket, socket -> speaker, and everything the
/// character needs to look alive in between.
class ConversationController extends ChangeNotifier implements CharacterSource {
  ConversationController({
    required this.config,
    required this.transport,
    required this.mic,
    required this.sink,
    LocalVad? vad,
    double Function()? clock,
  }) : _vad = vad ?? LocalVad(),
       _clock = clock ?? _stopwatchClock(),
       driver = config.mouthSync == MouthSync.tuned ? VisemeMouthDriver() : AmplitudeMouthDriver(),
       presence = PresenceMachine(tuned: config.mouthSync == MouthSync.tuned);

  final ConversationConfig config;
  final SessionTransport transport;
  final MicSource mic;
  final AudioSink sink;
  final MouthDriver driver;
  final PresenceMachine presence;
  final LocalVad _vad;
  final double Function() _clock;

  SessionStatus status = SessionStatus.idle;
  String? sessionId;
  String? childName;
  String? caption; // what Sprout is saying this turn
  String? heard; // live transcript of the child
  LessonUpdate? lesson;
  Map<String, double>? lastMetrics;
  String? error;

  int _turn = 0;
  Future<void> _audioChain = Future<void>.value();
  final List<StreamSubscription<Object?>> _subs = [];
  Timer? _progressTimer;

  int get turn => _turn;

  static double Function() _stopwatchClock() {
    final sw = Stopwatch()..start();
    return () => sw.elapsedMicroseconds / 1000.0;
  }

  // ------------------------------------------------------------------ lifecycle

  Future<void> start() async {
    status = SessionStatus.connecting;
    error = null;
    notifyListeners();
    try {
      await transport.connect();
    } on Exception catch (e) {
      return _fail('Could not reach Sprout ($e)');
    }
    _subs
      ..add(transport.messages.listen(_onMessage))
      ..add(transport.audio.listen(_onAudio))
      ..add(
        sink.started.listen(
          (delay) => transport.send(ClientMessages.playbackStarted(_turn, delay)),
        ),
      )
      ..add(sink.drained.listen((_) => _onPlaybackDone()));
    unawaited(transport.closed.then(_onClosed));
    transport.send(
      ClientMessages.sessionStart(
        token: config.token,
        childId: config.childId,
        mouthSync: config.mouthSync.name,
        client: {'platform': defaultTargetPlatform.name},
      ),
    );
    if (!await mic.start()) {
      await stop();
      return _fail('Sprout needs the microphone to hear you.');
    }
    _subs.add(mic.chunks.listen(_onMic));
    _progressTimer = Timer.periodic(const Duration(milliseconds: 250), (_) {
      if (sink.isPlaying) transport.send(ClientMessages.playbackProgress(_turn, sink.playedMs));
    });
  }

  Future<void> stop() async {
    if (status == SessionStatus.live) transport.send(ClientMessages.sessionEnd());
    await _shutdown();
  }

  Future<bool> rate(int score) async {
    final id = sessionId;
    if (id == null) return false;
    return postRating(sessionUrl: config.url, token: config.token, sessionId: id, score: score);
  }

  Future<void> _shutdown() async {
    _progressTimer?.cancel();
    _progressTimer = null;
    await mic.stop();
    await sink.stop();
    await transport.close();
    presence.disconnected(_clock());
    if (status != SessionStatus.failed) status = SessionStatus.ended;
    notifyListeners();
  }

  Future<void> _onClosed(int? code) async {
    if (status == SessionStatus.ended || status == SessionStatus.failed) return;
    if (code == 4401) error = 'The app token was rejected by the server.';
    await _shutdown();
  }

  void _fail(String message) {
    error = message;
    status = SessionStatus.failed;
    notifyListeners();
  }

  @override
  void dispose() {
    for (final s in _subs) {
      unawaited(s.cancel());
    }
    _progressTimer?.cancel();
    super.dispose();
  }

  // ------------------------------------------------------------------ server -> app

  void _onMessage(ServerMessage msg) {
    final now = _clock();
    switch (msg) {
      case SessionReady(:final sessionId, :final childName):
        this.sessionId = sessionId;
        this.childName = childName;
        status = SessionStatus.live;
        presence.connected(now);
      case StateChanged(:final state, :final turn):
        if (state == 'thinking' && turn > _turn) _beginTurn(turn);
        presence.serverState(state, now);
      case Transcript(:final text, :final isFinal):
        heard = text;
        if (isFinal) caption = null;
      case AgentText(:final turn, :final text):
        if (turn == _turn) caption = caption == null ? text : '$caption $text';
      case SpeechSegment(:final turn, :final visemes):
        final d = driver;
        if (turn == _turn && d is VisemeMouthDriver) d.timeline.addAll(visemes);
      case SpeechEnd(:final turn):
        if (turn == _turn) _audioChain = _audioChain.then((_) => sink.markEnd());
      case TurnInterrupted(:final turn, :final source):
        // A client-side barge-in already silenced playback; this is the server's.
        if (turn == _turn && source == 'server') unawaited(_silence(now));
      case final LessonUpdate update:
        lesson = update;
      case TurnMetrics(:final marks):
        lastMetrics = marks;
      case ServerError(:final message):
        error = message;
      case UnknownMessage():
        break;
    }
    notifyListeners();
  }

  void _beginTurn(int turn) {
    _turn = turn;
    caption = null;
    driver.reset();
    _audioChain = _audioChain.then((_) => sink.beginTurn());
  }

  void _onAudio(AudioFrame frame) {
    if (frame.turn < _turn) return; // stale: from a turn we already cut off
    if (frame.turn > _turn) _beginTurn(frame.turn);
    final d = driver;
    if (d is AmplitudeMouthDriver) d.levels.addAll(windowLevels(int16Samples(frame.pcm)));
    _audioChain = _audioChain.then((_) => sink.enqueue(frame.pcm));
  }

  void _onPlaybackDone() {
    transport.send(ClientMessages.playbackDone(_turn));
    presence.playbackFinished(_clock());
    notifyListeners();
  }

  // ------------------------------------------------------------------ mic -> server

  void _onMic(Uint8List pcm) {
    transport.sendAudio(pcm); // full duplex: the mic stays open while Sprout talks
    final playing = sink.isPlaying;
    final now = _clock();
    switch (_vad.process(pcm, playbackActive: playing)) {
      case VadEvent.start:
        presence.childVoice(true, now);
        if (playing) unawaited(_bargeIn(now));
        notifyListeners();
      case VadEvent.end:
        presence.childVoice(false, now);
        notifyListeners();
      case null:
        break;
    }
  }

  Future<void> _bargeIn(double now) async {
    final played = await _silence(now);
    transport.send(ClientMessages.interrupt(_turn, played));
  }

  Future<double> _silence(double now) async {
    presence.interrupted(now);
    driver.reset(); // shut the mouth now, don't ease out of a word nobody hears
    final played = await sink.stop();
    notifyListeners();
    return played;
  }

  // ------------------------------------------------------------------ character

  @override
  CharacterFrame frame(double dtMs) {
    final played = sink.isPlaying ? sink.playedMs : -1e9;
    final mouth = driver.update(played, dtMs);
    return CharacterFrame(
      mouth,
      presence.tick(_clock()),
      pausing: sink.isPlaying && driver.isPausing(played),
    );
  }
}
