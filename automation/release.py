"""TC Android release gate. Runs only from the trusted TC checkout."""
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
REPO = "cqjhwei/TC"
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


def verify(path, version, prior_code, signed=True):
    code = serial(version)
    require(code == prior_code + 1 and prior_code >= BASE, "Unexpected version sequence")
    require(0 < path.stat().st_size <= 256 * 1024 * 1024, "APK exceeds the TC download limit")
    info = run("aapt2", "dump", "badging", path)
    require(info.startswith(f"package: name='{APP}' versionCode='{code}' versionName='{version}' "), "APK identity")
    labels = re.findall(r"^application-label(?:-[^:]*)?:'([^']*)'\s*$", info, re.M)
    require(labels and set(labels) == {"TC"} and "native-code: 'arm64-v8a'" in info, "APK name/ABI")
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
            for icon in TC_FOXES:
                rel = "assets/images/tc_fox_" + icon + ".webp"
                require(hashlib.sha256(z.read("assets/flutter_assets/" + rel)).hexdigest() == assets[rel],
                        "TC app icon changed: " + icon)
        for lib in ("app", "flutter", "concord", "core_jni", "concord_tsnet", "native", "sqlite3"):
            require(z.getinfo(f"lib/arm64-v8a/lib{lib}.so").file_size > 1024, f"Missing library {lib}")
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
    'lib/providers/actions/clash_providers.dart': ['prepare rule set failed: ${_tcRuleFailure(e)}', 'reload rule set failed: ${_tcRuleFailure(error)}'],
    'lib/providers/actions/setup_apply.dart': ['setup ===> profile #${profile?.id}'],
    'lib/providers/actions/resources.dart': ['auto update failed: ${e.runtimeType}'],
    'lib/application.dart': ['tcIncomingLabel(url)'],
    'lib/common/print.dart': ['error is FormatException || error is FileSystemException', 'tcRedact(error.toString())', "tcRedact('[APP] $text')"],
    'lib/core/error_message.dart': ['tcRedact(_message('],
    'android/app/src/main/AndroidManifest.xml': [
        'android:name="${applicationId}.launcher.' + icon + '"' for icon in ('classic', *TC_FOXES)],
    'lib/plugins/app.dart': ["'tcGetIcon'", "'tcSetIcon'", "'tcArchive'", "'tcCopySubscription'"],
    'lib/providers/action.dart': ["part 'actions/tc_subscription.dart';"],
    'lib/views/logs.dart': ['tcRedact(log.payload)'],
    'lib/providers/actions/system.dart': ['native.tcGetIcon', 'native.tcSetIcon', 'native.tcCopySubscription(url)', 'app?.tcArchive(path)'],
    'lib/views/profiles/profiles.dart': ['.tcCopySubscription(profile.url)'],
    'android/app/src/main/kotlin/com/follow/clash/MainActivity.kt': ['setRecentsScreenshotEnabled(false)'],
    'android/app/src/main/kotlin/com/follow/clash/plugins/AppPlugin.kt': [
        'TcLauncher.current(', 'TcLauncher.apply(', 'ClipDescription.EXTRA_IS_SENSITIVE', 'tcArchive(GlobalState.application, path)', 'tcCopySubscription'],
    'lib/views/tools.dart': ['const TcQuickRow()', 'widget: const TcResults()', 'widget: const TcNetwork()',
                             'widget: const TcBackups()', 'widget: const TcCenter()', 'const TcMotionItem()'],
    'lib/models/config.dart': ['TcMotion tcDelayStyle,', '@Default(true) bool tcSyncDelay,',
                               'List<String> tcStars,', 'List<String> tcLooks,', 'bool tcRetryOnce,'],
    'lib/views/proxies/card.dart': ['DelayTestPhase.running => TcDelayIndicator(size: slot)',
                                    'tcStars: tcToggle(s.tcStars, starKey)', 'tcParsePick(starKey, id)'],
    'lib/views/proxies/list.dart': ['const TcDelayIndicator(size: 24)'],
    'lib/views/tc_shortcuts.dart': ['const TcPicks()', 'const TcLooks()', 'const TcSubscriptions()', 'tcQuotas(', '.tcRefreshPicks(', 'l.tcRefreshHint'],
    'lib/views/tc_picks.dart': ['action.tcTestSaved', 'context.appLocalizations.tcReturnPick', 'action.tcClearRecent'],
    'lib/views/tc_looks.dart': ['l.tcSaveLook', 'l.tcUndoLook', 'l.tcPickLook', 'TcMotionPreview('],
    'lib/views/tc_results.dart': ['TcDelayIndicator(size: 22, otherPage: true)', 'l.tcRetryOnce',
                                 'TcOrder.steady:', 'metrics.summary()', 'l.tcFast', '_Trend('],
    'lib/views/tc_network.dart': ['TcDelayIndicator(size: 22, otherPage: true)', 'TcSummary(', 'TcThroughput('],
    'lib/views/dashboard/widgets/service_status.dart': ['TcDelayIndicator(size: 18, otherPage: true)'],
    'lib/views/proxies/proxies.dart': ['BaseNavigator.push(context, const TcPicks())',
                                      'onPressed: () => showTcMotion(context, ref)',
                                      'tooltip: context.appLocalizations.tcResults',
                                       'onPressed: _results', 'builder: (_) => const TcResults()'],
    'lib/views/about.dart': ['tcIconAsset(ref.watch(tcCurrentIconProvider).value)', 'widget: const TcCenter()', 'TcUpdateItem(', 'FlClashCheckButton('],
    'lib/views/theme.dart': ['TcAppearanceItem(', 'TcIconSwitchItem('],
    'lib/views/backup_and_restore.dart': ['widget: const TcBackups()', '_localSnapshots(),'],
    'lib/views/tc_update.dart': ['protect(TcReason.upgrade)', 'TcRelease.check(', '.tcArchive(file.path)', 'update.matchesArchive('],
    'lib/manager/app_manager.dart': ['FlClashRelease.check(channel)'],
    'lib/providers/actions/proxies.dart': [
        'Delay test failed: ${error.runtimeType}', 'changeProxy failed: ${error.runtimeType}',
        'tcMetrics.record(', 'tcMetrics.finish()', 'tcProbeBatches(', '_manualTest(groups, page: page)',
         'Future<bool> tcTestSaved()', 'tcRecent.value = tcRecordPick(', 'tcSavedBatches(', 'result.value == -1', '.tcRetryOnce)',
        'unawaited(tcRetryFailed())', 'await _runDelayTests(batches, full: true)'],
    'lib/providers/actions/profiles.dart': ['protect(TcReason.profile)', 'validate: _guarded(profile)', '_tcImports.run(', '_tcOfferRefresh(', '_tcRefreshPicks(', 'tcSameSubscription('],
    'lib/providers/actions/scripts.dart': ['protect(TcReason.script)'],
    'lib/providers/actions/backup.dart': ['TcSnapshots(', 'safetyCopy: true', 'await capture(TcReason.restore)'],
}
TC_LOCALES = ('zh', 'en', 'ja', 'ko', 'ru', 'es', 'fr')
TC_LABELS = ('tcIconSwitch', 'tcIconNames', 'tcIconPreview', 'tcIconGroup', 'tcIconCount',
             'tcIconActive', 'tcIconReset', 'tcIconApply', 'tcIconInUse', 'tcIconFail', 'tcIconRetry',
             'tcResults', 'tcRetry', 'tcNetwork', 'tcBackups', 'tcCenter',
             'tcTestAll', 'tcCheckTc', 'tcCheckFl', 'tcAppearance', 'tcKeepThree',
             'tcAnimation', 'tcSyncMotion', 'tcMotionNames',
             'tcPins', 'tcStar', 'tcUnstar', 'tcStarHint', 'tcStarTest', 'tcRecent',
             'tcClearRecent', 'tcUnavailable', 'tcReturnPick', 'tcSubs', 'tcSubsHint',
             'tcLow', 'tcSoon', 'tcEnded', 'tcLeft', 'tcNoInfo', 'tcBudget',
             'tcLooks', 'tcSaveLook', 'tcPickLook', 'tcApplyLook', 'tcSavedLooks', 'tcUndoLook',
             'tcRetryOnce', 'tcRetryHint', 'tcFast', 'tcSteady', 'tcDelta', 'tcSpread', 'tcMedian',
             'tcPrivateCopy', 'tcPrivacyHint', 'tcTrend', 'tcOnlyBad', 'tcOnlyGood', 'tcShortcuts',
             'tcRefreshPicks', 'tcRefreshHint', 'tcProbeSkipped', 'tcAlreadyAdded', 'tcReuseOriginal',
             'tcKeyMismatch', 'tcDuplicatesSkipped', 'tcLightTest', 'tcLightHint', 'tcFirstByte', 'tcElapsed')


