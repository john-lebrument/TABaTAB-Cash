from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QDialog, QHBoxLayout, QLabel, QListWidget, QMessageBox, QPushButton, QVBoxLayout

from src.utils.operation_history import history


def undo_operation(parent):
    try:
        return history.undo()
    except OSError as error:
        QMessageBox.warning(parent, 'Annulation impossible', str(error))
        return None


class HistoryDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle('Historique des opérations')
        self.resize(690, 390)
        layout = QVBoxLayout(self)
        self.description = QLabel('Les opérations de cette session sont annulables dans l’ordre inverse. '
                                  'Les retouches remplacées disposent d’une sauvegarde temporaire.', self)
        self.description.setWordWrap(True)
        layout.addWidget(self.description)
        self.list = QListWidget(self)
        self.list.setWordWrap(True)
        layout.addWidget(self.list)
        buttons = QHBoxLayout()
        self.undo = QPushButton('Annuler la dernière opération (Ctrl+Z)', self)
        self.undo.clicked.connect(lambda: undo_operation(self))
        buttons.addWidget(self.undo)
        close = QPushButton('Fermer', self)
        close.clicked.connect(self.accept)
        buttons.addWidget(close)
        layout.addLayout(buttons)
        history.changed.connect(self._refresh)
        self._refresh()

    def _refresh(self):
        self.list.clear()
        for entry in reversed(history.entries):
            self.list.addItem(f'{entry.time}  ·  {entry.label}\n{entry.path}')
            self.list.item(self.list.count() - 1).setToolTip(entry.path)
        self.undo.setEnabled(bool(history.entries))
        if history.entries:
            self.list.setCurrentRow(0)
        else:
            self.list.addItem('Aucune opération annulable pendant cette session.')
            self.list.item(0).setFlags(Qt.ItemFlag.NoItemFlags)
