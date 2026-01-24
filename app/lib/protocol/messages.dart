/// Wire protocol v1. Mirrors server/src/sprout/protocol.py; see PROTOCOL.md.
library;

import 'dart:convert';
import 'dart:typed_data';

import '../character/viseme.dart';

const int protocolVersion = 1;

/// A server -> client binary frame: `[u32 LE turn][PCM16LE mono 16 kHz]`.
class AudioFrame {
  const AudioFrame(this.turn, this.pcm);

  factory AudioFrame.parse(Uint8List frame) {
    if (frame.lengthInBytes < 4) {
      throw const FormatException('audio frame shorter than its header');
    }
    final turn = ByteData.sublistView(frame, 0, 4).getUint32(0, Endian.little);
    return AudioFrame(turn, Uint8List.sublistView(frame, 4));
  }

  final int turn;
  final Uint8List pcm;
}

sealed class ServerMessage {
  const ServerMessage();

  static ServerMessage parse(String raw) {
    final json = jsonDecode(raw) as Map<String, dynamic>;
    final type = json['type'] as String? ?? '';
    return switch (type) {
      'session.ready' => SessionReady(
        sessionId: json['session_id'] as String,
        childName: json['child_name'] as String?,
        sampleRate: json['sample_rate'] as int,
        mouthSync: json['mouth_sync'] as String,
      ),
      'state' => StateChanged(json['state'] as String, json['turn'] as int),
      'transcript' => Transcript(json['text'] as String, isFinal: json['final'] as bool),
      'agent.text' => AgentText(json['turn'] as int, json['text'] as String),
      'tts.segment' => SpeechSegment(
        turn: json['turn'] as int,
        startMs: (json['start_ms'] as num).toDouble(),
        durationMs: (json['duration_ms'] as num).toDouble(),
        text: json['text'] as String,
        visemes: [
          for (final v in (json['visemes'] as List<dynamic>).cast<Map<String, dynamic>>())
            VisemeKey((v['t'] as num).toDouble(), Viseme.parse(v['v'] as String)),
        ],
      ),
      'tts.end' => SpeechEnd(json['turn'] as int, (json['total_ms'] as num).toDouble()),
      'turn.interrupted' => TurnInterrupted(
        json['turn'] as int,
        json['heard_text'] as String,
        source: json['source'] as String,
      ),
      'lesson.update' => LessonUpdate(
        lessonId: json['lesson_id'] as String,
        title: json['title'] as String,
        step: json['step'] as int,
        totalSteps: json['total_steps'] as int,
        status: json['status'] as String,
      ),
      'metrics.turn' => TurnMetrics(json['turn'] as int, {
        for (final e in (json['marks'] as Map<String, dynamic>).entries)
          e.key: (e.value as num).toDouble(),
      }),
      'error' => ServerError(json['code'] as String, json['message'] as String),
      _ => UnknownMessage(type),
    };
  }
}

class SessionReady extends ServerMessage {
  const SessionReady({
    required this.sessionId,
    required this.childName,
    required this.sampleRate,
    required this.mouthSync,
  });
  final String sessionId;
  final String? childName;
  final int sampleRate;
  final String mouthSync;
}

class StateChanged extends ServerMessage {
  const StateChanged(this.state, this.turn);
  final String state; // listening | thinking | speaking
  final int turn;
}

class Transcript extends ServerMessage {
  const Transcript(this.text, {required this.isFinal});
  final String text;
  final bool isFinal;
}

class AgentText extends ServerMessage {
  const AgentText(this.turn, this.text);
  final int turn;
  final String text;
}

class SpeechSegment extends ServerMessage {
  const SpeechSegment({
    required this.turn,
    required this.startMs,
    required this.durationMs,
    required this.text,
    required this.visemes,
  });
  final int turn;
  final double startMs;
  final double durationMs;
  final String text;
  final List<VisemeKey> visemes;
}

class SpeechEnd extends ServerMessage {
  const SpeechEnd(this.turn, this.totalMs);
  final int turn;
  final double totalMs;
}

class TurnInterrupted extends ServerMessage {
  const TurnInterrupted(this.turn, this.heardText, {required this.source});
  final int turn;
  final String heardText;
  final String source; // client | server
}

class LessonUpdate extends ServerMessage {
  const LessonUpdate({
    required this.lessonId,
    required this.title,
    required this.step,
    required this.totalSteps,
    required this.status,
  });
  final String lessonId;
  final String title;
  final int step;
  final int totalSteps;
  final String status; // started | progress | completed
}

class TurnMetrics extends ServerMessage {
  const TurnMetrics(this.turn, this.marks);
  final int turn;
  final Map<String, double> marks;
}

class ServerError extends ServerMessage {
  const ServerError(this.code, this.message);
  final String code;
  final String message;
}

class UnknownMessage extends ServerMessage {
  const UnknownMessage(this.type);
  final String type;
}

/// Client -> server control messages.
abstract final class ClientMessages {
  static Map<String, Object?> sessionStart({
    required String token,
    required String childId,
    required String mouthSync,
    Map<String, String> client = const {},
  }) => {
    'type': 'session.start',
    'v': protocolVersion,
    'token': token,
    'child_id': childId,
    'mouth_sync': mouthSync,
    'client': client,
  };

  static Map<String, Object?> playbackStarted(int turn, double delayMs) => {
    'type': 'playback.started',
    'turn': turn,
    'delay_ms': delayMs,
  };

  static Map<String, Object?> playbackProgress(int turn, double playedMs) => {
    'type': 'playback.progress',
    'turn': turn,
    'played_ms': playedMs,
  };

  static Map<String, Object?> playbackDone(int turn) => {'type': 'playback.done', 'turn': turn};

  static Map<String, Object?> interrupt(int turn, double playedMs) => {
    'type': 'interrupt',
    'turn': turn,
    'played_ms': playedMs,
  };

  static Map<String, Object?> textInput(String text) => {'type': 'text.input', 'text': text};

  static Map<String, Object?> sessionEnd() => {'type': 'session.end'};
}
