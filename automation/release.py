"""Mobius Android release gate for the cqjhwei/Mobius update channel."""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import zipfile

APP = "com.follow.clash.tcnext"
REPO = "cqjhwei/Mobius"
CERT = "d05a629f02309669af3caa9ed3c1ae6b3640bb299f49e0afe4ee16bfc2199a99"
KEYFILE_SHA = "0231b35392a0a900abd6efc5b03b8010b16fbb458e716b22b6dbc30af859a58f"
BASE = 2026124100
ICON = (Path(__file__).resolve().parent / "icon.sha256").read_text().strip()


def require(condition, error):
    if not condition:
        raise ValueError(error)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def run(*args):
    return subprocess.check_output([str(x) for x in args], encoding="utf-8")


def serial(version):
    match = re.fullmatch(r"1\.2\.([1-9]\d{0,7})", version)
    require(match is not None, "Invalid TC version")
    code = BASE + int(match[1])
    require(code <= 2100000000, "Android versionCode exhausted")
    return code


TC_FOXES = ('aurora', 'window', 'rose', 'amber', 'silver', 'jade', 'ocean', 'indigo', 'mist', 'teal')
STAR_ICONS = tuple(f'starlit{n:02d}' for n in range(1, 41))
VOICE_ICONS = tuple(f'voice{n}' for n in range(41, 147))
EXTRA_ICONS = STAR_ICONS + VOICE_ICONS


def launcher_ids(code):
    return TC_FOXES + (EXTRA_ICONS if code >= BASE + 11 else ())


def release_brand(version):
    # 1.2.9 also published the old filenames for its predecessor.
    return "Mobius" if serial(version) >= BASE + 10 else "TC"


def verify(path, version, prior_code, signed=True):
    code = serial(version)
    require(code == prior_code + 1 and prior_code >= BASE, "Unexpected version sequence")
    require(0 < path.stat().st_size <= 256 * 1024 * 1024, "APK exceeds the TC download limit")
    info = run("aapt2", "dump", "badging", path)
    require(info.startswith(f"package: name='{APP}' versionCode='{code}' versionName='{version}' "), "APK identity")
    labels = re.findall(r"^application-label(?:-[^:]*)?:'([^']*)'\s*$", info, re.M)
    label = "Mobius" if code >= BASE + 9 else "TC"
    require(labels and set(labels) == {label} and "native-code: 'arm64-v8a'" in info, "APK name/ABI")
    require("application-debuggable" not in info and "testOnly" not in info, "Debug or test build")
    restricted = ("ACCESS_FINE_LOCATION", "ACCESS_COARSE_LOCATION", "ACCESS_BACKGROUND_LOCATION",
                  "REQUEST_INSTALL_PACKAGES", "CAMERA")
    permissions = run("aapt2", "dump", "permissions", path)
    require(not any(f"android.permission.{p}'" in permissions for p in restricted), "Unexpected permission")
    run("zipalign", "-c", "-P", "16", "4", path)
    with zipfile.ZipFile(path) as z:
        require(len(set(z.namelist())) == len(z.namelist()) and z.testzip() is None, "Invalid APK archive")
        require(all(f.startswith("lib/arm64-v8a/") for f in z.namelist() if f.startswith("lib/")),
                "Unexpected architecture in APK")
        require(hashlib.sha256(z.read("assets/flutter_assets/assets/images/icon.png")).hexdigest() == ICON,
                "TC cat icon changed")
        if code >= BASE + 8:
            assets = json.loads(Path(__file__).with_name("locks.json").read_text())
            for icon in launcher_ids(code):
                stem = "mobius_fox_" if icon in TC_FOXES else "mobius_"
                current = "assets/images/" + stem + icon + ".webp"
                rel = current if code >= BASE + 9 else current.replace("mobius_fox_", "tc_fox_")
                require(hashlib.sha256(z.read("assets/flutter_assets/" + rel)).hexdigest() == assets[current],
                        "TC app icon changed: " + icon)
        for lib in ("app", "flutter", "concord", "core_jni", "concord_tsnet", "native", "sqlite3"):
            require(z.getinfo(f"lib/arm64-v8a/lib{lib}.so").file_size > 1024, f"Missing library {lib}")
    if code >= BASE + 9:
        from retention import check_apk
        check_apk(path, code)
    if signed:
        report = run("apksigner", "verify", "--verbose", "--print-certs", path)
        found = re.findall(r"^Signer #\d+ certificate SHA-256 digest: ([0-9a-f]+)$", report, re.M)
        require(found == [CERT], "Wrong TC signer")
        for v in ("v2", "v3"):
            require(re.search(rf"Verified using {v} scheme .*: true", report), f"No {v} signature")
    print(f"{APP} {version} ({code}) {'verified' if signed else 'preflight OK'}")


