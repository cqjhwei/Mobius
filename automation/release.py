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


def verify(path, version, prior_code, signed=True):
    code = serial(version)
    require(code > prior_code >= BASE, "Refusing a non-increasing build")
    info = run("aapt2", "dump", "badging", path)
    require(info.startswith(f"package: name='{APP}' versionCode='{code}' versionName='{version}' "), "APK identity")
    require("application-label:'TC'" in info and "native-code: 'arm64-v8a'" in info, "APK name/ABI")
    require("application-debuggable" not in info and "testOnly" not in info, "Debug or test build")
    restricted = ("ACCESS_FINE_LOCATION", "ACCESS_COARSE_LOCATION", "ACCESS_BACKGROUND_LOCATION",
                  "REQUEST_INSTALL_PACKAGES", "CAMERA")
    permissions = run("aapt2", "dump", "permissions", path)
    require(not any(f"android.permission.{p}'" in permissions for p in restricted), "Unexpected permission")
    run("zipalign", "-c", "-P", "16", "4", path)
    with zipfile.ZipFile(path) as z:
        require(len(set(z.namelist())) == len(z.namelist()) and z.testzip() is None, "Invalid APK archive")
        require(hashlib.sha256(z.read("assets/flutter_assets/assets/images/icon.png")).hexdigest() == ICON,
                "TC cat icon changed")
        for lib in ("app", "flutter", "concord", "core_jni", "concord_tsnet", "native", "sqlite3"):
            require(z.getinfo(f"lib/arm64-v8a/lib{lib}.so").file_size > 1024, f"Missing library {lib}")
    if signed:
        report = run("apksigner", "verify", "--verbose", "--print-certs", path)
        found = re.findall(r"^Signer #\d+ certificate SHA-256 digest: ([0-9a-f]+)$", report, re.M)
        require(found == [CERT], "Wrong TC signer")
        for v in ("v2", "v3"):
            require(re.search(rf"Verified using {v} scheme .*: true", report), f"No {v} signature")
    print(f"{APP} {version} ({code}) {'verified' if signed else 'preflight OK'}")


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
