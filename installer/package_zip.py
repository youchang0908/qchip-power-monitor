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
    print(f'{args.output} | {sha256}')


if __name__ == '__main__':
    main()