# TC-owned files are locked byte for byte. Shared upstream files must keep
# these connections even after a successful three-way merge.
TC_HOOKS = {
    'lib/common/preferences.dart': ['shared state: invalid JSON: ${e.runtimeType}', 'getConfigMap error ${e.runtimeType}', 'getClashConfigMap error ${e.runtimeType}'],
    'lib/providers/actions/clash_providers.dart': ['prepare rule set failed: ${_mobiusRuleFailure(e)}', 'reload rule set failed: ${_mobiusRuleFailure(error)}'],
    'lib/providers/actions/setup_apply.dart': ['setup ===> profile #${profile?.id}'],
    'lib/providers/actions/resources.dart': ['auto update failed: ${e.runtimeType}'],
    'lib/application.dart': ['mobiusIncomingLabel(url)'],
    'lib/common/print.dart': ['error is FormatException || error is FileSystemException', 'mobiusRedact(error.toString())', "mobiusRedact('[APP] $text')"],
    'lib/core/error_message.dart': ['mobiusRedact(_message('],
    'android/app/src/main/AndroidManifest.xml': ['android:icon="@mipmap/mobius_package"'] + [
        'android:name="${applicationId}.launcher.' + icon + '"' for icon in ('classic', *TC_FOXES, *EXTRA_ICONS)],
    'lib/plugins/app.dart': ["'mobiusGetIcon'", "'mobiusSetIcon'", "'mobiusArchive'", "'mobiusCopySubscription'"],
    'lib/providers/action.dart': ["part 'actions/mobius_subscription.dart';"],
    'lib/views/logs.dart': ['mobiusRedact(log.payload)'],
    'lib/providers/actions/system.dart': ['native.mobiusGetIcon', 'native.mobiusSetIcon', 'native.mobiusCopySubscription(url)', 'app?.mobiusArchive(path)'],
    'lib/views/profiles/profiles.dart': ['.mobiusCopySubscription(profile.url)'],
    'android/app/src/main/kotlin/com/follow/clash/MainActivity.kt': ['setRecentsScreenshotEnabled(false)'],
    'android/app/src/main/kotlin/com/follow/clash/plugins/AppPlugin.kt': [
        'MobiusLauncher.current(', 'MobiusLauncher.apply(', 'ClipDescription.EXTRA_IS_SENSITIVE', 'mobiusArchive(GlobalState.application, path)', 'mobiusCopySubscription'],
    'lib/views/tools.dart': ['const MobiusQuickRow()', 'widget: const MobiusResults()', 'widget: const MobiusNetwork()',
                             'widget: const MobiusBackups()', 'widget: const MobiusCenter()', 'const MobiusMotionItem()'],
    'lib/models/config.dart': ["name: 'tcStars'", "name: 'tcLooks'", "name: 'tcSyncDelay'", "name: 'tcDelayStyle'", "name: 'tcRetryOnce'", 'MobiusMotion mobiusDelayStyle,', '@Default(true) @JsonKey(name: \'tcSyncDelay\') bool mobiusSyncDelay,',
                               'List<String> mobiusStars,', 'List<String> mobiusLooks,', 'bool mobiusRetryOnce,'],
    'lib/views/proxies/card.dart': ['DelayTestPhase.running => MobiusDelayIndicator(\n                        size: slot,',
                                    'mobiusStars: mobiusToggle(s.mobiusStars, starKey)', 'mobiusParsePick(starKey, id)'],
    'lib/views/proxies/list.dart': ['const MobiusDelayIndicator(size: 24)'],
    'lib/views/mobius_shortcuts.dart': ['const MobiusPicks()', 'const MobiusLooks()', 'const MobiusSubscriptions()', 'mobiusQuotas(', '.mobiusRefreshPicks(', 'l.mobiusRefreshHint'],
    'lib/views/mobius_picks.dart': ['action.mobiusTestSaved', 'context.appLocalizations.mobiusReturnPick', 'action.mobiusClearRecent'],
    'lib/views/mobius_looks.dart': ['l.mobiusSaveLook', 'l.mobiusUndoLook', 'l.mobiusPickLook', 'MobiusMotionPreview('],
    'lib/views/mobius_results.dart': ['MobiusDelayIndicator(size: 22, otherPage: true)', 'l.mobiusRetryOnce',
                                 'MobiusOrder.steady:', 'metrics.summary()', 'l.mobiusFast', '_Trend('],
    'lib/views/mobius_network.dart': ['MobiusDelayIndicator(size: 22, otherPage: true)', 'MobiusSummary(', 'MobiusThroughput('],
    'lib/views/dashboard/widgets/service_status.dart': ['MobiusDelayIndicator(size: 18, otherPage: true)'],
    'lib/views/proxies/proxies.dart': ['BaseNavigator.push(context, const MobiusPicks())',
                                      'onPressed: () => showMobiusMotion(context, ref)',
                                      'tooltip: context.appLocalizations.mobiusResults',
                                       'onPressed: _results', 'builder: (_) => const MobiusResults()'],
    'lib/common/constant.dart': ["const mobiusDisplayName = 'Mobius';"],
    'lib/views/dashboard/dashboard.dart': ['constraints.precedingScrollExtent', 'constraints.viewportMainAxisExtent',
                                            'bannerBarClearance', 'event.disallowIndicator()', 'padding: EdgeInsets.only(top: header)'],
    'android/service/src/main/java/com/follow/clash/service/modules/NotificationModule.kt': ['setContentTitle("Mobius")'],
    'android/service/src/main/java/com/follow/clash/service/models/NotificationParams.kt': ['val title: String = "Mobius"'],
    'android/app/src/main/kotlin/com/follow/clash/models/State.kt': ['val currentProfileName: String = "Mobius"'],
    'lib/common/path.dart': ['${mobiusDisplayName}_backup_', '${mobiusDisplayName}_${DateTime.now().show}.log'],
    'lib/views/about.dart': ['appLocalizations.mobiusTagline', 'mobiusDisplayName,', 'mobiusIconAsset(ref.watch(mobiusCurrentIconProvider).value)', 'widget: const MobiusCenter()', 'MobiusUpdateItem(', 'FlClashCheckButton('],
    'lib/views/theme.dart': ['MobiusAppearanceItem(', 'MobiusIconSwitchItem('],
    'lib/views/backup_and_restore.dart': ['widget: const MobiusBackups()', '_localSnapshots(),'],
    'lib/views/mobius_update.dart': ['protect(MobiusReason.upgrade)', 'MobiusRelease.check(', '.mobiusArchive(file.path)', 'update.matchesArchive('],
    'lib/manager/app_manager.dart': ['FlClashRelease.check(channel)'],
    'lib/providers/actions/proxies.dart': [
        'Delay test failed: ${error.runtimeType}', 'changeProxy failed: ${error.runtimeType}',
        'mobiusMetrics.record(', 'mobiusMetrics.finish()', 'mobiusProbeBatches(', '_manualTest(groups, page: page)',
         'Future<bool> mobiusTestSaved()', 'mobiusRecent.value = mobiusRecordPick(', 'mobiusSavedBatches(', 'result.value == -1', '.mobiusRetryOnce)',
        'unawaited(mobiusRetryFailed())', 'await _runDelayTests(batches, full: true)'],
    'lib/providers/actions/profiles.dart': ['protect(MobiusReason.profile)', 'validate: _guarded(profile)', '_mobiusImports.run(', '_mobiusOfferRefresh(', '_mobiusRefreshPicks(', 'mobiusSameSubscription('],
    'lib/providers/actions/scripts.dart': ['protect(MobiusReason.script)'],
    'lib/providers/actions/backup.dart': ['MobiusSnapshots(', 'safetyCopy: true', 'await capture(MobiusReason.restore)'],
}
TC_LOCALES = ('zh', 'en', 'ja', 'ko', 'ru', 'es', 'fr')
TC_LABELS = ('mobiusTagline', 'mobiusIconSwitch', 'mobiusIconNames', 'mobiusIconPreview', 'mobiusIconGroup', 'mobiusIconCount', 'mobiusStarGroup', 'mobiusVoiceGroup', 'mobiusStarNames', 'mobiusVoiceNames', 'mobiusSingers',
             'mobiusIconActive', 'mobiusIconReset', 'mobiusIconApply', 'mobiusIconInUse', 'mobiusIconFail', 'mobiusIconRetry',
             'mobiusResults', 'mobiusRetry', 'mobiusNetwork', 'mobiusBackups', 'mobiusCenter',
             'mobiusTestAll', 'mobiusCheckApp', 'mobiusCheckFl', 'mobiusAppearance', 'mobiusKeepThree',
             'mobiusAnimation', 'mobiusSyncMotion', 'mobiusMotionNames',
             'mobiusPins', 'mobiusStar', 'mobiusUnstar', 'mobiusStarHint', 'mobiusStarTest', 'mobiusRecent',
             'mobiusClearRecent', 'mobiusUnavailable', 'mobiusReturnPick', 'mobiusSubs', 'mobiusSubsHint',
             'mobiusLow', 'mobiusSoon', 'mobiusEnded', 'mobiusLeft', 'mobiusNoInfo', 'mobiusBudget',
             'mobiusLooks', 'mobiusSaveLook', 'mobiusPickLook', 'mobiusApplyLook', 'mobiusSavedLooks', 'mobiusUndoLook',
             'mobiusRetryOnce', 'mobiusRetryHint', 'mobiusFast', 'mobiusSteady', 'mobiusDelta', 'mobiusSpread', 'mobiusMedian',
             'mobiusPrivateCopy', 'mobiusPrivacyHint', 'mobiusTrend', 'mobiusOnlyBad', 'mobiusOnlyGood', 'mobiusShortcuts',
             'mobiusRefreshPicks', 'mobiusRefreshHint', 'mobiusProbeSkipped', 'mobiusAlreadyAdded', 'mobiusReuseOriginal',
             'mobiusKeyMismatch', 'mobiusDuplicatesSkipped', 'mobiusLightTest', 'mobiusLightHint', 'mobiusFirstByte', 'mobiusElapsed')


