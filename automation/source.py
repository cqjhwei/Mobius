"""Produce a source archive from tracked project files, without build credentials."""
from pathlib import Path
import json
import os
import re
import subprocess
import zipfile

from release import require, serial, verify_source

FORBID = {'.git','.gradle','.dart_tool','.claude','.codex','.run','.gemini','.zed',
          '.idea','.vscode','.codegraph','__pycache__','ephemeral','.plugin_symlinks',
          'local.properties','.mcp.json','opencode.jsonc','.flutter-plugins-dependencies',
          'GeneratedPluginRegistrant.java','.env','env.json','key.properties','.tc-signing',
          '.flutter-plugins','.DS_Store'}


def tracked(root):
    files = subprocess.check_output(['git','-C',str(root),'ls-files','-z'])
    for raw in files.split(b'\0'):
        if raw:
            yield Path(raw.decode('utf-8'))


def entries(root):
    for folder in ('','concord','plugins/prism_ui'):
        for rel in tracked(root/folder):
            target = Path(folder)/rel
            if target in (Path('concord'),Path('plugins/prism_ui')):
                continue
            if FORBID.intersection(target.parts) or target.parts[0] in ('build','dist'):
                continue
            path = root / target
            if path.is_symlink():
                require(path.resolve().is_relative_to(root.resolve()), 'Unexpected source symlink')
                if not path.is_file():
                    continue
            require(path.is_file(),f'Missing source {target}')
            require(path.resolve().is_relative_to(root.resolve()), 'Unexpected source path')
            if path.suffix.lower() in {'.p12','.jks','.pfx','.keystore','.pass','.apk','.aab','.pyc'}:
                require(target.as_posix().startswith('concord/vendor/boring/test/') and
                        path.name in ('cms.p12','identity.p12','keystore-empty-chain.p12'),
                        f'Unexpected artifact {target}')
            require(not re.search(r'(?i)TC-(Next|TestKey|.*Recovery)',path.name),'Private signing material')
            yield path, target


def package(root, kit, dest, version, tag, commit, native):
    root = Path(root)
    prefix = f'Mobius-{version}/'
    meta = dict(version=version, versionCode=serial(version), upstream=tag, upstreamCommit=commit,
                native=native, submodules={})
    with zipfile.ZipFile(dest,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        for f, relative in entries(root):
            z.write(f,prefix+'app/'+relative.as_posix())
        for name in ('concord','plugins/prism_ui'):
            if native == 'source':
                meta['submodules'][name] = subprocess.check_output(
                    ['git','-C',str(root/name),'rev-parse','HEAD'],text=True).strip()
            else:
                meta['submodules'][name] = {'concord':'75f4014f32e149732979cf167485820199263400',
                                           'plugins/prism_ui':'c661c8040033daac613f12e8bedae0f4d061e69f'}[name]
        for f in sorted(Path(kit).rglob('*')):
            rel = f.relative_to(kit)
            if not f.is_file() or FORBID.intersection(rel.parts):
                continue
            if rel.parts[0] not in {'.github','automation','README.md','LICENSE','.gitignore','.gitattributes'}:
                continue
            allowed = f.suffix in ('.md','.py','.sh','.yml','.patch','.json','.sha256','')
            require((allowed or rel.as_posix() == 'automation/upgrade_test.dart') and not f.is_symlink(),
                    'Unrecognized kit file')
            z.write(f,prefix+rel.as_posix())
        if serial(version) > serial('1.2.9'):
            from retention import STATE, read_state, validate
            snapshot = Path(dest).with_name(STATE)
            require(snapshot.is_file() and not snapshot.is_symlink(), 'Missing upgrade test results')
            evidence = snapshot.read_bytes()
            validate(read_state(evidence, version)['fixture'])
            z.writestr(prefix+STATE, evidence)
        z.writestr(prefix+'BUILD.json',json.dumps(meta,indent=2)+'\n')
    with zipfile.ZipFile(dest) as z:
        require(z.testzip() is None and len(set(z.namelist())) == len(z.namelist()),'Bad source archive')
        for rel in ('app/lib/main.dart','app/lib/views/mobius_update.dart','app/assets/images/icon.png',
                    'app/CONTRIBUTING.md' if (root/'CONTRIBUTING.md').exists() else 'app/LICENSE',
                    'app/plugins/prism_ui/pubspec.yaml','app/concord/Cargo.toml','app/concord/assets/ca-certificates.crt',
                    'app/test/tc/probe_scope_test.dart','app/test/tc/brand_test.dart','app/android/app/build.gradle.kts',
                    'automation/tc.patch','.github/workflows/tc.yml','README.md'):
            require(z.getinfo(prefix+rel).file_size>0,'Missing '+rel)
        require(f'version: {version}+{serial(version)}' in z.read(prefix+'app/pubspec.yaml').decode(),'Wrong source version')
        print(f'{dest}: {len(z.namelist())} files, verified')
    if native == 'source':
        verify_source(dest, version, tag, commit)


if __name__ == '__main__':
    version = os.environ['TC_VERSION']
    package(Path('app'),Path('.'),Path(f'dist/Mobius-{version}-Source.zip'),version,
            os.environ['UP_TAG'],os.environ['UP_SHA'],'source')
