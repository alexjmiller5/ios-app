import argparse
import contextlib
import importlib.util
import io
import json
import plistlib
import tempfile
import threading
import unittest
import urllib.request
import zipfile
from pathlib import Path
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location('ota_install', Path(__file__).with_name('ota-install.py'))


def load():
    module = importlib.util.module_from_spec(SPEC)
    SPEC.loader.exec_module(module)
    return module


def make_ipa(path, bundle='com.example.app', version='1.0', build='1', name='Example & Co'):
    info = plistlib.dumps({'CFBundleIdentifier': bundle, 'CFBundleShortVersionString': version,
                           'CFBundleVersion': build, 'CFBundleDisplayName': name})
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('Payload/Example.app/Info.plist', info)
        z.writestr('Payload/Example.app/Example', b'binary')
    return path


class ShelfTests(unittest.TestCase):
    def setUp(self):
        self.ota = load()
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.tmp = Path(temporary.name)
        self.www = self.tmp / 'www'
        self.base = 'https://host.example.ts.net/install'

    def add(self, now=1000.0, **kw):
        ipa = make_ipa(self.tmp / f"{kw.get('bundle', 'x')}-{kw.get('version', '1')}.ipa", **kw)
        return self.ota.add(ipa, self.www, self.base, now)

    def test_add_publishes_ipa_manifest_and_entry(self):
        entry = self.add(version='1.2')
        folder = self.www / 'com.example.app'
        self.assertTrue((folder / 'app.ipa').is_file())
        manifest = plistlib.loads((folder / 'manifest.plist').read_bytes())
        item = manifest['items'][0]
        # No query strings: iOS ignores an install link whose manifest URL carries one (the
        # phone loads the page but never fetches the manifest), so both URLs stay plain.
        self.assertEqual(item['assets'][0]['url'], f'{self.base}/com.example.app/app.ipa')
        self.assertEqual(item['metadata']['bundle-identifier'], 'com.example.app')
        self.assertEqual(item['metadata']['bundle-version'], '1.2')
        self.assertEqual(entry['title'], 'Example & Co')
        self.assertEqual([e['bundle'] for e in self.ota.entries(self.www)], ['com.example.app'])

    def test_newer_build_of_the_same_app_replaces_its_entry(self):
        self.add(now=1000.0, version='1.0')
        self.add(now=2000.0, version='1.1')
        listed = self.ota.entries(self.www)
        self.assertEqual([(e['bundle'], e['version'], e['added']) for e in listed],
                         [('com.example.app', '1.1', 2000.0)])

    def test_index_lists_every_app_newest_first_with_escaped_titles(self):
        self.add(now=1000.0, bundle='com.example.one', name='One')
        self.add(now=2000.0, bundle='com.example.two', name='Two <beta>')
        html = self.ota.render_index(self.ota.entries(self.www), self.base)
        self.assertLess(html.index('Two &lt;beta&gt;'), html.index('One'))
        self.assertEqual(html.count('itms-services://?action=download-manifest'), 2)
        self.assertIn(f'url={self.base}/com.example.two/manifest.plist">', html)
        self.assertIn('background:#0a84ff', html)
        # The build number tells two builds of one version apart on the phone.
        self.assertIn('<h2>One 1.0 (1)</h2>', html)

    def test_empty_index_says_so(self):
        self.assertIn('Nothing to install', self.ota.render_index([], self.base))

    def test_prune_drops_entries_older_than_the_ttl(self):
        self.add(now=0.0, bundle='com.example.old')
        self.add(now=100_000.0, bundle='com.example.new')
        removed = self.ota.prune(self.www, now=0.0 + self.ota.TTL + 1)
        self.assertEqual(removed, ['com.example.old'])
        self.assertFalse((self.www / 'com.example.old').exists())
        self.assertEqual([e['bundle'] for e in self.ota.entries(self.www)], ['com.example.new'])

    def test_approved_expiry_replaces_default_ttl_for_one_bundle(self):
        original = self.add(bundle='com.example.original')
        ipa = make_ipa(self.tmp / 'approved.ipa', version='1.2')
        expiry = 1000 + 3 * self.ota.TTL
        approved = self.ota.add(ipa, self.www, self.base, 1000, signing_expiry=expiry)
        self.assertEqual(approved['expires'], expiry)
        self.assertIn('1970-01-07 00:16 UTC', self.ota.render_index([approved], self.base))
        self.ota.prune(self.www, original['expires'])
        self.assertEqual([e['bundle'] for e in self.ota.entries(self.www)], ['com.example.app'])

    def test_bad_expiry_keeps_the_existing_approved_artifact(self):
        existing = self.add(version='1.2')
        ipa = make_ipa(self.tmp / 'replacement.ipa', version='1.3')
        for expiry in (999, 1000, float('nan'), float('inf')):
            with self.subTest(expiry=expiry), self.assertRaises(ValueError):
                self.ota.add(ipa, self.www, self.base, 1000, signing_expiry=expiry)
        self.assertEqual(self.ota.entries(self.www), [existing])

    def test_configured_expiry_requires_an_explicit_timezone(self):
        self.assertEqual(self.ota.configured_expiry('1970-01-02T03:00:00+03:00'), 86400)
        for expiry in ('1970-01-02', '1970-01-02T00:00:00', 'invalid'):
            with self.subTest(expiry=expiry), self.assertRaises(argparse.ArgumentTypeError):
                self.ota.configured_expiry(expiry)

    def test_withdraw_removes_only_the_named_bundle(self):
        self.add(bundle='com.example.other')
        self.add()
        self.assertTrue(self.ota.withdraw(self.www, 'com.example.app'))
        self.assertFalse(self.ota.withdraw(self.www, 'com.example.app'))
        with self.assertRaises(ValueError):
            self.ota.withdraw(self.www, '../other')
        self.assertEqual([e['bundle'] for e in self.ota.entries(self.www)], ['com.example.other'])

    def test_failed_replacement_rolls_back_the_published_artifact(self):
        existing = self.add(version='1.2')
        rename = Path.rename
        moves = 0

        def fail_publish_once(path, target):
            nonlocal moves
            moves += 1
            if moves == 2:
                raise OSError('fixture failed to publish')
            return rename(path, target)

        with patch.object(Path, 'rename', fail_publish_once), self.assertRaises(OSError):
            self.add(version='1.3')
        self.assertEqual(self.ota.entries(self.www), [existing])
        self.assertEqual([p.name for p in self.www.iterdir()], ['com.example.app'])

    def test_rejects_a_file_that_is_not_an_ipa(self):
        bogus = self.tmp / 'bogus.ipa'
        with zipfile.ZipFile(bogus, 'w') as z:
            z.writestr('readme.txt', 'no')
        with self.assertRaises(SystemExit):
            self.ota.add(bogus, self.www, self.base, 0.0)