def require_tc_features(read):
    for rel, hooks in TC_HOOKS.items():
        text = read(rel)
        for hook in hooks:
            minimum = 2 if hook in ('validate: _guarded(profile)', 'mobiusMetrics.record(') else 1
            require(text.count(hook) >= minimum, f'TC feature missing from {rel}: {hook}')
        if rel == 'lib/views/tools.dart':
            require(max(text.index(hook) for hook in hooks) < text.index('if (navigation.isNotEmpty)'),
                    'Keep TC shortcuts first on the Tools page')
    for locale in TC_LOCALES:
        labels = json.loads(read(f'arb/intl_{locale}.arb'))
        for key, count in [('mobiusStarNames', len(STAR_ICONS)), ('mobiusVoiceNames', len(VOICE_ICONS)), ('mobiusSingers', 7)]:
            values = labels.get(key, '').split('|')
            require(len(values) == len(set(values)) == count and all(s.strip() for s in values),
                    f'Invalid {key} for {locale}')
        names = labels.get('mobiusMotionNames', '').split('|')
        require(len(names) == len(set(names)) == 31 and all(x.strip() for x in names),
                f'Incomplete TC delay animation selector: {locale}')
        require(labels.get('mobiusTagline') == '网络无界，穿梭不止。' and
                'Mobius' in labels.get('mobiusCheckApp','') and
                'FlClash' in labels.get('mobiusCheckFl','') and
                len(set(labels.get('mobiusIconNames','').split('|'))) == 11,
                f'TC branded labels missing: {locale}')
        for key in TC_LABELS:
            require(isinstance(labels.get(key), str) and labels[key].strip(),
                    f'Missing TC {locale} label: {key}')


