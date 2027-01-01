"""Check Mobius upgrades against the preceding stable release, without signing access.

The only device data used here is a synthetic example.org profile made by
upgrade_test.dart in a new temporary directory. Never use a device backup.
"""
import base64
import gzip
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import zipfile

import release

HERE = Path(__file__).resolve().parent
BOOTSTRAP = "1.2.9"
STATE = "MOBIUS-RETENTION.json"
FILES = ("preferences.json", "files/database.sqlite", "files/profiles/17.yaml",
         "files/scripts/3.js", "previous.zip")
LIMIT = 2 * 1024 * 1024


def require(ok, message):
    if not ok:
        raise ValueError("Upgrade blocked: " + message)


def read_state(text, expected):
    data = json.loads(text)
    require(data["version"] == expected and data["code"] == release.serial(expected),
            "wrong retention baseline")
    require(set(data["fixture"]) == set(FILES), "unexpected data files")
    repo = "cqjhwei/TC" if expected == BOOTSTRAP else release.REPO
    require(data["identity"] == [release.APP, release.CERT, repo, "arm64-v8a"],
            "application identity or update repository changed")
    features = data["features"]
    require(isinstance(features, dict) and all(
        isinstance(items, list) and items and all(isinstance(item, str) and item for item in items)
        for items in features.values()), "invalid feature inventory")
    floor = json.loads((HERE / "baseline-1.2.9.json").read_bytes())["features"]
    compare(floor, features)
    return data


def inventory(root):
    """Include newly added resources and tests in the next release's baseline."""
    locks = json.loads((HERE / "locks.json").read_text())
    for name, digest in locks.items():
        require(release.sha(root / name) == digest, "protected source changed: " + name)
    release.require_tc_features(lambda rel: (root / rel).read_text())
    def paths(pattern):
        return sorted(f.relative_to(root).as_posix() for f in root.glob(pattern) if f.is_file())
    features = {
        "locks": sorted(locks),
        "modules": paths("lib/**/mobius_*.dart"),
        "tests": paths("test/tc/**/*_test.dart"),
        "icons": list(release.TC_FOXES + release.EXTRA_ICONS),
        "motion": re.findall(r"^  (\w+)\(\d+\)[,;]", (root / "lib/common/mobius_motion.dart").read_text(), re.M),
        "themes": re.findall(r"^  MobiusPalette\(([^\n]+)\),", (root / "lib/views/mobius_palette.dart").read_text(), re.M),
        "hooks": sorted(f"{rel} | {s}" for rel, entries in release.TC_HOOKS.items() for s in entries),
    }
    for locale in release.TC_LOCALES:
        labels = json.loads((root / f"arb/intl_{locale}.arb").read_text())
        keys = sorted(k for k in labels if re.fullmatch("mobius[A-Z].*", k))
        require(all(isinstance(labels[k], str) and labels[k].strip() for k in keys),
                "empty feature label in " + locale)
        features["labels-" + locale] = keys
    require(len(features["motion"]) >= 31 and len(features["themes"]) >= 92 and
            len(features["tests"]) >= 17 and len(features["locks"]) >= 113,
            "incomplete Mobius inventory")
    return features


def compare(old, new):
    for group, items in old.items():
        missing = set(items) - set(new.get(group, []))
        require(not missing, f"lost {group}: {sorted(missing)[:4]}")
        if group in ("icons", "themes", "motion"):
            require(new[group][:len(items)] == items, f"{group} identifiers changed order")


def check_apk(apk, code):
    """Android keeps launcher selections by component name, not by icon file."""
    info = release.run("aapt2", "dump", "badging", apk)
    minimum = re.search(r"^(?:minSdkVersion|sdkVersion):'(\d+)'", info, re.M)
    require(minimum and 0 < int(minimum[1]) <= 24, "would exclude previously supported devices")
    manifest = release.run("aapt2", "dump", "xmltree", "--file", "AndroidManifest.xml", apk)
    require("android:sharedUserId(" not in manifest, "unexpected shared UID")
    aliases = {}
    for chunk in manifest.split("E: activity-alias (")[1:]:
        attrs = dict(re.findall(r'android:(\w+)\(0x[\da-f]+\)=("[^"]+"|true|false|@0x[\da-f]+)',chunk.split('E: intent-filter')[0]))
        name = attrs["name"].strip('"')
        require(name not in aliases and attrs["exported"] == "true" and
                attrs["targetActivity"] == '"com.follow.clash.MainActivity"' and
                "android.intent.category.LAUNCHER" in chunk and "android.intent.action.MAIN" in chunk,
                "invalid launcher: " + name)
        aliases[name] = attrs["enabled"] == "true"
    expected = {release.APP + ".launcher." + icon: icon == "classic"
                for icon in ("classic", *release.launcher_ids(code))}
    require(aliases == expected, "launcher names or default changed")
    with zipfile.ZipFile(apk) as z:
        app = z.read("lib/arm64-v8a/libapp.so")
        for text in ("网络无界，穿梭不止。", "图标切换", "检查 Mobius 更新", "Mobius-Android.json"):
            require(text.encode("utf-16le") in app or text.encode() in app, "missing " + text)
    print("Checked minimum Android version, Mobius label, updates and", len(aliases), "launcher entries")


