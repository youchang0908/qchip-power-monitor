"""On-demand stable releases for the Windows desktop. No instrument access."""
from dataclasses import dataclass
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
import zipfile

from model import VERSION


REPOSITORY = 'youchang0908/qchip-power-monitor'
PRODUCT = 'Qchip Power Monitor'
EXECUTABLE = PRODUCT + '.exe'
LATEST = f'repos/{REPOSITORY}/releases/latest'
MAX_BYTES = 192 * 1024 * 1024
TAG = re.compile(r'v(0|[1-9]\d{0,8})\.(0|[1-9]\d{0,8})\.(0|[1-9]\d{0,8})', re.ASCII)


class UpdateError(Exception):
    """A message safe to show in the desktop window."""


@dataclass(frozen=True)
class Release:
    version: str
    name: str
    size: int
    digest: str
    url: str

    def newer_than(self, current):
        return tuple(map(int, self.version.split('.'))) > tuple(map(int, current.split('.')))


def parse_release(data):
    tag = data.get('tag_name') if isinstance(data, dict) else None
    if not isinstance(tag, str) or not TAG.fullmatch(tag) or data.get('draft') is not False or data.get('prerelease') is not False:
        raise UpdateError('GitHub 未返回有效的稳定版本。')
    version = tag[1:]
    name = f'Qchip-Power-Monitor-{version}-Windows-x64.zip'
    url = f'https://github.com/{REPOSITORY}/releases/download/{tag}/{name}'
    assets = data.get('assets')
    if not isinstance(assets, list):
        raise UpdateError('GitHub 未返回安装包列表。')
    matches = [item for item in assets if isinstance(item, dict) and item.get('name') == name]
    if len(matches) != 1:
        raise UpdateError('Windows 安装包尚未发布完整，请稍后重试。')
    asset = matches[0]
    digest = asset.get('digest')
    size = asset.get('size')
    if (asset.get('state') != 'uploaded' or asset.get('browser_download_url') != url
            or type(size) is not int or not 0 < size <= MAX_BYTES or not isinstance(digest, str)
            or not re.fullmatch(r'sha256:[0-9a-f]{64}', digest)):
        raise UpdateError('GitHub 安装包地址、大小或校验值异常。')
    return Release(version, name, size, digest[7:], url)


def gh_executable():
    folders = [Path(os.environ['ProgramFiles']) / 'GitHub CLI',
               Path(os.environ['LOCALAPPDATA']) / 'Programs' / 'GitHub CLI',
               Path(os.environ['LOCALAPPDATA']) / 'Microsoft' / 'WinGet' / 'Links']
    # Never search the working directory for a program that can access GitHub.
    folders.extend(Path(entry) for entry in os.get_exec_path() if Path(entry).is_absolute())
    return next((folder / 'gh.exe' for folder in folders if (folder / 'gh.exe').is_file()), None)