def verify_source(archive, version, upstream, commit):
    prefix = f"Mobius-{version}/"
    with zipfile.ZipFile(archive) as z:
        names = z.namelist()
        require(len(names) == len(set(names)) and
                all(n.startswith(prefix) and ".." not in Path(n).parts and "\\" not in n for n in names),
                "Unexpected source archive layout")
        meta = json.loads(z.read(prefix + "BUILD.json"))
        require((meta["version"], meta["versionCode"], meta["upstream"], meta["upstreamCommit"]) ==
                (version, serial(version), upstream, commit), "Source and release identity disagree")
        if serial(version) > serial("1.2.9"):
            from retention import STATE, read_state, validate
            snapshot = read_state(z.read(prefix + STATE), version)
            validate(snapshot["fixture"])
            for category in ("locks", "modules", "tests"):
                for name in snapshot["features"][category]:
                    require(prefix + "app/" + name in names, "Missing protected file: " + name)
            require(z.read(prefix + "automation/upgrade_test.dart") ==
                    Path(__file__).with_name("upgrade_test.dart").read_bytes(), "Upgrade test missing or changed")
        root = prefix + "app/"
        require_tc_features(lambda rel: z.read(root + rel).decode("utf-8"))
        for rel, digest in json.loads(Path(__file__).with_name("locks.json").read_text()).items():
            require(hashlib.sha256(z.read(root + rel)).hexdigest() == digest, "Source changed: " + rel)
        pubspec = z.read(root + "pubspec.yaml").decode()
        require(f"version: {version}+{serial(version)}" in pubspec.splitlines() and
                pubspec.count("build_assets: true") == 2, "Wrong source version or disabled native build")
        about = z.read(root + "lib/views/about.dart")
        require(b"MobiusAppearanceItem(" in z.read(root + "lib/views/theme.dart") and
                b"MobiusUpdateItem(" in about and b"FlClashCheckButton(" in about, "Missing TC settings entry")
        require(z.read(root + "lib/views/mobius_palette.dart").count(b"  MobiusPalette(") == 92, "TC palettes")
    print(f"Source matched {version}, {upstream}, {commit}, Mobius icons, 92 themes, first-screen shortcuts, retry, diagnostics, backups and updates")


