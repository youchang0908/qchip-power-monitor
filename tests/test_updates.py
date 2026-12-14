import hashlib
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import build_opener, ProxyHandler, Request
from zipfile import ZipFile

from service import make_server
from updates import EXECUTABLE, PRODUCT, REPOSITORY, GitHub, LATEST, LEGACY_API, UpdateError, UpdateManager, parse_release, sha256
from installer.package_zip import release_metadata


class Fixture:
    def __init__(self, version='0.10.0', unexpected_file=False, bad_exe_hash=False):
        name = f'Qchip-Power-Monitor-{version}-Windows-x64'
        buffer = io.BytesIO()
        self.binary = b'Power Monitor fixture'
        digest = hashlib.sha256(self.binary).hexdigest()
        metadata = dict(product=PRODUCT, version=version, sha256='a' * 64 if bad_exe_hash else digest)
        with ZipFile(buffer, 'w') as package:
            for file in ['Install.cmd', 'Install.ps1', '安装说明.txt']:
                package.writestr(name + '/' + file, 'never executed')
            package.writestr(name + '/PACKAGE.json', json.dumps(metadata))
            package.writestr(name + '/' + EXECUTABLE, self.binary)
            if unexpected_file:
                package.writestr('../escape', b'')
        self.payload = buffer.getvalue()
        self.asset = dict(name=name + '.zip', state='uploaded', digest='sha256:' + hashlib.sha256(self.payload).hexdigest(),
                          size=len(self.payload), browser_download_url=f'https://github.com/{REPOSITORY}/releases/download/v{version}/{name}.zip')
        self.data = dict(tag_name='v' + version, draft=False, prerelease=False, assets=[self.asset])

    def latest(self):
        return parse_release(self.data)

    def download(self, release, path):
        path.write_bytes(self.payload)


