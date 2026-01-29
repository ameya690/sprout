import 'package:flutter_test/flutter_test.dart';
import 'package:sprout/audio/playback_clock.dart';
import 'package:sprout/character/mouth_driver.dart';
import 'package:sprout/character/viseme.dart';

/// Run a driver at 60 fps from [fromMs] to [toMs] of playback; returns the last shape.
MouthShape run(MouthDriver d, double fromMs, double toMs) {
  var shape = MouthShape.closed;
  for (var t = fromMs; t <= toMs; t += 1000 / 60) {
    shape = d.update(t, 1000 / 60);
  }
  return shape;
}

void main() {
  group('VisemeTimeline', () {
    test('looks up the active key and keeps out-of-order inserts sorted', () {
      final tl = VisemeTimeline()
        ..addAll(const [VisemeKey(0, Viseme.mbp), VisemeKey(100, Viseme.ai)])
        ..addAll(const [VisemeKey(50, Viseme.o), VisemeKey(300, Viseme.rest)]);
      expect(tl.at(-5), Viseme.rest);
      expect(tl.at(0), Viseme.mbp);
      expect(tl.at(60), Viseme.o);
      expect(tl.at(299.9), Viseme.ai);
      expect(tl.at(1000), Viseme.rest);
      expect(tl.holdAt(120), 200);
      expect(tl.endMs, 300);
    });
  });

  group('VisemeMouthDriver (tuned)', () {
    test('leads the audio: the shape for t+lead shows at t', () {
      final d = VisemeMouthDriver(leadMs: 40)
        ..timeline.addAll(const [
          VisemeKey(0, Viseme.rest),
          VisemeKey(200, Viseme.ai),
          VisemeKey(600, Viseme.rest),
        ]);
      // At 190 ms of playback the "ai" (at 200) is already well on its way open.
      expect(run(d, 0, 190).open, greaterThan(0.3));
      final noLead = VisemeMouthDriver(leadMs: 0)
        ..timeline.addAll(const [VisemeKey(0, Viseme.rest), VisemeKey(200, Viseme.ai)]);
      expect(run(noLead, 0, 190).open, 0);
    });

    test('eases instead of snapping, but bilabials close fast', () {
      final d = VisemeMouthDriver(leadMs: 0)
        ..timeline.addAll(const [
          VisemeKey(0, Viseme.ai),
          VisemeKey(300, Viseme.mbp),
          VisemeKey(500, Viseme.rest),
        ]);
      final first = d.update(0, 1000 / 60);
      expect(first.open, inExclusiveRange(0.1, 0.9)); // one frame in: partway open
      run(d, 0, 299);
      final closing = run(d, 300, 340); // ~40 ms into the "b"
      expect(closing.open, lessThan(0.05));
    });

    test('flags deliberate pauses, not word gaps or the end', () {
      final d = VisemeMouthDriver(pauseMs: 220)
        ..timeline.addAll(const [
          VisemeKey(0, Viseme.e),
          VisemeKey(100, Viseme.rest), // short gap
          VisemeKey(150, Viseme.o),
          VisemeKey(400, Viseme.rest), // sentence break
          VisemeKey(800, Viseme.ai),
          VisemeKey(1000, Viseme.rest), // end of reply
        ]);
      expect(d.isPausing(120), isFalse);
      expect(d.isPausing(500), isTrue);
      expect(d.isPausing(1100), isFalse);
    });
  });

  group('AmplitudeMouthDriver (baseline)', () {
    test('opens with loudness and has no easing', () {
      final d = AmplitudeMouthDriver()..levels.addAll([-120, -15, -50, -32.5]);
      expect(d.update(5, 16).open, 0);
      expect(d.update(25, 16).open, 1);
      expect(d.update(65, 16).open, closeTo(0.5, 1e-9));
      expect(d.isPausing(0), isFalse);
    });
  });

  group('PlaybackClock', () {
    test('interpolates between reports and never runs ahead of what was fed', () {
      final c = PlaybackClock(sampleRate: 16000)..fed(16000); // 1 s fed
      expect(c.playedMs(0), 0);
      c.report(12800, 100); // 200 ms played at t=100
      expect(c.playedMs(100), closeTo(200, 1e-9));
      expect(c.playedMs(150), closeTo(250, 1e-9));
      expect(c.playedMs(5000), 1000);
      c.report(0, 1100);
      expect(c.playedMs(9999), 1000);
    });
  });
}
