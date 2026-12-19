from pathlib import Path

from PyQt6.QtCore import QThreadPool, Qt
from PyQt6.QtWidgets import (QCheckBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QListWidget,
                             QPushButton, QSpinBox, QVBoxLayout)

from src.ui.filename_search_tab import FilenameSearchTab
from src.utils.filename_search import local_drives
from src.utils.visual_search import VisualSearch


class VisualSearchScope(QDialog):
    def __init__(self, path, parent, favorites=()):
        super().__init__(parent)
        self.setWindowTitle('Recherche visuelle locale')
        self.resize(600, 360)
        layout = QVBoxLayout(self)
        label = QLabel(f'Image de référence : {Path(path).name}', self)
        label.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(label)
        layout.addWidget(QLabel('Dossiers à comparer', self))
        self.folders = QListWidget(self)
        layout.addWidget(self.folders)
        self._add(str(Path(path).parent))
        tools = QHBoxLayout()
        for label, action in [('Ajouter un dossier…', self._browse), ('Ajouter les favoris', lambda: self._add_many(favorites)),
                              ('Tous les lecteurs locaux', lambda: self._add_many(local_drives(), clear=True)),
                              ('Retirer', self._remove)]:
            button = QPushButton(label, self)
            button.clicked.connect(action)
            tools.addWidget(button)
        layout.addLayout(tools)
        self.recursive = QCheckBox('Inclure les sous-dossiers', self)
        self.recursive.setChecked(True)
        layout.addWidget(self.recursive)
        row = QHBoxLayout()
        row.addWidget(QLabel('Ressemblance minimale', self))
        self.minimum = QSpinBox(self)
        self.minimum.setRange(50, 100)
        self.minimum.setValue(82)
        self.minimum.setSuffix(' %')
        row.addWidget(self.minimum)
        row.addStretch()
        layout.addLayout(row)
        note = QLabel('Recherche de variantes visuelles (recadrage, redimensionnement, compression, miroir). '
                      'Un seuil plus bas élargit la recherche. Les images restent sur votre ordinateur.', self)
        note.setWordWrap(True)
        layout.addWidget(note)
        buttons = QHBoxLayout()
        cancel = QPushButton('Annuler', self)
        cancel.clicked.connect(self.reject)
        self.start = QPushButton('Rechercher', self)
        self.start.clicked.connect(self.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(self.start)
        layout.addLayout(buttons)
        self.folders.model().rowsInserted.connect(self._update)
        self.folders.model().rowsRemoved.connect(self._update)
        self._update()

    @property
    def roots(self):
        return [self.folders.item(i).text() for i in range(self.folders.count())]

    def _update(self, *_):
        self.start.setEnabled(bool(self.folders.count()))

    def _add(self, folder):
        if folder and Path(folder).is_dir() and not any(Path(folder) == Path(root) for root in self.roots):
            self.folders.addItem(folder)

    def _add_many(self, folders, clear=False):
        if clear:
            self.folders.clear()
        for folder in folders:
            self._add(folder)

    def _browse(self):
        self._add(QFileDialog.getExistingDirectory(self, 'Dossier à comparer', self.roots[0] if self.roots else ''))

    def _remove(self):
        self.folders.takeItem(self.folders.currentRow())


class VisualSearchTab(FilenameSearchTab):
    def __init__(self, path, roots, recursive, minimum, manager, size=150, parent=None):
        super().__init__(Path(path).name, manager, size, parent)
        self.path, self.roots = path, roots
        self.recursive, self.minimum = recursive, minimum
        self.sort.insertItem(0, 'Ressemblance', 'similarity')
        self.sort.setCurrentIndex(0)
        self.order.setCurrentIndex(1)

    def refresh(self):
        if self.job is not None:
            return
        self.status.setText(f'« {self.query} » — comparaison visuelle locale…')
        self.cancel_button.show()
        self.job = VisualSearch(self.path, self.roots, self.recursive, self.minimum)
        self.job.signals.progress.connect(self._progress)
        self.job.signals.finished.connect(self._finished_visual)
        self.destroyed.connect(self.job.cancelled.set)
        QThreadPool.globalInstance().start(self.job)

    def _progress(self, count, matches):
        self.status.setText(f'« {self.query} » — {count} image(s) examinée(s), {matches} résultat(s)…')

    def _finished_visual(self, results, cancelled, errors):
        self.destroyed.disconnect(self.job.cancelled.set)
        self.job = None
        self.cancel_button.hide()
        if self.size_job is not None:
            self.size_job.cancelled.set()
            self.size_job = None
        self.sizes = None
        self.preview.failed.clear()
        self.model.scores = results
        self.model.replace(list(results))
        self._sort_results()
        message = f'« {self.query} » — {len(results)} image(s) similaire(s) · seuil {self.minimum} %'
        if cancelled:
            message += ' · recherche annulée (résultats partiels)'
        if errors:
            message += f' · {len(errors)} erreur(s) de lecture'
        self.status.setText(message)
        self.status.setToolTip('\n'.join(errors[:20]))

    def _matches_path(self, path):
        return True
