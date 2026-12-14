"""Fetch and stage the Windows distribution published by this repository."""
import hashlib
import ctypes
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

from PyQt6.QtCore import QObject, QRunnable, pyqtSignal

from src.version import APP_VERSION


REPOSITORY = 'john-lebrument/TABaTAB-Cash'
RELEASE_API = f'https://api.github.com/repos/{REPOSITORY}/releases/latest'
EXECUTABLE = 'TABaTAB Cash.exe'
MAX_ARCHIVE = 512 * 1024**2
MAX_EXTRACTED = 2 * 1024**3


def _request(url):
    request = urllib.request.Request(url, headers={'User-Agent': 'TABaTAB-Cash-Updater'})
    return urllib.request.urlopen(request, timeout=20)


def _version(tag):
    if not re.fullmatch(r'v?\d+(?:\.\d+){1,2}', tag):
        raise ValueError(f'Version GitHub non reconnue : {tag}')
    numbers = tuple(map(int, tag.removeprefix('v').split('.')))
    return numbers + (0,) * (3 - len(numbers))


def find_update():
    with _request(RELEASE_API) as response:
        release = json.load(response)
    tag = release['tag_name']
    if _version(tag) <= _version(APP_VERSION):
        return None
    version = tag.removeprefix('v')
    root = f'TABaTAB_Cash_Portable_v{version}'
    archive = root + '_Windows_x64.zip'
    base = f'https://github.com/{REPOSITORY}/releases/download/{tag}/'
    assets = {asset['name']: asset for asset in release['assets']}
    if archive not in assets or archive + '.sha256' not in assets:
        raise ValueError('La version GitHub ne contient pas le ZIP Windows et son SHA-256.')
    asset = assets[archive]
    return version, root, archive, base, asset.get('digest')


def extract_bundle(archive, expected_root, dest):
    """Extract only the executable and runtime directory into an empty stage."""
    seen = set()
    total = 0
    with zipfile.ZipFile(archive) as zipped:
        for info in zipped.infolist():
            path = PurePosixPath(info.filename)
            parts = path.parts
            if (not parts or parts[0] != expected_root or path.is_absolute()
                    or '\\' in info.filename or '..' in parts
                    or any(re.search(r'[<>:"|?*\x00-\x1f]', part) or part.endswith((' ', '.'))
                           or os.path.isreserved(part) for part in parts)
                    or stat.S_ISLNK(info.external_attr >> 16)):
                raise ValueError('Le ZIP contient un chemin non valide.')
            if len(parts) == 1 and info.is_dir():
                continue
            relative = parts[1:]
            if relative == (EXECUTABLE,) and not info.is_dir():
                pass
            elif relative and relative[0] == '_internal':
                pass
            else:
                raise ValueError('Le ZIP contient des fichiers hors de la distribution.')
            key = tuple(part.casefold() for part in relative)
            if key in seen:
                raise ValueError('Le ZIP contient des chemins en double.')
            seen.add(key)
            output = dest.joinpath(*relative)
            if info.is_dir():
                output.mkdir(parents=True, exist_ok=True)
                continue
            total += info.file_size
            if total > MAX_EXTRACTED:
                raise ValueError('La distribution décompressée est trop volumineuse.')
            output.parent.mkdir(parents=True, exist_ok=True)
            with zipped.open(info) as source, output.open('xb') as target:
                shutil.copyfileobj(source, target)
    with (dest / EXECUTABLE).open('rb') as exe:
        if exe.read(2) != b'MZ' or not (dest / '_internal').is_dir():
            raise ValueError('La distribution Windows est incomplète.')


def stage_update(release, install_dir):
    _, root, archive, base, github_digest = release
    with _request(base + archive + '.sha256') as response:
        checksum = response.read(1024).decode('ascii').strip().split()
    if (len(checksum) != 2 or checksum[1] != archive or not re.fullmatch('[0-9a-f]{64}', checksum[0])
            or github_digest and github_digest != 'sha256:' + checksum[0]):
        raise ValueError('La somme SHA-256 publiée est invalide.')
    stage = Path(tempfile.mkdtemp(prefix='.tabatab-update-', dir=install_dir))
    try:
        digest = hashlib.sha256()
        downloaded = 0
        zip_path = stage / archive
        with _request(base + archive) as response, zip_path.open('xb') as target:
            while block := response.read(1024 * 1024):
                downloaded += len(block)
                if downloaded > MAX_ARCHIVE:
                    raise ValueError('Le téléchargement dépasse la taille maximale.')
                digest.update(block)
                target.write(block)
        if digest.hexdigest() != checksum[0]:
            raise ValueError('Le ZIP téléchargé ne correspond pas au SHA-256 publié.')
        bundle = stage / 'bundle'
        bundle.mkdir()
        extract_bundle(zip_path, root, bundle)
        zip_path.unlink()
        return stage
    except Exception:
        shutil.rmtree(stage, ignore_errors=True)
        raise


def launch_installer(stage, install_dir):
    base = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[2]))
    script = stage / 'install.ps1'
    script.write_text((base / 'resources' / 'install_update.ps1').read_text(encoding='utf-8-sig'),
                      encoding='utf-8-sig')
    powershell = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    env = os.environ.copy()
    env['PYINSTALLER_RESET_ENVIRONMENT'] = '1'
    dll_dir = getattr(sys, '_MEIPASS', None)
    if dll_dir:
        # The system PowerShell must load system DLLs, even when launched by the frozen bundle.
        ctypes.windll.kernel32.SetDllDirectoryW(None)
    try:
        return subprocess.Popen(
            [str(powershell), '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
            '-File', str(script), '-InstallDir', str(install_dir), '-AppId', str(os.getpid()), '-ShowErrors'],
            cwd=install_dir.parent, env=env, creationflags=subprocess.CREATE_NO_WINDOW,
        )
    finally:
        if dll_dir:
            ctypes.windll.kernel32.SetDllDirectoryW(dll_dir)


class UpdateSignals(QObject):
    finished = pyqtSignal(object, str)


class UpdateJob(QRunnable):
    def __init__(self, action):
        super().__init__()
        self.action = action
        self.signals = UpdateSignals()

    def run(self):
        try:
            result = self.action()
        except Exception as error:
            self.signals.finished.emit(None, str(error))
        else:
            self.signals.finished.emit(result, '')
