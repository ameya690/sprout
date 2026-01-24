import 'dart:async';
import 'dart:collection';
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:flutter_pcm_sound/flutter_pcm_sound.dart';

import 'pcm.dart';
import 'playback_clock.dart';

abstract interface class AudioSink {
  /// Prepare for a new reply: drop anything queued and restart the clock.
  Future<void> beginTurn();

  void enqueue(Uint8List pcm);

  /// The server finished sending this turn's audio; [drained] fires once it has played.
  void markEnd();

  /// Silence now (barge-in). Returns how much of the turn was played.
  Future<double> stop();

  double get playedMs;
  bool get isPlaying;

  /// Fires once per turn when the first audio is handed to the device, with the
  /// estimated delay from the first frame arriving to it being heard.
  Stream<double> get started;

  /// Fires when a turn's audio has fully played.
  Stream<void> get drained;

  Future<void> dispose();
}

/// Streaming PCM playback via flutter_pcm_sound (pull model).
///
/// The plugin calls back when its native buffer runs low; we answer with the
/// next [feedMs] of audio from our own queue. Keeping the native buffer small
/// (~[thresholdMs] + [feedMs]) is deliberate: it bounds how much audio is
/// "in flight" and so how stale the playback clock can be, and on barge-in the
/// plugin is released so nothing already handed over keeps playing.
class PcmPlayer implements AudioSink {
  PcmPlayer({this.feedMs = 40, this.thresholdMs = 60, this.outputLatencyMs = 30});

  final int feedMs;
  final int thresholdMs;

  /// Device output latency estimate (DAC + mixer). The plugin doesn't expose
  /// it; 20-40 ms is typical on recent phones.
  final double outputLatencyMs;

  final PlaybackClock clock = PlaybackClock(sampleRate: kSampleRate);
  final Queue<Uint8List> _queue = Queue<Uint8List>();
  final Stopwatch _sw = Stopwatch()..start();
  final StreamController<double> _started = StreamController<double>.broadcast();
  final StreamController<void> _drained = StreamController<void>.broadcast();

  bool _ready = false;
  bool _playing = false;
  bool _ended = false;
  bool _nativeEmpty = true;
  double? _firstFrameAt;
  bool _startReported = false;

  double get _now => _sw.elapsedMicroseconds / 1000.0;

  @override
  Stream<double> get started => _started.stream;

  @override
  Stream<void> get drained => _drained.stream;

  @override
  bool get isPlaying => _playing;

  @override
  double get playedMs => math.max(0, clock.playedMs(_now) - outputLatencyMs);

  Future<void> _ensureReady() async {
    if (_ready) return;
    await FlutterPcmSound.setLogLevel(LogLevel.error);
    await FlutterPcmSound.setup(
      sampleRate: kSampleRate,
      channelCount: 1,
      // Must match the recorder's session, or iOS mutes the mic while we play.
      iosAudioCategory: IosAudioCategory.playAndRecord,
    );
    await FlutterPcmSound.setFeedThreshold(kSampleRate * thresholdMs ~/ 1000);
    FlutterPcmSound.setFeedCallback(_onFeed);
    _ready = true;
  }

  @override
  Future<void> beginTurn() async {
    if (_playing) await stop();
    await _ensureReady();
    _queue.clear();
    clock.reset();
    _ended = false;
    _nativeEmpty = true;
    _firstFrameAt = null;
    _startReported = false;
  }

  @override
  void enqueue(Uint8List pcm) {
    if (!_ready) return;
    _firstFrameAt ??= _now;
    _queue.add(pcm);
    if (!_playing) {
      _playing = true;
      FlutterPcmSound.start();
    }
  }

  @override
  void markEnd() {
    _ended = true;
    if (_playing && _queue.isEmpty && _nativeEmpty) _finish();
  }

  void _onFeed(int remainingFrames) {
    clock.report(remainingFrames, _now);
    _nativeEmpty = remainingFrames == 0;
    if (_queue.isEmpty) {
      if (remainingFrames == 0 && _playing && _ended) _finish();
      return;
    }
    final want = kSampleRate * feedMs ~/ 1000 * 2;
    final builder = BytesBuilder(copy: false);
    while (_queue.isNotEmpty && builder.length < want) {
      final head = _queue.removeFirst();
      final take = math.min(head.length, want - builder.length);
      builder.add(Uint8List.sublistView(head, 0, take));
      if (take < head.length) _queue.addFirst(Uint8List.sublistView(head, take));
    }
    final bytes = builder.takeBytes();
    clock.fed(bytes.length ~/ 2);
    _nativeEmpty = false;
    unawaited(FlutterPcmSound.feed(PcmArrayInt16(bytes: ByteData.sublistView(bytes))));
    final first = _firstFrameAt;
    if (!_startReported && first != null) {
      _startReported = true;
      _started.add(_now - first + outputLatencyMs);
    }
  }

  void _finish() {
    _playing = false;
    _drained.add(null);
  }

  @override
  Future<double> stop() async {
    final played = playedMs;
    _queue.clear();
    _playing = false;
    if (_ready) {
      // No flush in the plugin API: releasing drops whatever is queued natively.
      _ready = false;
      await FlutterPcmSound.release();
    }
    return played;
  }

  @override
  Future<void> dispose() async {
    await stop();
    await _started.close();
    await _drained.close();
  }
}
