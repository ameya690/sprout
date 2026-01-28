import 'dart:math' as math;

import 'conversation/conversation_controller.dart';

/// Build-time configuration via --dart-define (see app/README.md).
abstract final class AppConfig {
  /// Android emulator reaches the host at 10.0.2.2; iOS simulator at localhost.
  static const String url = String.fromEnvironment(
    'SPROUT_URL',
    defaultValue: 'ws://10.0.2.2:8000/v1/session',
  );
  static const String token = String.fromEnvironment('SPROUT_TOKEN', defaultValue: 'dev-token');
  static const String childId = String.fromEnvironment(
    'SPROUT_CHILD_ID',
    defaultValue: 'demo-child',
  );

  /// tuned | baseline | ab (random per session: the naturalness study).
  static const String mouthSync = String.fromEnvironment('SPROUT_MOUTH_SYNC', defaultValue: 'ab');

  /// Show per-turn latency marks on screen.
  static const bool debugOverlay = bool.fromEnvironment('SPROUT_DEBUG');

  static MouthSync pickMouthSync([math.Random? rng]) => switch (mouthSync) {
    'tuned' => MouthSync.tuned,
    'baseline' => MouthSync.baseline,
    _ => (rng ?? math.Random()).nextBool() ? MouthSync.tuned : MouthSync.baseline,
  };

  static ConversationConfig conversation() => ConversationConfig(
    url: Uri.parse(url),
    token: token,
    childId: childId,
    mouthSync: pickMouthSync(),
  );
}
