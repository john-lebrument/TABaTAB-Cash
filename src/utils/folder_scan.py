"""Read directory metadata once, without involving Qt's shell icon provider."""
import os
from pathlib import Path
from typing import NamedTuple

from PyQt6.QtCore import QObject, QRunnable, pyqtSignal


def network_path(path):
    drive = Path(path).drive
    if drive.startswith('\\\\'):
        return True
    if os.name == 'nt' and drive:
        import ctypes
        # Query only the local DOS device mapping, even for disconnected shares.
        target = ctypes.create_unicode_buffer(4096)
        if not ctypes.windll.kernel32.QueryDosDeviceW(drive, target, len(target)):
            return True
        return not target.value.lower().startswith(('\\device\\harddiskvolume', '\\device\\cdrom'))
    return False


class Entry(NamedTuple):
    directory: bool
    size: int
    modified: int
    created: float


def scan_folder(folder):
    result = {}
    with os.scandir(folder) as entries:
        for entry in entries:
            try:
                stat = entry.stat()
                result[Path(entry.path)] = Entry(entry.is_dir(), stat.st_size, stat.st_mtime_ns,
                                                  getattr(stat, 'st_birthtime', stat.st_ctime))
            except FileNotFoundError:
                continue
    return result


class ScanSignals(QObject):
    finished = pyqtSignal(int, object, str)


class FolderScan(QRunnable):
    def __init__(self, folder, serial):
        super().__init__()
        self.folder = folder
        self.serial = serial
        self.signals = ScanSignals()

    def run(self):
        try:
            snapshot = scan_folder(self.folder)
        except (OSError, ValueError) as error:
            self.signals.finished.emit(self.serial, None, str(error))
        else:
            self.signals.finished.emit(self.serial, snapshot, '')
