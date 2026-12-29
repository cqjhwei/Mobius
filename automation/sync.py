"""Select an upstream stable release, then apply the Mobius overlay in a clean tree."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess

from release import APP, CERT, REPO, require, release_brand, require_tc_features, run, serial, sha

HERE = Path(__file__).resolve().parent
UPSTREAM = 'concord-net/FlClash'
UPSTREAM_FLOOR = 'v0.9.7'
INITIAL = '1.2.2'
BASE_COMMIT = 'd488ab617865816df06690b39a98f5a14c9b7f46'


def stable(tag):
    require(isinstance(tag, str) and re.fullmatch(r'v[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,8}', tag), 'Invalid stable tag')
    return tuple(map(int, tag[1:].split('.')))


def plan(upstream, commit, previous=None, force=False):
    require(not upstream.get('draft', True) and not upstream.get('prerelease', True), 'Not a stable upstream release')
    tag = upstream['tag_name']
    require(stable(tag) >= stable(UPSTREAM_FLOOR), 'Upstream rollback')
    require(re.fullmatch('[a-f0-9]{40}', commit), 'Invalid commit')
    if tag == UPSTREAM_FLOOR:
        require(commit == BASE_COMMIT, 'Upstream baseline tag was moved')
    last = INITIAL
    if previous is not None:
        last = previous['version']
        require(previous['package'] == APP and previous['certificateSha256'] == CERT and
                previous['abi'] == 'arm64-v8a' and previous['versionCode'] == serial(last) >= serial(INITIAL),
                'Unrecognized previous release')
        prev = previous['upstream']
        require(stable(tag) >= stable(prev), 'Upstream version moved backwards')
        if tag == prev:
            require(previous['upstreamCommit'] == commit, 'Released upstream tag was moved')
            if not force:
                return {'needed': 'false'}
    # The local 1.2.2 APK may already be installed, even on a new GitHub repository.
    version = '1.2.' + str(int(last.split('.')[-1]) + 1)
    return dict(needed='true', upstream=tag, commit=commit, version=version,
                code=serial(version), previous=serial(last))


def api(endpoint):
    return json.loads(run('gh', 'api', endpoint))


def check_latest(latest, previous):
    version = previous['version']
    serial(version)
    require(latest['tag_name'] == 'tc-v' + version, 'Tag and manifest disagree')
    brand = release_brand(version)
    apk = f'{brand}-{version}-arm64.apk'
    require(previous.get('apk') == apk and re.fullmatch('[a-f0-9]{64}', previous.get('sha256', '')),
            'Invalid APK name or digest in update manifest')
    require(re.fullmatch('[a-f0-9]{40}', previous.get('upstreamCommit', '')), 'Invalid previous source revision')
    assets = {a['name']: a for a in latest['assets'] if a['state'] == 'uploaded' and a['size'] > 0}
    names = {apk, f'{brand}-Android.json', 'SHA256SUMS.txt'}
    if brand == 'Mobius':
        names.add(f'Mobius-{version}-Source.zip')
        require({a['name'] for a in latest['assets']} == names and len(latest['assets']) == len(names),
                'Unexpected or duplicate Mobius assets')
    elif version == '1.2.9':
        official = f'Mobius-{version}-arm64.apk'
        names.update({official, 'Mobius-Android.json', f'Mobius-{version}-Source.zip'})
        require(official in assets and apk in assets and
                assets[official]['size'] == assets[apk]['size'] and
                assets[official].get('digest') == 'sha256:' + previous['sha256'],
                'Mobius update and compatibility build differ')
    else:
        names.add(f'TC-{version}-Source.zip')
    require(names <= assets.keys(),
            'Latest release is incomplete')
    require(assets[apk]['size'] <= 256 * 1024 * 1024 and
            assets[apk].get('digest') == 'sha256:' + previous['sha256'], 'Published APK and manifest disagree')


def check():
    require(os.environ['GITHUB_REPOSITORY'] == REPO, 'Unexpected repository')
    upstream = api(f'repos/{UPSTREAM}/releases/latest')
    tag = upstream['tag_name']
    stable(tag)
    commit = api(f'repos/{UPSTREAM}/commits/{tag}')['sha']
    releases = api(f'repos/{REPO}/releases?per_page=100')
    require(not any(r['draft'] and r['tag_name'].startswith('tc-v') for r in releases),
            'Resolve an incomplete Mobius draft before retrying')
    published = [r for r in releases if not r['draft'] and not r['prerelease']]
    require(published, 'No published Mobius baseline. Restore the last verified release first.')
    latest = api(f'repos/{REPO}/releases/latest')
    require(re.fullmatch(r'tc-v1\.2\.[1-9][0-9]{0,7}', latest['tag_name']), 'Unexpected latest tag')
    filename = release_brand(latest['tag_name'][4:]) + '-Android.json'
    previous = json.loads(run('gh', 'release', 'download', latest['tag_name'],
                              '--repo', REPO, '--pattern', filename, '--output', '-'))
    check_latest(latest, previous)
    require(all(re.fullmatch(r'tc-v1\.2\.\d+', r['tag_name']) and
                serial(r['tag_name'][4:]) <= serial(previous['version']) for r in published),
            'Unexpected release or nonmonotonic tags')
    result = plan(upstream, commit, previous, os.environ.get('FORCE') == 'true')
    with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as f:
        for key, val in result.items():
            print(f'{key}={val}', file=f)
    print(json.dumps(result))


def configure(root, version, repo=REPO):
    require(repo == REPO, 'Wrong repository')
    code = serial(version)
    subprocess.run(['git', 'apply', '--3way', '--index', str(HERE / 'tc.patch')], cwd=root, check=True)
    for rel, expected in json.loads((HERE / 'locks.json').read_text()).items():
        require(sha(root / rel) == expected, 'Changed protected file: ' + rel)
    require_tc_features(lambda rel: (root / rel).read_text(encoding='utf-8'))
    gradle = (root / 'android/app/build.gradle.kts').read_text()
    require(f'applicationId = "{APP}"' in gradle and 'signingConfigs.getByName("debug")' not in gradle,
            'Gradle signing or package changed')
    pub = root / 'pubspec.yaml'
    data, n = re.subn(r'(?m)^version: [^\n]+$', f'version: {version}+{code}', pub.read_text())
    require(n == 1 and data.count('build_assets: true') == 2, 'Review new build hooks')
    pub.write_text(data)
    pins = (root / '.github/workflows/build.yaml').read_text()
    android = (root / 'android/gradle/libs.versions.toml').read_text()
    def pin(name, pattern, content):
        matched = re.search(rf'''(?m)^ *{name} *[:=] *['"]?({pattern})['"]? *$''', content)
        require(matched is not None, 'Missing pinned ' + name)
        return matched[1]
    values = dict(
        flutter=pin('FLUTTER_VERSION',r'\d+\.\d+\.\d+',pins),
        go=pin('GO_VERSION',r'\d+\.\d+\.\d+',pins),
        ca=pin('CA_BUNDLE',r'cacert-\d{4}-\d{2}-\d{2}\.pem',pins),
        digest=pin('CA_BUNDLE_SHA256',r'[0-9a-f]{64}',pins),
        sdk=pin('compileSdk',r'\d{2}',android),
        ndk=pin('ndkVersion',r'\d+\.\d+\.\d+',android),
    )
    require("toolchain go" + values['go'] + "\n" in (root/'concord/crates/tsnet/go/go.mod').read_text(), 'Go pin mismatch')
    return values


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('command',choices=['apply','plan'])
    args = ap.parse_args()
    if args.command == 'plan':
        check()
        return
    repo = Path('app').resolve()
    require(run('git','-C',repo,'rev-parse','HEAD').strip() == os.environ['UP_SHA'], 'Unexpected checkout')
    values = configure(repo,os.environ['TC_VERSION'],os.environ['GITHUB_REPOSITORY'])
    with open(os.environ['GITHUB_OUTPUT'],'a',encoding='utf-8') as output:
        for k,v in values.items():
            print(f'{k}={v}', file=output)


if __name__ == '__main__':
    main()
