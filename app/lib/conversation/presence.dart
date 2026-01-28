/// What Sprout's body language should show, derived from conversation events.
enum Presence {
  /// Not connected.
  idle,

  /// Waiting for the child, ears open.
  listening,

  /// The child is talking right now: lean in.
  attentive,

  /// The child finished; Sprout is "thinking".
  thinking,

  /// Sprout is talking.
  speaking,

  /// Just finished talking: mouth closes, a beat before the hand-off.
  settling,

  /// Cut off by the child: a quick "oh!" before listening.
  interrupted,
}

/// Turns raw events into presence states, with the timing that made pauses
/// read as intentional in testing. All inputs carry a monotonic timestamp in
/// milliseconds so the machine is deterministic and testable.
///
/// Tuned behaviour (vs. [tuned] = false, the baseline, which maps server
/// state straight to presence):
/// * "thinking" only shows if the reply takes longer than [thinkingDelayMs].
///   Fast replies go straight from listening to speaking; a thinking face that
///   flashes for 200 ms looks like a glitch.
/// * After speaking, [settleMs] of "settling" before "listening": the mouth
///   closes and the eyes come back to the child, like a person yielding the turn.
/// * "attentive" holds for [attentiveHoldMs] after the child's voice stops,
///   so Sprout doesn't twitch between words.
/// * An interruption shows [interruptedMs] of "interrupted" then "attentive"
///   (the child is talking), never "listening" straight away.
class PresenceMachine {
  PresenceMachine({
    required this.tuned,
    this.thinkingDelayMs = 300,
    this.settleMs = 350,
    this.attentiveHoldMs = 600,
    this.interruptedMs = 450,
  });

  final bool tuned;
  final double thinkingDelayMs;
  final double settleMs;
  final double attentiveHoldMs;
  final double interruptedMs;

  Presence _presence = Presence.idle;
  Presence get presence => _presence;

  double? _thinkingSince;
  double? _settleUntil;
  double? _interruptedUntil;
  double? _voiceEndedAt;
  bool _childVoice = false;

  void connected(double now) => _set(Presence.listening);

  void disconnected(double now) {
    _clearTimers();
    _set(Presence.idle);
  }

  void serverState(String state, double now) {
    if (_presence == Presence.idle) return;
    switch (state) {
      case 'thinking':
        if (!tuned) return _set(Presence.thinking);
        _thinkingSince = now;
      case 'speaking':
        _thinkingSince = null;
        _set(Presence.speaking);
      case 'listening':
        _thinkingSince = null;
        if (_presence == Presence.speaking) {
          playbackFinished(now);
        } else if (!tuned) {
          _set(Presence.listening);
        }
    }
  }

  void playbackFinished(double now) {
    if (_presence != Presence.speaking) return;
    if (!tuned) return _set(Presence.listening);
    _settleUntil = now + settleMs;
    _set(Presence.settling);
  }

  void interrupted(double now) {
    _thinkingSince = null;
    _settleUntil = null;
    if (!tuned) return _set(Presence.listening);
    _interruptedUntil = now + interruptedMs;
    _set(Presence.interrupted);
  }

  void childVoice(bool active, double now) {
    _childVoice = active;
    if (!tuned) return;
    if (active) {
      _voiceEndedAt = null;
      if (_presence == Presence.listening || _presence == Presence.settling) {
        _settleUntil = null;
        _set(Presence.attentive);
      }
    } else {
      _voiceEndedAt = now;
    }
  }

  /// Resolve timed transitions. Call every frame.
  Presence tick(double now) {
    if (!tuned) return _presence;
    final thinkingSince = _thinkingSince;
    if (thinkingSince != null && now - thinkingSince >= thinkingDelayMs) {
      _thinkingSince = null;
      _set(Presence.thinking);
    }
    final settleUntil = _settleUntil;
    if (_presence == Presence.settling && settleUntil != null && now >= settleUntil) {
      _settleUntil = null;
      _set(_childVoice ? Presence.attentive : Presence.listening);
    }
    final interruptedUntil = _interruptedUntil;
    if (_presence == Presence.interrupted && interruptedUntil != null && now >= interruptedUntil) {
      _interruptedUntil = null;
      _set(_childVoice ? Presence.attentive : Presence.listening);
    }
    final ended = _voiceEndedAt;
    if (_presence == Presence.attentive && ended != null && now - ended >= attentiveHoldMs) {
      _voiceEndedAt = null;
      _set(Presence.listening);
    }
    return _presence;
  }

  void _set(Presence p) => _presence = p;

  void _clearTimers() {
    _thinkingSince = null;
    _settleUntil = null;
    _interruptedUntil = null;
    _voiceEndedAt = null;
  }
}
