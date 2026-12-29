"""Historical 1.2.2 bootstrap for the owner of cqjhwei/Mobius. Requires gh, git and Python 3.10+."""
from __future__ import annotations

import argparse
import base64
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile
import time

from release import APP, CERT, KEYFILE_SHA, REPO, require, sha

HERE = Path(__file__).resolve().parents[1]
PUBLIC = ('LICENSE','README.md','.gitattributes','.gitignore','.github/workflows/tc.yml',
          'automation/sync.py','automation/source.py','automation/release.py',
          'automation/locks.json','automation/icon.sha256','automation/tc.patch',
          'automation/test_gates.py','automation/build.sh','automation/deploy.py')
APK = 'TC-1.2.2-arm64.apk'
SOURCE = 'TC-1.2.2-Source.zip'
APK_SHA = '5a3437da61b0937a6201549c3c39827612afe5a0d4f7c64b6b66689050614786'


def call(*args, cwd=None, data=None):
    return subprocess.run(list(map(str,args)),check=True,cwd=cwd,input=data,
                          stdout=subprocess.PIPE).stdout.decode('utf-8').strip()


def make_repo(tmp):
    for name in PUBLIC:
        src = HERE / name
        require(not src.is_symlink() and src.resolve().is_relative_to(HERE), 'Unexpected source location')
        dest = tmp / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src,dest)
    call('git','init','-q','-b','main',cwd=tmp)
    call('git','-c','core.autocrlf=false','add','-f','--',*PUBLIC,cwd=tmp)
    require(set(call('git','ls-files',cwd=tmp).splitlines())==set(PUBLIC),'Unexpected tracked files')
    call('git','-c','user.name=cqjhwei','-c','user.email=cqjhwei@users.noreply.github.com',
         '-c','commit.gpgSign=false','commit','-q','-m','build: publish TC Android customization and release workflow',cwd=tmp)
    return call('git','rev-parse','HEAD',cwd=tmp)


def assets(output, apk, source):
    require(sha(apk)==APK_SHA,'Wrong APK. Use the signed 1.2.2 APK from this handover.')
    with zipfile.ZipFile(source) as z:
        require(z.testzip() is None, 'Bad source archive')
        build = json.loads(z.read('TC-1.2.2/BUILD.json'))
        require(build['version']=='1.2.2' and build['versionCode']==2026124102, 'Source mismatch')
        for name in PUBLIC:
            require(z.read('TC-1.2.2/'+name)==(HERE/name).read_bytes(),'Kit and source differ: '+name)
        require(not any(Path(p).name in {'TC-Next.p12','TC-Next-Recovery.txt','store.pass'} for p in z.namelist()),
                'Private files detected')
    output.mkdir(parents=True,exist_ok=True)
    for f,name in ((apk,APK),(source,SOURCE)):
        shutil.copyfile(f,output/name)
    item = dict(package=APP,certificateSha256=CERT,abi='arm64-v8a',version='1.2.2',
                versionCode=2026124102,upstream='v0.9.7',upstreamCommit='d488ab617865816df06690b39a98f5a14c9b7f46',
                sha256=APK_SHA,apk=APK)
    manifest = output/'TC-Android.json'
    manifest.write_bytes((json.dumps(item,indent=2)+'\n').encode())
    sums = ''.join(f'{sha(output/n)}  {n}\n' for n in (APK,SOURCE,manifest.name))
    (output/'SHA256SUMS.txt').write_bytes(sums.encode())


def deploy(repo, commit, output, key, password):
    require(call('gh','api','user','--jq','.login').lower()=='cqjhwei','Log in to GitHub as cqjhwei')
    # Creation must succeed. Never overwrite, adopt, or add secrets to an existing repository.
    call('gh','repo','create',REPO,'--public','--disable-wiki','--description',
         'Mobius Android · ARM64 · 基于 FlClash 的个人定制版')
    remote = 'https://github.com/'+REPO+'.git'
    call('git','-c','credential.helper=','-c','credential.helper=!gh auth git-credential',
         'push',remote,'HEAD:refs/heads/main',cwd=repo)
    api = 'repos/'+REPO
    head = call('gh','api',api+'/commits/main','--jq','.sha')
    require(head==commit,'Check new repository HEAD before configuring secrets')
    settings=json.loads(call('gh','api',api))
    require(not settings['private'] and settings['owner']['login'].lower()=='cqjhwei','Unexpected repository')
    if settings['default_branch']!='main':
        call('gh','api','-X','PATCH',api,'-f','default_branch=main')
    env = api+'/environments/tc-signing'
    policy = {'deployment_branch_policy':{'protected_branches':False,'custom_branch_policies':True}}
    call('gh','api','-X','PUT',env,'--input','-',data=json.dumps(policy).encode())
    call('gh','api','-X','POST',env+'/deployment-branch-policies','-f','name=main','-f','type=branch')
    for name, secret in (('TC_P12_BASE64',base64.b64encode(key)),('TC_STORE_PASSWORD',password)):
        call('gh','secret','set',name,'--repo',REPO,'--env','tc-signing',data=secret)
    call('gh','release','create','tc-v1.2.2','--repo',REPO,'--target',commit,'--latest',
         '--title','TC 1.2.2 · Android ARM64',
         '--notes','基于 FlClash v0.9.7。手动全测覆盖所有节点，关于页提供更新检查。请保留已安装的 TC，选择更新。完整源码见 Source.zip。',
         *(output/name for name in (APK,SOURCE,'TC-Android.json','SHA256SUMS.txt')))
    latest=json.loads(call('gh','api',api+'/releases/latest'))
    actual = {a['name']:a.get('digest') for a in latest['assets']}
    for f in output.iterdir():
        require(actual.get(f.name)=='sha256:'+sha(f),'Published asset mismatch: '+f.name)
    call('gh','variable','set','TC_ENABLED','--body','1','--repo',REPO)
    for attempt in range(6):
        if attempt:
            time.sleep(5)
        try:
            call('gh','workflow','run','tc.yml','--repo',REPO,'--ref','main','-f','rebuild=false')
            break
        except subprocess.CalledProcessError:
            if attempt==5:
                raise
    print('https://github.com/'+REPO+'/releases/tag/tc-v1.2.2')


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--files',type=Path,default=HERE.parent,help='Directory holding the original downloads')
    parser.add_argument('--publish',action='store_true',help='Create the public repository, configure secrets and publish')
    args=parser.parse_args()
    base=args.files.resolve()
    os.environ['GH_HOST']='github.com'
    os.environ['GIT_TERMINAL_PROMPT']='0'
    with tempfile.TemporaryDirectory(prefix='tc-setup-') as d:
        repo=Path(d)/'repo'
        output=Path(d)/'assets'
        commit=make_repo(repo)
        assets(output,base/APK,base/SOURCE)
        if not args.publish:
            print('Local checks passed. No network calls or secrets used.')
            return
        key=base/'TC-Next.p12'
        password=(base/'TC-Next-Recovery.txt').read_bytes().strip()
        require(sha(key)==KEYFILE_SHA and len(password)==64,'Incorrect key or password file')
        if shutil.which('keytool'):
            call('keytool','-list','-alias','tcnext','-keystore',key,'-storepass:file',base/'TC-Next-Recovery.txt')
        deploy(repo,commit,output,key.read_bytes(),password)


if __name__=='__main__':
    main()
