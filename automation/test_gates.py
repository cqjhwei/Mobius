"""Offline tests for release selection. No repository changes or credentials."""
from unittest import TestCase, main
from sync import BASE_COMMIT, plan, stable
from release import APP, CERT, serial


class Gates(TestCase):
    old = dict(version='1.2.2',versionCode=2026124102,upstream='v0.9.7',
               upstreamCommit=BASE_COMMIT,package=APP,certificateSha256=CERT,abi='arm64-v8a')
    now = dict(tag_name='v0.9.7',prerelease=False,draft=False)
    future = dict(tag_name='v0.9.8',prerelease=False,draft=False)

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

    def test_blocked(self):
        for change in [dict(tag_name='v0.9.6'),dict(draft=True),dict(prerelease=True),
                       dict(tag_name='v0.9.8-pre.1'),dict(tag_name='v1.2.3\ncode=3')]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                plan(dict(self.future,**change),'0'*40,self.old)
        with self.assertRaises(ValueError):
            plan(self.now,'0'*40,self.old)
        with self.assertRaises(ValueError):
            serial('1.2.99999999')


if __name__ == '__main__':
    main()