def require_tc_features(read):
    for rel, hooks in TC_HOOKS.items():
        text = read(rel)
        for hook in hooks:
            minimum = 2 if hook in ('validate: _guarded(profile)', 'tcMetrics.record(') else 1
            require(text.count(hook) >= minimum, f'TC feature missing from {rel}: {hook}')
        if rel == 'lib/views/tools.dart':
            require(max(text.index(hook) for hook in hooks) < text.index('if (navigation.isNotEmpty)'),
                    'Keep TC shortcuts first on the Tools page')
    for locale in TC_LOCALES:
        labels = json.loads(read(f'arb/intl_{locale}.arb'))
        names = labels.get('tcMotionNames', '').split('|')
        require(len(names) == len(set(names)) == 31 and all(x.strip() for x in names),
                f'Incomplete TC delay animation selector: {locale}')
        for key in TC_LABELS:
            require(isinstance(labels.get(key), str) and labels[key].strip(),
                    f'Missing TC {locale} label: {key}')


def verify_source(archive, version, upstream, commit):
    prefix = f"TC-{version}/"
    with zipfile.ZipFile(archive) as z:
        names = z.namelist()
        require(len(names) == len(set(names)) and
                all(n.startswith(prefix) and ".." not in Path(n).parts and "\\" not in n for n in names),
                "Unexpected source archive layout")
        meta = json.loads(z.read(prefix + "BUILD.json"))
        require((meta["version"], meta["versionCode"], meta["upstream"], meta["upstreamCommit"]) ==
                (version, serial(version), upstream, commit), "Source and release identity disagree")
        root = prefix + "app/"
        require_tc_features(lambda rel: z.read(root + rel).decode("utf-8"))
        for rel, digest in json.loads(Path(__file__).with_name("locks.json").read_text()).items():
            require(hashlib.sha256(z.read(root + rel)).hexdigest() == digest, "Source changed: " + rel)
        pubspec = z.read(root + "pubspec.yaml").decode()
        require(f"version: {version}+{serial(version)}" in pubspec.splitlines() and
                pubspec.count("build_assets: true") == 2, "Wrong source version or disabled native build")
        about = z.read(root + "lib/views/about.dart")
        require(b"TcAppearanceItem(" in z.read(root + "lib/views/theme.dart") and
                b"TcUpdateItem(" in about and b"FlClashCheckButton(" in about, "Missing TC settings entry")
        require(z.read(root + "lib/views/tc_palette.dart").count(b"  TcPalette(") == 92, "TC palettes")
    print(f"Source matched {version}, {upstream}, {commit}, TC icons, 92 themes, first-screen shortcuts, retry, diagnostics, backups and updates")