def verify_published(next_version):
    previous = "1.2." + str(serial(next_version) - BASE - 1)
    with tempfile.TemporaryDirectory() as tmp:
        def download(path, name, limit):
            out = Path(tmp) / name
            subprocess.run(["curl", "--proto", "=https", "--proto-redir", "=https", "-fsSL",
                            "--max-time", "150", "--retry", "2", "--max-filesize", str(limit),
                            "-o", str(out), f"https://github.com/{REPO}/releases/{path}/{name}"], check=True)
            return out
        brand = "Mobius" if serial(previous) >= BASE + 9 else "TC"
        info = json.loads(download("latest/download", f"{brand}-Android.json", 16384).read_bytes())
        name = f"{brand}-{previous}-arm64.apk"
        require((info["version"], info["versionCode"], info["package"], info["certificateSha256"],
                 info["abi"], info["apk"]) == (previous, serial(previous), APP, CERT, "arm64-v8a", name),
                "Mobius release changed during build or has the wrong identity")
        apk = download("download/tc-v" + previous, name, 256 * 1024 * 1024)
        require(sha(apk) == info["sha256"], "Previously published APK digest mismatch")
        verify(apk, previous, serial(previous) - 1)
        print("Verified the phone update URL, APK digest, original signer and v2/v3 signatures")


