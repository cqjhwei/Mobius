"""Offline tests for release selection. No repository changes or credentials."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import patch
import zipfile
from sync import BASE_COMMIT, check, check_latest, plan, stable
from release import APP, CERT, REPO, serial


class Gates(TestCase):
    old = dict(version='1.2.2',versionCode=2026124102,upstream='v0.9.7',
               upstreamCommit=BASE_COMMIT,package=APP,certificateSha256=CERT,abi='arm64-v8a')
    now = dict(tag_name='v0.9.7',prerelease=False,draft=False)
    future = dict(tag_name='v0.9.8',prerelease=False,draft=False)

    def test_launcher_upgrade_keeps_all_old_components(self):
        from release import launcher_ids, TC_FOXES
        before = launcher_ids(serial('1.2.10'))
        after = launcher_ids(serial('1.2.11'))
        self.assertEqual(before, TC_FOXES)
        self.assertEqual(after[:len(before)], before)
        self.assertEqual(len(set(after)), 156)
        self.assertEqual(after[-1], 'voice146')

    def test_skip(self):
        self.assertEqual(plan(self.now, BASE_COMMIT, self.old),{'needed':'false'})

    def test_first_build_and_explicit_rebuild(self):
        self.assertEqual(plan(self.now, BASE_COMMIT)['version'], '1.2.3')
        self.assertEqual(plan(self.now, BASE_COMMIT, self.old, True)['code'],2026124103)

    def test_later(self):
        self.assertEqual(plan(self.future,'0'*40,self.old)['code'],2026124103)
        self.assertGreater(stable('v0.10.0'),stable('v0.9.20'))
        self.assertGreater(serial('1.2.10'),serial('1.2.9'))

    def test_bad_history(self):
        for key,value in [('package','com.follow.clash'),('certificateSha256','c'*64),
                          ('abi','arm'),('versionCode',1),('upstream','v0.9.9')]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                plan(self.future,'0'*40, dict(self.old,**{key:value}))

    def test_missing_or_buried_tc_shortcut_and_lost_hooks_stop_release(self):
        from release import TC_HOOKS, TC_LABELS, TC_LOCALES, require_tc_features
        texts = {rel: '\n'.join(hooks * 2) for rel, hooks in TC_HOOKS.items()}
        tools = 'lib/views/tools.dart'
        texts[tools] += '\nif (navigation.isNotEmpty)'
        for locale in TC_LOCALES:
            texts[f'arb/intl_{locale}.arb'] = json.dumps({
                **{
                key: '|'.join(map(str, range(31))) if key == 'mobiusMotionNames' else key
                for key in TC_LABELS},
                "mobiusTagline":"网络无界，穿梭不止。",
                "mobiusCheckApp":"Check Mobius", "mobiusCheckFl":"Check FlClash",
                "mobiusIconNames":"|".join(map(str, range(11))),
                "mobiusStarNames":"|".join(map(str, range(40))),
                "mobiusVoiceNames":"|".join(map(str, range(106))),
                "mobiusSingers":"|".join(map(str, range(7))),
            })
        require_tc_features(texts.__getitem__)
        with self.assertRaises(ValueError):
            require_tc_features(lambda path: texts[path].replace('29|30', '29|29')
                                if path == 'arb/intl_zh.arb' else texts[path])
        for rel, hooks in TC_HOOKS.items():
            for hook in hooks:
                with self.subTest(rel=rel, removed=hook), self.assertRaises(ValueError):
                    require_tc_features(lambda path: texts[path].replace(hook, '') if path == rel else texts[path])
        with self.assertRaises(ValueError):
            require_tc_features(lambda path: 'if (navigation.isNotEmpty)' + texts[path]
                                if path == tools else texts[path])
        with self.assertRaises(ValueError):
            require_tc_features(lambda path: '{}' if path == 'arb/intl_zh.arb' else texts[path])

    def test_blocked(self):
        for change in [dict(tag_name='v0.9.6'),dict(draft=True),dict(prerelease=True),
                       dict(tag_name='v0.9.8-pre.1'),dict(tag_name='v1.2.3\ncode=3')]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                plan(dict(self.future,**change),'0'*40,self.old)
        with self.assertRaises(ValueError):
            plan(self.now,'0'*40,self.old)
        with self.assertRaises(ValueError):
            serial('1.2.99999999')

    def test_manifest_and_published_assets(self):
        item = dict(self.old, apk='TC-1.2.2-arm64.apk', sha256='a' * 64)
        files = (item['apk'], 'TC-1.2.2-Source.zip', 'TC-Android.json', 'SHA256SUMS.txt')
        assets = [dict(name=f, state='uploaded', size=5, digest='sha256:' + item['sha256']) for f in files]
        latest = dict(tag_name='tc-v1.2.2', assets=assets)
        check_latest(latest, item)
        for fields in [dict(apk='bad.apk'), dict(sha256='b' * 64), dict(upstreamCommit='main')]:
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                check_latest(latest, dict(item, **fields))
        for invalid in [assets[:-1], [dict(assets[0], size=0), *assets[1:]],
                        [dict(assets[0], size=256 * 1024 * 1024 + 1), *assets[1:]],
                        [dict(assets[0], state='starter'), *assets[1:]]]:
            with self.subTest(assets=invalid), self.assertRaises(ValueError):
                check_latest(dict(latest, assets=invalid), item)

    def test_missing_baseline_and_incomplete_draft_stop_planning(self):
        for releases in [[], [dict(tag_name='tc-v1.2.3', draft=True)]]:
            with patch.dict('os.environ', GITHUB_REPOSITORY=REPO), \
                 patch('sync.api', side_effect=[self.now, {'sha': BASE_COMMIT}, releases]), \
                 self.assertRaises(ValueError):
                check()

    def test_mobius_and_legacy_manifests(self):
        from release import manifest
        with TemporaryDirectory() as tmp:
            p = Path(tmp)
            (p / "TC-1.2.9-arm64.apk").write_bytes(b"sample")
            manifest(p, "1.2.9", "v0.9.7", BASE_COMMIT)
            old = json.loads((p / "TC-Android.json").read_text())
            new = json.loads((p / "Mobius-Android.json").read_text())
            self.assertEqual(new, dict(old, apk="Mobius-1.2.9-arm64.apk"))
            self.assertEqual((p / new["apk"]).read_bytes(),(p / old["apk"]).read_bytes())
            files = [old["apk"], new["apk"], "Mobius-1.2.9-Source.zip", "TC-Android.json", "Mobius-Android.json", "SHA256SUMS.txt"]
            assets = [dict(name=k,state='uploaded',size=100,digest='sha256:'+old['sha256']) for k in files]
            release = dict(tag_name='tc-v1.2.9',assets=assets)
            check_latest(release,old)
            for item in assets:
                with self.assertRaises(ValueError):
                    check_latest(dict(release,assets=[a for a in assets if a!=item]),old)
            assets[1]['digest']='sha256:'+'0'*64
            with self.assertRaises(ValueError):
                check_latest(release,old)

    def test_mobius_only_release_and_client_path(self):
        from release import manifest
        self.assertEqual(REPO, 'cqjhwei/Mobius')
        with TemporaryDirectory() as tmp:
            p = Path(tmp)
            apk = 'Mobius-1.2.10-arm64.apk'
            (p / apk).write_bytes(b'signed sample')
            manifest(p, '1.2.10', 'v0.9.7', BASE_COMMIT)
            data = json.loads((p / 'Mobius-Android.json').read_text())
            self.assertEqual(data['apk'], apk)
            self.assertEqual(data['versionCode'], 2026124110)
            self.assertEqual(set(f.name for f in p.iterdir()), {apk, 'Mobius-Android.json'})
            names = (apk, 'Mobius-Android.json', 'Mobius-1.2.10-Source.zip', 'SHA256SUMS.txt')
            assets = [dict(name=n, state='uploaded', size=13, digest='sha256:' + data['sha256']) for n in names]
            latest = dict(tag_name='tc-v1.2.10', assets=assets)
            check_latest(latest, data)
            for wrong in (assets[1:], assets + [dict(assets[0], name='TC-1.2.10-arm64.apk')],
                          assets + [assets[0]], [dict(assets[0], digest='bad'), *assets[1:]]):
                with self.assertRaises(ValueError):
                    check_latest(dict(latest, assets=wrong), data)
            with self.assertRaises(ValueError):
                check_latest(latest, dict(data, apk='TC-1.2.10-arm64.apk'))
            with patch.dict('os.environ', GITHUB_REPOSITORY=REPO, GITHUB_OUTPUT=str(p / 'out'), FORCE='true'), \
                 patch('sync.api', side_effect=[self.now, {'sha': BASE_COMMIT}, [
                     dict(latest, draft=False, prerelease=False)], latest]), \
                 patch('sync.run', return_value=json.dumps(data)) as command:
                check()
                self.assertIn('Mobius-Android.json', command.call_args.args)
                self.assertIn('version=1.2.11', (p / 'out').read_text())

    def test_signed_apk_identity_and_signature_requirements(self):
        from release import verify
        label = "package: name='%s' versionCode='2026124103' versionName='1.2.3' \n" % APP
        info = label + "application-label:'TC'\nnative-code: 'arm64-v8a'\n"
        report = ("Verified using v2 scheme (APK Signature Scheme v2): true\n"
                  "Verified using v3 scheme (APK Signature Scheme v3): true\n"
                  "Signer #1 certificate SHA-256 digest: " + CERT + "\n")
        with TemporaryDirectory() as tmp, patch('release.ICON', hashlib.sha256(b'cat').hexdigest()):
            apk = Path(tmp) / 'test.apk'
            with zipfile.ZipFile(apk, 'w') as z:
                z.writestr("assets/flutter_assets/assets/images/icon.png", b'cat')
                for lib in ('app','flutter','concord','core_jni','concord_tsnet','native','sqlite3'):
                    z.writestr(f"lib/arm64-v8a/lib{lib}.so", bytes(1025))
            def run_check(badging=info, perms='', signer=report, prior=2026124102):
                with patch('release.run', side_effect=[badging, perms, '', signer]), patch('builtins.print'):
                    verify(apk, '1.2.3', prior)
            run_check()
            for changes in [
                    dict(badging=info.replace(APP, 'com.follow.clash')),
                    dict(badging=info.replace("'TC'", "'Other'")),
                    dict(badging=info + "application-label-zh:'Other'\n"),
                    dict(badging=info.replace('arm64-v8a','x86')),
                    dict(prior=2026124103), dict(prior=2026124101),
                    dict(perms="uses-permission: name='android.permission.CAMERA'"),
                    dict(perms="uses-permission: name='android.permission.REQUEST_INSTALL_PACKAGES'"),
                    dict(signer=report.replace(CERT, 'd' * 64)),
                    dict(signer=report.replace('v3 scheme', 'v4 scheme')),
                    dict(signer=report.replace('v2 scheme', 'v4 scheme'))]:
                with self.subTest(changes=changes), self.assertRaises(ValueError):
                    run_check(**changes)


class RetentionTests(TestCase):
    def test_every_recorded_feature_is_required_including_new_additions(self):
        from retention import compare, previous_state
        old = previous_state("1.2.9")["features"]
        compare(old, old)
        for key, entries in old.items():
            self.assertTrue(entries)
            with self.subTest(group=key), self.assertRaises(ValueError):
                compare(old, {**old, key: entries[1:]})
        for key in ("themes", "motion", "icons"):
            with self.subTest(reordered=key), self.assertRaises(ValueError):
                compare(old, {**old, key: list(reversed(old[key]))})
        more = {**old, "tests": [*old["tests"], "test/tc/addition_test.dart"]}
        compare(old, more)
        with self.assertRaises(ValueError):
            compare(more, old)

    def test_reject_unrelated_data_or_identity(self):
        from retention import previous_state, read_state, validate
        old = previous_state("1.2.9")
        validate(old["fixture"])
        for field, value in (("version", "1.2.8"), ("code", 2026124107),
                             ("identity", ["another-app"]), ("features", {}),
                             ("features", {**old["features"], "tests": []}),
                             ("fixture", {**old["fixture"], "../extra": "x"})):
            with self.subTest(field=field), self.assertRaises(ValueError):
                read_state(json.dumps({**old, field: value}), "1.2.9")

    def test_name_change_applies_only_after_the_verified_baseline(self):
        from retention import previous_state, read_state, record
        old = previous_state('1.2.9')
        self.assertEqual(old['identity'][2], 'cqjhwei/TC')
        new = record('1.2.10', old['features'], old['fixture'])
        self.assertEqual(new['identity'][2], 'cqjhwei/Mobius')
        read_state(json.dumps(new), '1.2.10')
        for state, identity in [(old, new['identity']), (new, old['identity']),
                                (new, [APP, CERT, "another/Mobius", "arm64-v8a"])]:
            with self.assertRaises(ValueError):
                read_state(json.dumps(dict(state, identity=identity)), state['version'])

    def test_load_only_matching_predecessor(self):
        from retention import STATE, previous_state
        old = previous_state("1.2.9")
        baseline = {**old, "version": "1.2.10", "code": 2026124110,
                    "identity": [APP, CERT, REPO, "arm64-v8a"]}
        def fetch(cmd, **_):
            path = Path(cmd[cmd.index("-o")+1])
            if path.name == "SHA256SUMS.txt":
                path.write_text(digest + "  Mobius-1.2.10-Source.zip\n")
            else:
                path.write_bytes(contents)
        with TemporaryDirectory() as temp, patch("retention.subprocess.run", side_effect=fetch):
            archive = Path(temp) / "previous.zip"
            with zipfile.ZipFile(archive, "w") as z:
                z.writestr("Mobius-1.2.10/" + STATE, json.dumps(baseline))
            contents = archive.read_bytes()
            digest = hashlib.sha256(contents).hexdigest()
            self.assertEqual(previous_state("1.2.10"), baseline)
            digest = "0"*64
            with self.assertRaises(ValueError):
                previous_state("1.2.10")


if __name__ == '__main__':
    main()
