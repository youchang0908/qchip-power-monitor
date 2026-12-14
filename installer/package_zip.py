"""Build the Windows install ZIP from the already frozen, verified EXE."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
from zipfile import ZIP_DEFLATED, ZipFile

INSTALLER = Path(__file__).resolve().parent
PROJECT = INSTALLER.parent
sys.path.insert(0, str(PROJECT))
from model import VERSION
from updates import MANIFEST, REPOSITORY, parse_release


def release_metadata(version, archive):
    """Publish alongside the ZIP so anonymous updates do not depend on REST quotas."""
    tag = 'v' + version
    name = f'Qchip-Power-Monitor-{version}-Windows-x64.zip'
    asset = dict(name=name, size=archive.stat().st_size, state='uploaded',
                 digest='sha256:' + hashlib.sha256(archive.read_bytes()).hexdigest(),
                 browser_download_url=f'https://github.com/{REPOSITORY}/releases/download/{tag}/{name}')
    release = dict(tag_name=tag, draft=False, prerelease=False, assets=[asset])
    parse_release(release)
    return release


def main():
    parser = argparse.ArgumentParser()
    folder = f'Qchip-Power-Monitor-{VERSION}-Windows-x64'
    default_output = PROJECT / 'release' / f'desktop_{VERSION}' / (folder + '.zip')
    parser.add_argument('output', type=Path, nargs='?', default=default_output)
    args = parser.parse_args()
    exe = PROJECT / 'release' / f'desktop_{VERSION}' / 'Qchip Power Monitor.exe'
    sha256 = hashlib.sha256(exe.read_bytes()).hexdigest()
    metadata = {'product': 'Qchip Power Monitor', 'version': VERSION, 'sha256': sha256}
    with ZipFile(args.output, 'x', ZIP_DEFLATED, compresslevel=6) as archive:
        archive.write(exe, f'{folder}/{exe.name}')
        for filename in ('Install.cmd', 'Install.ps1', '安装说明.txt'):
            archive.write(INSTALLER / filename, f'{folder}/{filename}')
        archive.writestr(f'{folder}/PACKAGE.json', json.dumps(metadata, indent=2))
    with ZipFile(args.output) as archive:
        if archive.testzip() is not None:
            raise RuntimeError('Install ZIP is damaged')
        if hashlib.sha256(archive.read(f'{folder}/{exe.name}')).hexdigest() != sha256:
            raise RuntimeError('Packaged application is different from the verified EXE')
    if args.output.name == folder + '.zip':
        with (args.output.parent / MANIFEST).open('x', encoding='utf-8') as file:
            json.dump(release_metadata(VERSION, args.output), file, indent=2)
        with ZipFile(args.output.parent / f'Qchip-Power-Monitor-{VERSION}-Jupyter.zip', 'x', ZIP_DEFLATED) as kit:
            source = exe.parent / 'source'
            kit.write(source / 'LICENSE', 'LICENSE')
            for filename in ['power_monitor.py', 'PowerMonitor.ipynb']:
                kit.write(source / 'notebook' / filename, filename)
    print(f'{args.output} | {sha256}')


if __name__ == '__main__':
    main()
