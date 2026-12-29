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
flutter test --no-pub --dart-define="MOBIUS_UPSTREAM=$UP_TAG" --concurrency=2 --reporter=expanded \
  test/tc test/views/tailnet_status_test.dart test/common/mitm_export_test.dart test/views/dashboard/scroll_test.dart test/views/dashboard/edit_test.dart test/common/app_title_test.dart test/l10n test/lint test/common/request_test.dart test/common/release_version_test.dart \
  test/providers/proxies_action_test.dart test/providers/backup_action_test.dart \
  test/providers/backup_restore_test.dart test/providers/profiles_action_test.dart test/core/api/proxy_worker_test.dart \
  test/database/migration_test.dart test/database/migration_v1_to_v2_test.dart \
  test/views/theme_test.dart test/widgets/proxies_list_test.dart test/widgets/proxies_pull_test.dart \
  test/widgets/filled_prefix_icons_test.dart test/models/config_test.dart test/tool/app_identity_test.dart test/android_tv_launcher_icon_test.dart test/views/tools_test.dart test/widgets/proxies_tab_test.dart
if [[ "${GITHUB_ACTIONS:-}" == true && "${RUNNER_OS:-}" == Linux ]]; then
  echo "::group::Linux native IPC regression tests"
  if ! pkg-config --exists gtk+-3.0; then
    sudo apt-get -qq update
    sudo apt-get install -y --no-install-recommends libgtk-3-dev
  fi
  native_target="$RUNNER_TEMP/mobius-ipc"
  (cd plugins/native/rust && cargo build --locked --target-dir "$native_target")
  FRB_DART_LOAD_EXTERNAL_LIBRARY_NATIVE_LIB_DIR="$native_target/debug" \
    flutter test --no-pub --reporter=expanded test/core/desktop/ipc_native_test.dart
  echo "::endgroup::"
fi
# Run an old-data upgrade, a second launch and a clean backup restore before
# compiling. Only the synthetic data written here goes into the source archive.
if [[ "$TC_CODE" -gt 2026124109 ]]; then
  (cd .. && python3 -B automation/retention.py)
fi
restore_pubspec
trap - EXIT
test "$(grep -c 'build_assets: true' pubspec.yaml)" -eq 2
flutter pub get --enforce-lockfile
flutter build apk --release --split-per-abi --target-platform android-arm64 \
  --build-name "$TC_VERSION" --build-number "$TC_CODE" --dart-define=APP_ENV=stable --dart-define="MOBIUS_UPSTREAM=$UP_TAG"
git diff --exit-code -- pubspec.lock
zipalign -P 16 -f 4 build/app/outputs/flutter-apk/app-arm64-v8a-release.apk ../dist/unsigned.apk
cd ..
python3 automation/source.py