class UpdateTests(unittest.TestCase):
    def test_no_account_for_public_check_and_update(self):
        source = Fixture()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / source.asset['name']
            archive.write_bytes(source.payload)
            data = release_metadata('0.10.0', archive)
            self.assertEqual(data, source.data)
            requests = []
            def fetch(url, timeout):
                requests.append(url)
                return io.BytesIO(source.payload if url == source.asset['browser_download_url'] else json.dumps(data).encode())
            with patch('updates.public_fetch', side_effect=fetch), patch('subprocess.Popen', side_effect=AssertionError):
                manager = UpdateManager(root / 'programs', GitHub(), current='0.2.0')
                self.assertTrue(manager.request('check', {})['available'])
                self.assertEqual(manager.request('install', {'version':'0.10.0'})['status'], 'restarting')
                self.assertEqual(manager.pending.executable.read_bytes(), source.binary)
            self.assertEqual(requests, [LATEST, LATEST, source.asset['browser_download_url']])
            self.assertEqual(LATEST, f'https://github.com/{REPOSITORY}/releases/latest/download/power-monitor.json')

    def test_fallback_only_on_missing_manifest(self):
        source = Fixture()
        missing = HTTPError(LATEST, 404, 'Not Found', {}, io.BytesIO())
        with patch('updates.public_fetch', side_effect=[missing, io.BytesIO(json.dumps(source.data).encode())]) as fetch:
            self.assertEqual(GitHub().latest(), source.latest())
            self.assertEqual(fetch.call_args.args[0], LEGACY_API)
        with patch('updates.public_fetch', side_effect=HTTPError(LATEST, 403, 'Forbidden', {}, io.BytesIO())) as fetch:
            with self.assertRaisesRegex(UpdateError, '限制访问'):
                GitHub().latest()
            self.assertEqual(fetch.call_count, 1)
        with patch('updates.public_fetch', return_value=io.BytesIO(b'{}')) as fetch:
            with self.assertRaises(UpdateError):
                GitHub().latest()
            self.assertEqual(fetch.call_count, 1)

    def test_stable_release_identity_and_version_order(self):
        source = Fixture()
        self.assertTrue(source.latest().newer_than('0.9.99'))
        self.assertFalse(source.latest().newer_than('1.0.0'))
        for change in [dict(tag_name='v0.2.0-rc1'), dict(tag_name='v00.10.0'), dict(draft=True),
                       dict(prerelease=True), dict(assets=[]), dict(assets=[source.asset] * 2)]:
            with self.assertRaises(UpdateError):
                parse_release({**source.data, **change})
        for change in [dict(browser_download_url='https://example.invalid/x'), dict(digest=None), dict(size=-1),
                       dict(size=1024**3), dict(state='new')]:
            with self.assertRaises(UpdateError):
                parse_release({**source.data, 'assets': [{**source.asset, **change}]})

    def test_no_install_until_checked_and_no_downgrade(self):
        with tempfile.TemporaryDirectory() as tmp:
            for current in ['0.10.0', '1.0.0']:
                manager = UpdateManager(Path(tmp), Fixture(), current)
                self.assertFalse(manager.request('check', {})['available'])
                with self.assertRaises(UpdateError):
                    manager.request('install', {'version': '0.10.0'})
            manager = UpdateManager(Path(tmp), Fixture(), '0.9.0')
            with self.assertRaises(UpdateError):
                manager.request('install', {'version': '0.10.0'})
            manager.request('check', {})
            manager.github.asset['digest'] = 'sha256:' + '1' * 64
            with self.assertRaises(UpdateError):
                manager.request('install', {'version': '0.10.0'})
            self.assertIsNone(manager.pending)
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_bad_archives_and_conflicts_preserve_old_exe(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            existing = root / '0.10.0' / EXECUTABLE
            existing.parent.mkdir()
            existing.write_bytes(b'local copy')
            corrupted = Fixture()
            corrupted.payload = b'X' + corrupted.payload[1:]
            for source in [Fixture(unexpected_file=True), Fixture(bad_exe_hash=True), corrupted, Fixture()]:
                manager = UpdateManager(root, source, '0.9.0')
                manager.request('check', {})
                with self.assertRaises(UpdateError):
                    manager.request('install', {'version': '0.10.0'})
                self.assertIsNone(manager.pending)
                self.assertEqual(existing.read_bytes(), b'local copy')
                self.assertEqual(list(root.iterdir()), [existing.parent])

    def test_local_authenticated_install_and_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = Fixture()
            server = make_server(0, root / 'profile', True)
            server.updates = UpdateManager(root / 'versions', source, '0.9.1')
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f'http://127.0.0.1:{server.server_port}'
            opener = build_opener(ProxyHandler({}))

            def request(action, body, token, origin=base):
                headers = {'Origin': origin, 'Content-Type': 'application/json', 'X-Qchip-Token': token}
                call = Request(base + '/api/power/v1/update/' + action, headers=headers, data=json.dumps(body).encode())
                with opener.open(call, timeout=3) as response:
                    return json.load(response)

            try:
                for token, origin in [('', base), (server.token, 'https://example.invalid')]:
                    with self.assertRaises(HTTPError) as err:
                        request('check', {}, token, origin)
                    self.assertEqual(err.exception.code, 403)
                self.assertTrue(request('check', {}, server.token)['available'])
                with self.assertRaises(HTTPError):
                    request('install', {'version': '0.10.0', 'url': 'other'}, server.token)
                self.assertEqual(request('install', {'version': '0.10.0'}, server.token), {'status': 'restarting'})
                thread.join(timeout=3)
                self.assertFalse(thread.is_alive())
                installed = server.updates.pending
                self.assertEqual(installed.executable.read_bytes(), source.binary)
                self.assertEqual(sha256(installed.executable), installed.digest)
                with self.assertRaises(UpdateError):
                    server.updates.request('install', {'version': installed.version})
            finally:
                server.shutdown()
                server.server_close()

    def test_check_only_mode_and_concurrent_request(self):
        manager = UpdateManager(None, Fixture(), '0.1.8')
        self.assertFalse(manager.request('check', {})['can_install'])
        with self.assertRaises(UpdateError):
            manager.request('install', {'version': '0.10.0'})
        with manager.lock, self.assertRaises(UpdateError):
            manager.request('check', {})
        with patch.object(manager.github, 'latest', side_effect=OSError('offline')):
            with self.assertRaises(UpdateError):
                manager.request('check', {})
        self.assertIsNone(manager.checked)
