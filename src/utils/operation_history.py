"""Undo file operations during the current application session."""
import hashlib
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from datetime import datetime

from PyQt6.QtCore import QObject, pyqtSignal


def signature(path):
    path = Path(path)
    if path.is_dir():
        stat = path.stat()
        return ('folder', stat.st_dev, stat.st_ino)
    with path.open('rb') as stream:
        return ('file', hashlib.file_digest(stream, 'sha256').digest())


@dataclass(frozen=True)
class UndoResult:
    kind: str
    previous: str
    current: str
    folder: bool = False


@dataclass
class Operation:
    label: str
    path: str
    reverse: object
    backup: Path | None = None
    time: str = ''


class OperationHistory(QObject):
    undone = pyqtSignal(object)
    changed = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.entries = []
        self.directory = tempfile.TemporaryDirectory(prefix='tabatab-history-')

    def backup(self, path):
        fd, name = tempfile.mkstemp(dir=self.directory.name)
        os.close(fd)
        backup = Path(name)
        try:
            shutil.copy2(path, backup)
        except OSError:
            backup.unlink(missing_ok=True)
            raise
        return backup

    def record(self, operation):
        operation.time = datetime.now().strftime('%H:%M:%S')
        self.entries.append(operation)
        self.changed.emit()

    def discard(self, operation):
        if operation in self.entries:
            self.entries.remove(operation)
            if operation.backup:
                try:
                    operation.backup.unlink(missing_ok=True)
                except OSError:
                    # The action has already been reversed; temporary cleanup can retry on exit.
                    pass
            self.changed.emit()

    def undo(self):
        if not self.entries:
            return None
        operation = self.entries[-1]
        result = operation.reverse()
        self.discard(operation)
        self.undone.emit(result)
        return result

    def relocated(self, label, old, new, expected=None):
        old, new = Path(old).absolute(), Path(new).absolute()
        folder = new.is_dir()
        expected = expected if expected is not None else signature(new)

        def reverse():
            if signature(new) != expected:
                raise OSError('Le contenu a changé depuis cette opération.')
            # On Windows, a case-only rename refers to the same entry.
            if old.exists() and old != new:
                raise FileExistsError(f'Le chemin d’origine est déjà utilisé : {old}')
            if not old.parent.is_dir():
                raise OSError(f'Le dossier d’origine est introuvable : {old.parent}')
            if old.parent != new.parent:
                shutil.move(str(new), str(old))
            else:
                new.rename(old)
            return UndoResult('relocated', str(new), str(old), folder)

        self.record(Operation(label, f'{old} → {new}', reverse))

    def saved(self, label, destination, backup=None, expected=None):
        """Record an atomic save or creation, after the write succeeded."""
        destination = Path(destination).absolute()
        expected = expected if expected is not None else signature(destination)

        def reverse():
            if signature(destination) != expected:
                raise OSError('Le fichier a changé depuis cette opération.')
            if backup is None:
                destination.unlink()
                return UndoResult('removed', str(destination), '')
            # Copy the old bytes to the same volume before replacing the edited file.
            fd, name = tempfile.mkstemp(dir=destination.parent, suffix=destination.suffix)
            os.close(fd)
            temporary = Path(name)
            try:
                shutil.copy2(backup, temporary)
                temporary.replace(destination)
            finally:
                temporary.unlink(missing_ok=True)
            return UndoResult('modified', str(destination), str(destination))

        self.record(Operation(label, str(destination), reverse, backup))

    def commit_save(self, label, temporary, destination):
        destination = Path(destination)
        expected = signature(temporary)
        backup = self.backup(destination) if destination.exists() else None
        try:
            Path(temporary).replace(destination)
        except OSError:
            if backup:
                backup.unlink(missing_ok=True)
            raise
        self.saved(label, destination, backup, expected)

    def converted(self, source, destination, backup, expected):
        source, destination = Path(source).absolute(), Path(destination).absolute()

        def reverse():
            if source.exists() or signature(destination) != expected:
                raise OSError('Les fichiers ont changé depuis la conversion.')
            # Exclusive creation preserves any file that appeared at the old name.
            with source.open('xb') as output:
                try:
                    with backup.open('rb') as original:
                        shutil.copyfileobj(original, output)
                except OSError:
                    output.close()
                    source.unlink(missing_ok=True)
                    raise
            try:
                shutil.copystat(backup, source)
                destination.unlink()
            except OSError:
                source.unlink(missing_ok=True)
                raise
            return UndoResult('relocated', str(destination), str(source))

        self.record(Operation('Conversion', f'{source} → {destination}', reverse, backup))


history = OperationHistory()
