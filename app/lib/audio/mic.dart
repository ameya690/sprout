import 'dart:async';
import 'dart:typed_data';

import 'package:record/record.dart';

import 'pcm.dart';

abstract interface class MicSource {
  /// Starts streaming 16 kHz mono PCM16 chunks. False if permission was denied.
  Future<bool> start();
  Stream<Uint8List> get chunks;
  Future<void> stop();
  Future<void> dispose();
}

/// The device microphone via `record`, with the platform's voice processing on.
///
/// Echo cancellation is what lets the mic stay open while Sprout talks (needed
/// for barge-in) without Sprout hearing itself. On iOS this selects the
/// voice-processing I/O unit; on Android, the AcousticEchoCanceler effect.
class RecordMic implements MicSource {
  final AudioRecorder _recorder = AudioRecorder();
  final StreamController<Uint8List> _chunks = StreamController<Uint8List>.broadcast();
  StreamSubscription<Uint8List>? _sub;

  static const config = RecordConfig(
    encoder: AudioEncoder.pcm16bits,
    sampleRate: kSampleRate,
    numChannels: 1,
    echoCancel: true,
    noiseSuppress: true,
    autoGain: true,
    // Speaker, not earpiece, while recording; keep Bluetooth headsets working.
    iosConfig: IosRecordConfig(
      categoryOptions: [
        IosAudioCategoryOption.defaultToSpeaker,
        IosAudioCategoryOption.allowBluetooth,
      ],
    ),
  );

  @override
  Stream<Uint8List> get chunks => _chunks.stream;

  @override
  Future<bool> start() async {
    if (!await _recorder.hasPermission()) return false;
    final stream = await _recorder.startStream(config);
    _sub = stream.listen(_chunks.add);
    return true;
  }

  @override
  Future<void> stop() async {
    await _sub?.cancel();
    _sub = null;
    await _recorder.stop();
  }

  @override
  Future<void> dispose() async {
    await stop();
    await _recorder.dispose();
    await _chunks.close();
  }
}