class ServerTests(unittest.TestCase):
    def test_managed_listener_identifies_its_own_health(self):
        ota = load()
        with tempfile.TemporaryDirectory() as tmp:
            www = Path(tmp) / 'www'
            www.mkdir()
            server = ota.make_server(www, 'https://host.example.ts.net/install', 0, managed=True)
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                self.assertTrue(ota.managed_ready(f'http://127.0.0.1:{server.server_address[1]}'))
                self.assertFalse((Path(tmp) / 'config.json').exists())
            finally:
                server.shutdown()
                worker.join()
                server.server_close()

    def test_failed_cutover_restores_the_previous_target(self):
        ota = load()
        old = {'port': 51632, 'base': 'https://host.example.ts.net/install',
               'tailscale': 'tailscale', 'https_port': '443'}
        new = dict(old, port=51633)
        with tempfile.TemporaryDirectory() as tmp, patch.object(ota, 'STATE', Path(tmp)):
            config = Path(tmp) / 'config.json'
            config.write_text(json.dumps(old))
            with patch.object(ota, 'route_port', return_value=51632), \
                 patch.object(ota, 'route_install') as route, \
                 patch.object(ota, 'wait_ready', return_value=False):
                with self.assertRaises(RuntimeError):
                    ota.promote_managed(new)
            self.assertEqual([call.args[1] for call in route.call_args_list], [51633, 51632])
            self.assertEqual(json.loads(config.read_text()), old)

    def test_successful_cutover_preserves_exact_rollback_target(self):
        ota = load()
        old = {'port': 51632, 'base': 'https://host.example.ts.net/install',
               'tailscale': 'tailscale', 'https_port': '443'}
        new = dict(old, port=51633)
        with tempfile.TemporaryDirectory() as tmp, patch.object(ota, 'STATE', Path(tmp)):
            config = Path(tmp) / 'config.json'
            config.write_text(json.dumps(old))
            with patch.object(ota, 'route_port', side_effect=[51632, 51633]), \
                 patch.object(ota, 'route_install') as route, \
                 patch.object(ota, 'healthy', return_value=True), \
                 patch.object(ota, 'wait_ready', return_value=True):
                self.assertTrue(ota.promote_managed(new))
                self.assertEqual(json.loads(config.read_text())['port'], 51633)
                ota.restore_legacy()
            self.assertEqual([call.args[1] for call in route.call_args_list], [51633, 51632])
            self.assertEqual(json.loads(config.read_text()), old)

    def test_page_links_icons_served_without_publishing_an_app(self):
        ota = load()
        with tempfile.TemporaryDirectory() as tmp:
            base = 'https://host.example.ts.net/install'
            server = ota.make_server(Path(tmp) / 'www', base, 0)
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            url = f'http://127.0.0.1:{server.server_address[1]}'
            try:
                page = urllib.request.urlopen(url + '/').read().decode()
                self.assertIn(f'rel="icon" type="image/svg+xml" href="{base}/favicon.svg"', page)
                self.assertIn(f'rel="apple-touch-icon" sizes="180x180" href="{base}/apple-touch-icon.png"', page)
                with urllib.request.urlopen(url + '/favicon.svg?v=1') as response:
                    self.assertEqual(response.headers.get_content_type(), 'image/svg+xml')
                    self.assertIn(b'<svg', response.read())
                for name, size in [('apple-touch-icon.png', 180), ('icon-192.png', 192),
                                   ('icon-512.png', 512)]:
                    with urllib.request.urlopen(url + '/' + name) as response:
                        self.assertEqual(response.headers.get_content_type(), 'image/png')
                        png = response.read()
                        self.assertEqual(png[:8], b'\x89PNG\r\n\x1a\n')
                        self.assertEqual(int.from_bytes(png[16:20], 'big'), size)
                        self.assertEqual(int.from_bytes(png[20:24], 'big'), size)
                self.assertFalse((Path(tmp) / 'www').exists())
            finally:
                server.shutdown()
                worker.join()
                server.server_close()

    def test_server_serves_the_live_index_files_and_health(self):
        ota = load()
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        tmp = Path(temporary.name)
        www = tmp / 'www'
        base = 'https://host.example.ts.net/install'
        ota.add(make_ipa(tmp / 'a.ipa'), www, base, 0.0)  # already expired at serve time
        server = ota.make_server(www, base, 0)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        url = f'http://127.0.0.1:{server.server_address[1]}'
        try:
            self.assertEqual(urllib.request.urlopen(f'{url}/healthz').read(), b'ota-install')
            for asset in ('manifest.plist', 'app.ipa'):
                for method in ('GET', 'HEAD'):
                    request = urllib.request.Request(f'{url}/com.example.app/{asset}', method=method)
                    with self.subTest(asset=asset, method=method):
                        with self.assertRaises(urllib.error.HTTPError) as error:
                            urllib.request.urlopen(request)
                        with error.exception as response:
                            self.assertEqual(response.code, 404)
            self.assertIn(b'Nothing to install', urllib.request.urlopen(f'{url}/').read())
            ota.add(make_ipa(tmp / 'b.ipa', name='Fresh'), www, base, ota.time.time())
            self.assertIn(b'Fresh', urllib.request.urlopen(f'{url}/').read())
            log = io.StringIO()
            with contextlib.redirect_stderr(log):
                request = urllib.request.Request(f'{url}/com.example.app/manifest.plist?v=1',
                                                 headers={'User-Agent': 'com.apple.appstored/1.0 iOS/26.0'})
                manifest = urllib.request.urlopen(request).read()
            self.assertIn(b'software-package', manifest)
            # Each request is logged with its client, so a failed phone install shows how far it got.
            self.assertIn('GET /com.example.app/manifest.plist?v=1 200', log.getvalue())
            self.assertIn('com.apple.appstored/1.0 iOS/26.0', log.getvalue())
        finally:
            server.shutdown()
            worker.join()
            server.server_close()


if __name__ == '__main__':
    unittest.main()
