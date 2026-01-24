import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:web_socket_channel/web_socket_channel.dart';

import '../protocol/messages.dart';

abstract interface class SessionTransport {
  Future<void> connect();
  Stream<ServerMessage> get messages;
  Stream<AudioFrame> get audio;

  /// Completes when the socket closes, with the close code (null if unknown).
  Future<int?> get closed;
  void send(Map<String, Object?> message);
  void sendAudio(Uint8List pcm);
  Future<void> close();
}

class WebSocketSession implements SessionTransport {
  WebSocketSession(this.url);

  final Uri url;
  WebSocketChannel? _channel;
  StreamSubscription<dynamic>? _sub;
  final _messages = StreamController<ServerMessage>.broadcast();
  final _audio = StreamController<AudioFrame>.broadcast();
  final _closed = Completer<int?>();

  @override
  Stream<ServerMessage> get messages => _messages.stream;

  @override
  Stream<AudioFrame> get audio => _audio.stream;

  @override
  Future<int?> get closed => _closed.future;

  @override
  Future<void> connect() async {
    final channel = WebSocketChannel.connect(url);
    await channel.ready;
    _channel = channel;
    _sub = channel.stream.listen(
      (data) {
        if (data is String) {
          _messages.add(ServerMessage.parse(data));
        } else if (data is Uint8List) {
          _audio.add(AudioFrame.parse(data));
        } else if (data is List<int>) {
          _audio.add(AudioFrame.parse(Uint8List.fromList(data)));
        }
      },
      onDone: () {
        if (!_closed.isCompleted) _closed.complete(channel.closeCode);
      },
      onError: (Object e) {
        if (!_closed.isCompleted) _closed.complete(null);
      },
    );
  }

  @override
  void send(Map<String, Object?> message) => _channel?.sink.add(jsonEncode(message));

  @override
  void sendAudio(Uint8List pcm) => _channel?.sink.add(pcm);

  @override
  Future<void> close() async {
    await _channel?.sink.close();
    await _sub?.cancel();
  }
}

/// POST the post-session rating. Used after the socket has closed (Sprout says
/// goodbye and ends the session itself, so there may be no socket to send it on).
Future<bool> postRating({
  required Uri sessionUrl,
  required String token,
  required String sessionId,
  required int score,
}) async {
  final http = sessionUrl.replace(
    scheme: sessionUrl.scheme == 'wss' ? 'https' : 'http',
    path: '/v1/sessions/$sessionId/rating',
  );
  final client = HttpClient()..connectionTimeout = const Duration(seconds: 5);
  try {
    final req = await client.postUrl(http);
    req.headers
      ..set(HttpHeaders.authorizationHeader, 'Bearer $token')
      ..contentType = ContentType.json;
    req.write(jsonEncode({'score': score}));
    final res = await req.close();
    await res.drain<void>();
    return res.statusCode == 200;
  } on Exception {
    return false;
  } finally {
    client.close();
  }
}