def sign(src, out, keystore, password):
    require(sha(keystore) == KEYFILE_SHA, "Unexpected keystore, refusing to sign")
    require(not out.exists() and not out.is_symlink(), "Output already exists")
    subprocess.run(["apksigner", "sign", "--ks", str(keystore), "--ks-type", "PKCS12",
                    "--ks-key-alias", "tcnext", "--ks-pass", "file:" + str(password),
                    "--v1-signing-enabled", "true", "--v2-signing-enabled", "true",
                    "--v3-signing-enabled", "true", "--v4-signing-enabled", "false",
                    "--out", str(out), str(src)], check=True)


def manifest(outdir, version, upstream, commit):
    require(re.fullmatch(r"v\d+\.\d+\.\d+", upstream) is not None, "Not a stable release")
    require(re.fullmatch(r"[0-9a-f]{40}", commit) is not None, "Invalid upstream commit")
    brand = release_brand(version)
    apk = outdir / f"{brand}-{version}-arm64.apk"
    item = dict(package=APP, certificateSha256=CERT, abi="arm64-v8a", version=version,
                versionCode=serial(version), upstream=upstream, upstreamCommit=commit,
                sha256=sha(apk), apk=apk.name)
    (outdir / f"{brand}-Android.json").write_text(json.dumps(item, indent=2) + "\n", encoding="utf-8")
    if serial(version) == BASE + 9:
        public = outdir / f"Mobius-{version}-arm64.apk"
        with public.open("xb") as stream:
            stream.write(apk.read_bytes())
        require(sha(public) == item['sha256'], 'Compatibility APK differs')
        item['apk'] = public.name
        (outdir / "Mobius-Android.json").write_text(json.dumps(item, indent=2) + "\n", encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src", type=Path)
    ap.add_argument("dest", type=Path)
    ap.add_argument("version")
    ap.add_argument("previous", type=int)
    ap.add_argument("upstream")
    ap.add_argument("commit")
    ap.add_argument("--keystore", type=Path)
    ap.add_argument("--password-file", type=Path)
    args = ap.parse_args()
    key64 = os.environ.pop("TC_P12_BASE64", "")
    passwd = os.environ.pop("TC_STORE_PASSWORD", "")
    require(not args.src.is_symlink() and args.src.is_file(), "Invalid input")
    if os.environ.get("GITHUB_ACTIONS") == "true":
        verify_source(args.src.with_name(f"Mobius-{args.version}-Source.zip"),
                      args.version, args.upstream, args.commit)
    verify(args.src, args.version, args.previous, signed=False)
    args.dest.mkdir(parents=True, exist_ok=True)
    final = args.dest / f"{release_brand(args.version)}-{args.version}-arm64.apk"
    with tempfile.TemporaryDirectory(prefix="tc-private-") as tmp:
        tmp = Path(tmp)
        if args.keystore and args.password_file:
            key, password = args.keystore, args.password_file
        else:
            require(key64 and passwd, "Missing TC signing secrets")
            key, password = tmp / "key.p12", tmp / "key.pass"
            key.write_bytes(base64.b64decode(key64.strip(), validate=True))
            password.write_bytes(passwd.strip().encode())
        candidate = tmp / "signed.apk"
        sign(args.src, candidate, key, password)
        verify(candidate, args.version, args.previous)
        with final.open("xb") as stream:
            stream.write(candidate.read_bytes())
    manifest(args.dest, args.version, args.upstream, args.commit)


if __name__ == "__main__":
    os.umask(0o077)
    main()