def capture(directory):
    sample = {}
    for name in FILES:
        path = directory / name
        require(path.resolve().is_relative_to(directory.resolve()) and not path.is_symlink(),
                "unexpected fixture path")
        data = path.read_bytes()
        require(0 < len(data) < LIMIT, "unexpected sample size")
        sample[name] = base64.b64encode(gzip.compress(data, mtime=0)).decode("ascii")
    validate(sample)
    return sample


def unpack(s):
    with gzip.GzipFile(fileobj=io.BytesIO(base64.b64decode(s, validate=True))) as stream:
        data = stream.read(LIMIT + 1)
    require(0 < len(data) <= LIMIT, "oversized fixture")
    return data


def validate(sample):
    require(set(sample) == set(FILES), "unexpected test payload")
    db = unpack(sample["files/database.sqlite"])
    require(b'https://example.org/demo.yaml' in db and db.startswith(b'SQLite format 3'), "test database")
    require(unpack(sample["files/scripts/3.js"]) == b'function main(config) { return config; }', "test script")
    require(unpack(sample["files/profiles/17.yaml"]) == b'proxies: []\nrules: [MATCH,DIRECT]\n', "test profile")
    with zipfile.ZipFile(io.BytesIO(unpack(sample["previous.zip"]))) as z:
        require(sorted(z.namelist()) == ["config.json", "database.sqlite", "profiles/17.yaml", "scripts/3.js"]
                and sum(i.file_size for i in z.infolist()) < LIMIT,
                "unexpected entries in test backup")
        for name in ["profiles/17.yaml", "scripts/3.js"]:
            require(z.read(name) == unpack(sample["files/" + name]), "backup contents")


def run_phase(app, directory, phase):
    env = dict(os.environ, MOBIUS_TEST_HOME=str(directory.resolve()), PHASE=phase)
    subprocess.run(["flutter", "test", "--no-pub", "--reporter=expanded", ".dart_tool/upgrade_test.dart"],
                   env=env, cwd=app, check=True, timeout=240)


def exercise(app, old):
    validate(old)
    test = app / ".dart_tool/upgrade_test.dart"
    require(not test.exists() and not test.is_symlink(), "unexpected existing test file")
    shutil.copyfile(HERE / "upgrade_test.dart", test)
    try:
        with tempfile.TemporaryDirectory(prefix="mobius-regression-") as tmp:
            home = Path(tmp) / "updated"
            clean = Path(tmp) / "restored"
            fresh = Path(tmp) / "fresh"
            for name in FILES:
                target = home / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(unpack(old[name]))
            clean.mkdir()
            shutil.copyfile(home / "previous.zip", clean / "previous.zip")
            run_phase(app, home, "upgrade")
            run_phase(app, home, "relaunch")
            run_phase(app, clean, "backup")
            run_phase(app, fresh, "write")
            return capture(fresh)
    finally:
        test.unlink(missing_ok=True)


def previous_state(version):
    # The first Mobius release predates embedded baselines.
    if version == BOOTSTRAP:
        return read_state((HERE / "baseline-1.2.9.json").read_bytes(), version)
    release.serial(version)
    name = f"Mobius-{version}-Source.zip"
    with tempfile.TemporaryDirectory() as temp:
        def get(file, cap):
            dst = Path(temp) / file
            url = f"https://github.com/{release.REPO}/releases/download/tc-v{version}/{file}"
            subprocess.run(["curl", "--proto", "=https", "--proto-redir", "=https", "-fsSL",
                            "--retry", "3", "--max-time", "180", "--max-filesize", str(cap),
                            "-o", str(dst), url], check=True)
            return dst
        sums = get("SHA256SUMS.txt", 8192).read_text().splitlines()
        path = get(name, 256 * 1024 * 1024)
        require(f"{release.sha(path)}  {name}" in sums, "previous source checksum")
        with zipfile.ZipFile(path) as z:
            entry = f"Mobius-{version}/{STATE}"
            require(z.namelist().count(entry) == 1 and z.getinfo(entry).file_size < LIMIT, "missing retention data")
            # Only the fixed JSON entry is read. No previous code is imported or extracted.
            return read_state(z.read(entry), version)


def record(version, features, sample):
    return dict(version=version, code=release.serial(version),
                identity=[release.APP, release.CERT, release.REPO, "arm64-v8a"],
                features=features, fixture=sample)


def prepare(app, dest, version):
    previous = f"1.2.{release.serial(version) - release.BASE - 1}"
    prior = previous_state(previous)
    current = inventory(app)
    compare(prior["features"], current)
    sample = exercise(app, prior["fixture"])
    result = record(version, current, sample)
    text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    require(len(text.encode()) < LIMIT, "retention data size")
    dest.write_text(text)
    print(f"Verified {previous} -> {version}: upgrade, restart, backup, required features and tests")


if __name__ == "__main__":
    prepare(Path("app"), Path("dist") / STATE, os.environ["TC_VERSION"])
