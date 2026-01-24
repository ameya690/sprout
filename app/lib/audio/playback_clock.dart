import 'dart:math' as math;

/// How much of the fed audio has actually been played, in milliseconds.
///
/// The player reports, at each feed callback, how many frames are still
/// queued natively; played = fed - remaining at that instant. Between
/// callbacks (every ~40-80 ms) we extrapolate in real time, never past what
/// was fed. The mouth is drawn against this clock, not against when audio
/// arrived over the network, which is what keeps it in sync under jitter.
class PlaybackClock {
  PlaybackClock({this.sampleRate = 16000});

  final int sampleRate;
  int _fed = 0;
  int _playedAtReport = 0;
  double? _reportAtMs;
  bool _running = false;

  int get framesFed => _fed;

  void reset() {
    _fed = 0;
    _playedAtReport = 0;
    _reportAtMs = null;
    _running = false;
  }

  void fed(int frames) => _fed += frames;

  void report(int remainingFrames, double nowMs) {
    _playedAtReport = math.max(_playedAtReport, _fed - remainingFrames);
    _reportAtMs = nowMs;
    _running = remainingFrames > 0;
  }

  /// Played position at [nowMs] (same time base as [report]).
  double playedMs(double nowMs) {
    var frames = _playedAtReport.toDouble();
    final at = _reportAtMs;
    if (_running && at != null) {
      frames += (nowMs - at) * sampleRate / 1000;
    }
    return math.min(frames, _fed.toDouble()) / sampleRate * 1000;
  }
}
