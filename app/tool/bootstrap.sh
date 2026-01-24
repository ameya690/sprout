#!/usr/bin/env bash
# Generate the ios/ and android/ folders that `flutter create` would produce,
# then patch in what Sprout needs: microphone permission, network access, and
# cleartext HTTP to a local dev server.
#
# Platform folders aren't committed: they're generated boilerplate that drifts
# with every Flutter release. This is idempotent, and `flutter create` never
# overwrites lib/, test/ or pubspec.yaml.
set -euo pipefail
cd "$(dirname "$0")/.."

command -v flutter >/dev/null || { echo "flutter not found on PATH: https://docs.flutter.dev/get-started/install" >&2; exit 1; }

flutter create --platforms=ios,android --org dev.ameya690 --project-name sprout .

# `flutter create` adds a counter-app test that references a MyApp we don't have.
if [ -f test/widget_test.dart ] && grep -q "MyApp" test/widget_test.dart; then
  rm test/widget_test.dart
fi

MIC_TEXT="Sprout listens so you can talk with it. Audio is streamed to the Sprout server to understand you and is not recorded."

# iOS: microphone usage string (the app is killed on first mic access without it),
# plus local-network access for a dev server on the LAN.
PLIST=ios/Runner/Info.plist
if [ -f "$PLIST" ]; then
  python3 - "$PLIST" "$MIC_TEXT" <<'PY'
import sys
path, mic = sys.argv[1], sys.argv[2]
s = open(path).read()
entries = {
    "NSMicrophoneUsageDescription": f"<string>{mic}</string>",
    "NSLocalNetworkUsageDescription": "<string>Sprout connects to a server on your network during development.</string>",
    "NSAppTransportSecurity": "<dict>\n\t\t<key>NSAllowsLocalNetworking</key>\n\t\t<true/>\n\t</dict>",
}
for key, value in entries.items():
    if f"<key>{key}</key>" not in s:
        i = s.rindex("</dict>")
        s = s[:i] + f"\t<key>{key}</key>\n\t{value}\n" + s[i:]
open(path, "w").write(s)
PY
  echo "patched $PLIST"
fi

# Android: RECORD_AUDIO + INTERNET + MODIFY_AUDIO_SETTINGS (echo canceller),
# and cleartext ws:// to a dev server.
MANIFEST=android/app/src/main/AndroidManifest.xml
if [ -f "$MANIFEST" ]; then
  python3 - "$MANIFEST" <<'PY'
import sys
path = sys.argv[1]
s = open(path).read()
for perm in ("RECORD_AUDIO", "INTERNET", "MODIFY_AUDIO_SETTINGS"):
    name = f"android.permission.{perm}"
    if name not in s:
        s = s.replace("<application", f'<uses-permission android:name="{name}"/>\n    <application', 1)
if "usesCleartextTraffic" not in s:
    s = s.replace("<application", '<application\n        android:usesCleartextTraffic="true"', 1)
open(path, "w").write(s)
PY
  echo "patched $MANIFEST"
fi

# record + flutter_pcm_sound need a reasonably recent Android.
GRADLE=android/app/build.gradle.kts
if [ -f "$GRADLE" ] && grep -q "minSdk = flutter.minSdkVersion" "$GRADLE"; then
  sed -i.bak 's/minSdk = flutter.minSdkVersion/minSdk = 24/' "$GRADLE" && rm -f "$GRADLE.bak"
  echo "patched $GRADLE (minSdk 24)"
fi

flutter pub get
cat <<'EOF'

Done. Start the server (see ../README.md), then:
  # Android emulator (host is 10.0.2.2):
  flutter run --dart-define=SPROUT_URL=ws://10.0.2.2:8000/v1/session
  # iOS simulator:
  flutter run --dart-define=SPROUT_URL=ws://localhost:8000/v1/session
  # Physical device: use your machine's LAN IP. Add --dart-define=SPROUT_DEBUG=true for latency overlay.
EOF
