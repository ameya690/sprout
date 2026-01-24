import 'dart:typed_data';

import 'pcm.dart';

enum VadEvent { start, end }

/// Energy VAD on the mic stream, for instant client-side barge-in.
///
/// The server also detects barge-in (via the STT), but that costs a network
/// round trip plus recognition time. Stopping Sprout's audio locally the
/// moment the child starts talking is what makes interruption feel natural.
///
/// While Sprout is speaking, its own voice leaks into the mic even with echo
/// cancellation, so the threshold is raised by [duringPlaybackBoostDb] and a
/// longer onset is required.
class LocalVad {
  LocalVad({
    this.thresholdDb = -40,
    this.duringPlaybackBoostDb = 10,
    this.startMs = 90,
    this.startMsDuringPlayback = 160,
    this.endMs = 400,
  });

  final double thresholdDb;
  final double duringPlaybackBoostDb;
  final double startMs;
  final double startMsDuringPlayback;
  final double endMs;

  bool inSpeech = false;
  double _voicedMs = 0;
  double _silenceMs = 0;

  VadEvent? process(Uint8List pcm, {bool playbackActive = false}) {
    final samples = int16Samples(pcm);
    final frameMs = samples.length / kSampleRate * 1000;
    final threshold = thresholdDb + (playbackActive ? duringPlaybackBoostDb : 0);
    final voiced = levelDb(samples) > threshold;
    if (!inSpeech) {
      _voicedMs = voiced ? _voicedMs + frameMs : 0;
      if (_voicedMs >= (playbackActive ? startMsDuringPlayback : startMs)) {
        inSpeech = true;
        _silenceMs = 0;
        return VadEvent.start;
      }
    } else {
      _silenceMs = voiced ? 0 : _silenceMs + frameMs;
      if (_silenceMs >= endMs) {
        inSpeech = false;
        _voicedMs = 0;
        return VadEvent.end;
      }
    }
    return null;
  }

  void reset() {
    inSpeech = false;
    _voicedMs = 0;
    _silenceMs = 0;
  }
}
