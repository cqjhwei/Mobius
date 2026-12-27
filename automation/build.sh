#!/usr/bin/env bash
set -euo pipefail
: "${TC_CODE:?}" "${TC_VERSION:?}" "${UP_SHA:?}" "${UP_TAG:?}" "${ANDROID_HOME:?}"
export PATH="$ANDROID_HOME/build-tools/36.0.0:$PATH"
python3 -B automation/test_gates.py -v
if [[ "${GITHUB_ACTIONS:-}" == true ]]; then
  PYTHONPATH=automation python3 -B -c 'import os, release; release.verify_published(os.environ["TC_VERSION"])'
fi
mkdir -p dist
cd app
test ! -e android/app/keystore.jks
flutter pub get --enforce-lockfile
saved=$(mktemp)
cp pubspec.yaml "$saved"
restore_pubspec() { cp "$saved" pubspec.yaml; rm -f "$saved"; }
trap restore_pubspec EXIT
sed -i 's/build_assets: true/build_assets: false/g' pubspec.yaml
dart run build_runner build
flutter analyze --no-pub --no-fatal-infos
flutter test --no-pub --dart-define="TC_UPSTREAM=$UP_TAG" --concurrency=2 --reporter=expanded \
  test/tc test/l10n test/lint test/common/request_test.dart test/common/release_version_test.dart \
  test/providers/proxies_action_test.dart test/providers/backup_action_test.dart \
  test/providers/backup_restore_test.dart test/providers/profiles_action_test.dart test/core/api/proxy_worker_test.dart \
  test/database/migration_test.dart test/database/migration_v1_to_v2_test.dart \
  test/views/theme_test.dart test/widgets/proxies_list_test.dart test/widgets/proxies_pull_test.dart \
  test/widgets/filled_prefix_icons_test.dart test/models/config_test.dart test/tool/app_identity_test.dart test/android_tv_launcher_icon_test.dart test/views/tools_test.dart test/widgets/proxies_tab_test.dart
restore_pubspec
trap - EXIT
test "$(grep -c 'build_assets: true' pubspec.yaml)" -eq 2
flutter pub get --enforce-lockfile
flutter build apk --release --split-per-abi --target-platform android-arm64 \
  --build-name "$TC_VERSION" --build-number "$TC_CODE" --dart-define=APP_ENV=stable --dart-define="TC_UPSTREAM=$UP_TAG"
git diff --exit-code -- pubspec.lock
zipalign -P 16 -f 4 build/app/outputs/flutter-apk/app-arm64-v8a-release.apk ../dist/unsigned.apk
cd ..
python3 automation/source.py
