import 'dart:math' as math;
import 'dart:typed_data';

const int kSampleRate = 16000;

/// View little-endian PCM16 bytes as samples, copying only if misaligned.
Int16List int16Samples(Uint8List bytes) {
  final even = bytes.lengthInBytes - bytes.lengthInBytes % 2;
  if (bytes.offsetInBytes.isEven && Endian.host == Endian.little) {
    return Int16List.view(bytes.buffer, bytes.offsetInBytes, even ~/ 2);
  }
  final out = Int16List(even ~/ 2);
  final data = ByteData.sublistView(bytes);
  for (var i = 0; i < out.length; i++) {
    out[i] = data.getInt16(i * 2, Endian.little);
  }
  return out;
}

double pcmMs(int byteLength, {int sampleRate = kSampleRate}) => byteLength / 2 / sampleRate * 1000;

/// RMS level in dBFS (-120 for silence).
double levelDb(Int16List samples) {
  if (samples.isEmpty) return -120;
  var sum = 0.0;
  for (final s in samples) {
    sum += s * s;
  }
  final rms = math.sqrt(sum / samples.length) / 32768.0;
  return 20 * math.log(math.max(rms, 1e-6)) / math.ln10;
}

/// Levels of consecutive [windowMs] windows.
List<double> windowLevels(Int16List samples, {double windowMs = 20, int sampleRate = kSampleRate}) {
  final n = math.max(1, (sampleRate * windowMs / 1000).round());
  return [
    for (var i = 0; i < samples.length; i += n)
      levelDb(Int16List.sublistView(samples, i, math.min(i + n, samples.length))),
  ];
}