def verify_published(next_version):
    previous = "1.2." + str(serial(next_version) - BASE - 1)
    with tempfile.TemporaryDirectory() as tmp:
        def download(path, name, limit):
            out = Path(tmp) / name
            subprocess.run(["curl", "--proto", "=https", "--proto-redir", "=https", "-fsSL",
                            "--max-time", "150", "--retry", "2", "--max-filesize", str(limit),
                            "-o", str(out), f"https://github.com/{REPO}/releases/{path}/{name}"], check=True)
            return out
        info = json.loads(download("latest/download", "TC-Android.json", 16384).read_bytes())
        name = f"TC-{previous}-arm64.apk"
        require((info["version"], info["versionCode"], info["package"], info["certificateSha256"],
                 info["abi"], info["apk"]) == (previous, serial(previous), APP, CERT, "arm64-v8a", name),
                "TC release changed during build or has the wrong identity")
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
    apk = outdir / f"TC-{version}-arm64.apk"
    item = dict(package=APP, certificateSha256=CERT, abi="arm64-v8a", version=version,
                versionCode=serial(version), upstream=upstream, upstreamCommit=commit,
                sha256=sha(apk), apk=apk.name)
    (outdir / "TC-Android.json").write_text(json.dumps(item, indent=2) + "\n", encoding="utf-8")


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
        verify_source(args.src.with_name(f"TC-{args.version}-Source.zip"),
                      args.version, args.upstream, args.commit)
    verify(args.src, args.version, args.previous, signed=False)
    args.dest.mkdir(parents=True, exist_ok=True)
    final = args.dest / f"TC-{args.version}-arm64.apk"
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