def run_gh(exe, args, timeout):
    env = dict(os.environ, GH_HOST='github.com', GH_PROMPT_DISABLED='1', GH_NO_UPDATE_NOTIFIER='1')
    try:
        return subprocess.run([str(exe), *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=timeout, env=env, creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        raise UpdateError('无法访问 GitHub，请检查网络后重试。') from None


class GitHubRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if target.scheme != 'https' or target.netloc not in {
            'github.com', 'release-assets.githubusercontent.com', 'objects.githubusercontent.com',
        }:
            raise UpdateError('GitHub 返回的下载地址异常。')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def public_fetch(url, timeout):
    request = Request(url, headers={'User-Agent': 'Qchip-Power-Monitor/' + VERSION})
    return build_opener(GitHubRedirects()).open(request, timeout=timeout)


class GitHub:
    """The CLI handles private assets. Public releases also work on PCs without gh."""

    def __init__(self):
        self.cli = None

    def latest(self):
        self.cli = gh_executable()
        if self.cli:
            result = run_gh(self.cli, ['api', '--hostname', 'github.com', LATEST], 18)
            if result.returncode == 0:
                return parse_release(json.loads(result.stdout))
            self.cli = None
        try:
            with public_fetch('https://api.github.com/' + LATEST, 12) as response:
                return parse_release(json.loads(response.read(2 * 1024 * 1024)))
        except HTTPError as error:
            if error.code in (401, 403, 404):
                raise UpdateError('无法读取发行版。请安装 GitHub CLI，运行 gh auth login 并确认账号有仓库访问权。') from None
            raise

    def download(self, release, path):
        if self.cli:
            result = run_gh(self.cli, ['release', 'download', 'v' + release.version,
                                       '--repo', 'github.com/' + REPOSITORY, '--pattern', release.name,
                                       '--dir', str(path.parent)], 150)
            if result.returncode or not path.is_file():
                raise UpdateError('下载失败，请检查网络和 GitHub 登录状态。')
            return
        deadline = time.monotonic() + 130
        with public_fetch(release.url, 20) as response, path.open('xb') as output:
            while True:
                block = response.read(128 * 1024)
                if not block:
                    break
                if time.monotonic() > deadline or output.tell() + len(block) > release.size:
                    raise UpdateError('下载超时或文件大小异常。')
                output.write(block)


def sha256(path):
    checksum = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(256 * 1024), b''):
            checksum.update(block)
    return checksum.hexdigest()


def unpack_verified(release, archive, executable):
    if archive.stat().st_size != release.size or sha256(archive) != release.digest:
        raise UpdateError('安装包校验失败，请重新下载。')
    prefix = archive.stem + '/'
    expected = {prefix + name for name in [EXECUTABLE, 'PACKAGE.json', 'Install.cmd', 'Install.ps1', '安装说明.txt']}
    with zipfile.ZipFile(archive) as package:
        if len(package.infolist()) != len(expected) or set(package.namelist()) != expected:
            raise UpdateError('安装包内容异常。')
        if package.getinfo(prefix + 'PACKAGE.json').file_size > 16384:
            raise UpdateError('安装包版本信息异常。')
        metadata = json.loads(package.read(prefix + 'PACKAGE.json'))
        if (not isinstance(metadata, dict) or metadata.get('product') != PRODUCT or metadata.get('version') != release.version
                or not isinstance(metadata.get('sha256'), str) or not re.fullmatch('[a-f0-9]{64}', metadata['sha256'])):
            raise UpdateError('安装包版本与 GitHub 发行版不一致。')
        entry = package.getinfo(prefix + EXECUTABLE)
        if not 0 < entry.file_size <= MAX_BYTES:
            raise UpdateError('程序文件大小异常。')
        # The ZIP never supplies destination paths or executable installer scripts.
        with package.open(entry) as source, executable.open('xb') as output:
            shutil.copyfileobj(source, output)
        if sha256(executable) != metadata['sha256']:
            raise UpdateError('程序文件校验失败。')
    return metadata['sha256']


@dataclass(frozen=True)
class Installed:
    version: str
    executable: Path
    digest: str


def prepare_install(github, release, root):
    root.mkdir(parents=True, exist_ok=True)
    destination = root / release.version
    with tempfile.TemporaryDirectory(prefix='.pm-download-', dir=root) as folder:
        archive = Path(folder) / release.name
        github.download(release, archive)
        payload = Path(folder) / 'program'
        payload.mkdir()
        digest = unpack_verified(release, archive, payload / EXECUTABLE)
        if not destination.exists():
            payload.rename(destination)
        executable = destination / EXECUTABLE
        if (not executable.is_file() or executable.resolve().parent != root.resolve() / release.version
                or sha256(executable) != digest):
            raise UpdateError('同版本目录已有其他文件，请检查安装目录。')
        return Installed(release.version, executable, digest)


class UpdateManager:
    def __init__(self, install_root=None, github=None, current=VERSION):
        self.github = github or GitHub()
        self.root = install_root
        self.current = current
        self.checked = None
        self.pending = None
        self.lock = threading.Lock()

    def request(self, action, data):
        if not self.lock.acquire(blocking=False):
            raise UpdateError('正在处理更新，请稍候。')
        try:
            if self.pending:
                raise UpdateError('软件即将重启。')
            if action == 'check' and data == {}:
                self.checked = None
                release = self.github.latest()
                self.checked = release
                return dict(current=self.current, latest=release.version, available=release.newer_than(self.current),
                            can_install=self.root is not None)
            if action != 'install' or not isinstance(data, dict) or set(data) != {'version'}:
                raise UpdateError('更新请求无效。')
            if self.root is None:
                raise UpdateError('请在本机安装的 Windows 桌面版中更新。')
            if not self.checked or data['version'] != self.checked.version or not self.checked.newer_than(self.current):
                raise UpdateError('请先检查可用的新版本。')
            if self.github.latest() != self.checked:
                self.checked = None
                raise UpdateError('GitHub 上的版本已变化，请重新检查更新。')
            self.pending = prepare_install(self.github, self.checked, self.root)
            return {'status': 'restarting'}
        except (ValueError, zipfile.BadZipFile, EOFError):
            raise UpdateError('GitHub 返回的版本信息或安装包无效。') from None
        except OSError:
            raise UpdateError('更新失败，请检查网络及本机安装目录。') from None
        finally:
            self.lock.release()


def shortcut(executable):
    script = r"""
$ErrorActionPreference = 'Stop'
$desktop = [Environment]::GetFolderPath([Environment+SpecialFolder]::DesktopDirectory)
$link = Join-Path $desktop 'Qchip Power Monitor.lnk'
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($link)
if ((Test-Path -LiteralPath $link) -and $shortcut.TargetPath -notin @($env:PM_OLD, $env:PM_NEW)) { exit 3 }
$shortcut.TargetPath = $env:PM_NEW
$shortcut.WorkingDirectory = Split-Path -LiteralPath $env:PM_NEW
$shortcut.IconLocation = $env:PM_NEW + ',0'
$shortcut.Arguments = ''
$shortcut.Save()
if ($shell.CreateShortcut($link).TargetPath -ne $env:PM_NEW) { exit 4 }
"""
    shell = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    subprocess.run([str(shell), '-NoLogo', '-NoProfile', '-NonInteractive', '-Command', script],
                   env=dict(os.environ, PM_NEW=str(executable), PM_OLD=sys.executable),
                   check=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)


def restart(installed, args):
    """Called only after the old desktop, VISA owner and SQLite writer have stopped."""
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT='1')
    flags = ['--device', args.device, '--data-dir', str(args.data_dir.resolve())]
    if args.headless:
        flags.append('--headless')

    def launch(exe):
        return subprocess.Popen([str(exe), *flags], cwd=exe.parent, env=env, creationflags=subprocess.CREATE_NO_WINDOW)

    process = None
    try:
        if sha256(installed.executable) != installed.digest:
            raise UpdateError('启动前校验失败。')
        process = launch(installed.executable)
        opener = build_opener(ProxyHandler({}))
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise UpdateError('新版启动失败。')
            try:
                with opener.open(f'http://127.0.0.1:{args.port}/api/capabilities', timeout=1) as response:
                    caps = json.load(response)
            except (OSError, ValueError):
                caps = {}
            if (caps.get('protocol') == 'qchip.power.local.v1' and caps.get('version') == installed.version
                    and caps.get('simulation') == (args.device == 'simulation') and caps.get('ready')):
                if args.device == 'hardware' and not args.headless:
                    shortcut(installed.executable)
                return
            time.sleep(0.35)
        raise UpdateError('未能确认新版已就绪。')
    except Exception:
        logging.exception('Desktop update did not complete')
        if process is None or process.poll() is not None:
            launch(Path(sys.executable))
            raise UpdateError('新版未能启动，已重新启动旧版。') from None
        raise UpdateError('请检查新版窗口和桌面快捷方式。原程序仍可手动打开。') from None
