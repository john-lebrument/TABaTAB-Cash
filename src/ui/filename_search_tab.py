import os
import re
from pathlib import Path
from threading import Event

from PyQt6.QtCore import QAbstractListModel, QMimeData, QModelIndex, QObject, QRunnable, QSize, Qt, QThreadPool, QUrl, pyqtSignal
from PyQt6.QtGui import QDrag, QIcon
from PyQt6.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QHBoxLayout, QInputDialog, QLabel, QListView, QMenu, QMessageBox,
    QPushButton, QStyle,
    QStyledItemDelegate, QStyleOptionViewItem, QVBoxLayout, QWidget,
)

from src.ui.drag_feedback import set_large_drag_cursors
from src.ui.rename_dialog import rename_with_suggestion
from src.utils.filename_search import FilenameSearch, filename_pattern
from src.utils.file_ops import convert_image_format, is_image_file, rename_images, rotate_image_file, trash_image
from src.utils.image_search import search_similar_images
from src.utils.windows_integration import reveal_in_explorer


class SearchResultsModel(QAbstractListModel):
    def __init__(self, parent):
        super().__init__(parent)
        self.paths = []
        self.rows = {}
        self.scores = {}

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.paths)

    def flags(self, index):
        flags = super().flags(index)
        return flags | Qt.ItemFlag.ItemIsDragEnabled if index.isValid() else flags

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        path = self.paths[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            name = os.path.basename(path)
            return f'{self.scores[path]} % · {name}' if path in self.scores else name
        if role == Qt.ItemDataRole.ToolTipRole and path in self.scores:
            return f'{self.scores[path]} % · {path}'
        if role in (Qt.ItemDataRole.ToolTipRole, Qt.ItemDataRole.UserRole):
            return path

    def replace(self, paths):
        self.beginResetModel()
        self.paths = paths
        self.rows = {path: row for row, path in enumerate(paths)}
        self.endResetModel()


class SearchThumbnailDelegate(QStyledItemDelegate):
    def __init__(self, view, manager, size):
        super().__init__(view)
        self.view = view
        self.manager = manager
        self.size = size
        self.failed = set()
        self.placeholder = view.style().standardIcon(QStyle.StandardPixmap.SP_FileIcon)
        manager.thumbnail_ready.connect(self._ready)
        manager.signals.error.connect(self._failed)

    def paint(self, painter, option, index):
        item = QStyleOptionViewItem(option)
        self.initStyleOption(item, index)
        path = index.data(Qt.ItemDataRole.UserRole)
        pixmap = None if path in self.failed else self.manager.get_thumbnail(path, self.size)
        item.icon = QIcon(pixmap) if pixmap is not None else self.placeholder
        item.features |= QStyleOptionViewItem.ViewItemFeature.HasDecoration
        item.decorationPosition = QStyleOptionViewItem.Position.Top
        item.decorationSize = QSize(self.size, self.size)
        self.view.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, item, painter, self.view)

    def sizeHint(self, option, index):
        return QSize(self.size + 20, self.size + 46)

    def _ready(self, path, pixmap, size, width, height):
        row = self.view.model().rows.get(path)
        if size == self.size and row is not None:
            self.view.update(self.view.model().index(row, 0))

    def _failed(self, path, size, error):
        if size == self.size and path in self.view.model().rows:
            self.failed.add(path)


class SizeSignals(QObject):
    finished = pyqtSignal(object)


class FileSizes(QRunnable):
    def __init__(self, paths):
        super().__init__()
        self.paths = paths
        self.cancelled = Event()
        self.signals = SizeSignals()

    def run(self):
        self.sizes = {}
        for path in self.paths:
            if self.cancelled.is_set():
                break
            try:
                self.sizes[path] = os.stat(path).st_size
            except OSError:
                pass
        self.signals.finished.emit(self)


class SearchResultsView(QListView):
    def __init__(self, parent):
        super().__init__(parent)
        self._pending_internal_drop = None

    def startDrag(self, supported_actions):
        paths = [index.data(Qt.ItemDataRole.UserRole) for index in self.selectedIndexes()]
        if not paths:
            return
        self._pending_internal_drop = None
        drag = QDrag(self)
        set_large_drag_cursors(drag)
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(path) for path in paths])
        drag.setMimeData(mime)
        QApplication.instance().setProperty('tabatab_drag_active', True)
        try:
            copy = QApplication.keyboardModifiers() & Qt.KeyboardModifier.ControlModifier
            result = drag.exec(Qt.DropAction.CopyAction | Qt.DropAction.MoveAction,
                               Qt.DropAction.CopyAction if copy else Qt.DropAction.MoveAction)
        finally:
            QApplication.instance().setProperty('tabatab_drag_active', False)
        if self._pending_internal_drop:
            self.parentWidget().transfer_requested.emit(*self._pending_internal_drop)
            self._pending_internal_drop = None
        elif result == Qt.DropAction.MoveAction:
            self.parentWidget().update_paths({path: None for path in paths if not Path(path).exists()})

    def keyPressEvent(self, event):
        from PyQt6.QtGui import QKeySequence
        if event.matches(QKeySequence.StandardKey.Undo):
            from src.ui.history_dialog import undo_operation
            undo_operation(self)
            event.accept()
            return
        if self.currentIndex().isValid() and event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Enter, Qt.Key.Key_Return):
            self.parentWidget()._open_image(self.currentIndex())
            event.accept()
            return
        super().keyPressEvent(event)


class FilenameSearchTab(QWidget):
    open_image = pyqtSignal(list, str)
    open_folder = pyqtSignal(str)
    transfer_requested = pyqtSignal(list, str, bool)
    print_requested = pyqtSignal(str)
    images_renamed = pyqtSignal(list)
    images_converted = pyqtSignal(list)
    image_modified = pyqtSignal(str)
    image_deleted = pyqtSignal(str)
    visual_search_requested = pyqtSignal(str)

    def __init__(self, query, manager, size=150, parent=None):
        super().__init__(parent)
        self.query = query
        self.job = None
        self.size_job = None
        self.sizes = None
        self.using_index = True
        self.transfer_destinations = lambda: []
        layout = QVBoxLayout(self)
        tools = QHBoxLayout()
        self.status = QLabel(self)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        tools.addWidget(self.status, 1)
        self.sort = QComboBox(self)
        for label, key in [('Nom', 'name'), ('Taille', 'size'), ('Chemin', 'path')]:
            self.sort.addItem(label, key)
        self.sort.setAccessibleName('Trier les résultats par')
        tools.addWidget(QLabel('Trier par', self))
        tools.addWidget(self.sort)
        self.order = QComboBox(self)
        self.order.addItem('Croissant ↑', False)
        self.order.addItem('Décroissant ↓', True)
        self.order.setAccessibleName('Ordre du tri')
        tools.addWidget(self.order)
        self.sizing = QLabel('Lecture des tailles…', self)
        self.sizing.hide()
        tools.addWidget(self.sizing)
        self.folder_button = QPushButton('Ouvrir le dossier', self)
        self.folder_button.setEnabled(False)
        self.folder_button.clicked.connect(self._open_current_folder)
        tools.addWidget(self.folder_button)
        self.cancel_button = QPushButton('Annuler', self)
        self.cancel_button.clicked.connect(self.cancel)
        tools.addWidget(self.cancel_button)
        layout.addLayout(tools)

        self.model = SearchResultsModel(self)
        self.grid = SearchResultsView(self)
        self.grid.setModel(self.model)
        self.grid.setViewMode(QListView.ViewMode.IconMode)
        self.grid.setResizeMode(QListView.ResizeMode.Adjust)
        self.grid.setMovement(QListView.Movement.Static)
        self.grid.setDragEnabled(True)
        self.grid.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.grid.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.grid.setLayoutMode(QListView.LayoutMode.Batched)
        self.grid.setUniformItemSizes(True)
        self.grid.setWordWrap(True)
        self.grid.setIconSize(QSize(size, size))
        self.grid.setGridSize(QSize(size + 24, size + 52))
        self.preview = SearchThumbnailDelegate(self.grid, manager, size)
        self.grid.setItemDelegate(self.preview)
        self.grid.selectionModel().currentChanged.connect(
            lambda current, _: self.folder_button.setEnabled(current.isValid()))
        self.grid.clicked.connect(self._clicked)
        self.grid.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.grid.customContextMenuRequested.connect(self._context_menu)
        self.sort.currentIndexChanged.connect(self._sort_results)
        self.order.currentIndexChanged.connect(self._sort_results)
        layout.addWidget(self.grid)

    def refresh(self):
        if self.job is not None:
            return
        self.using_index = True
        self.status.setText(f'« {self.query} » — recherche dans l’index Everything…')
        self.cancel_button.show()
        self.job = FilenameSearch(self.query)
        self.job.signals.fallback.connect(self._fallback)
        self.job.signals.finished.connect(self._finished)
        self.destroyed.connect(self.job.cancelled.set)
        QThreadPool.globalInstance().start(self.job)

    def cancel(self):
        if self.job:
            self.job.cancelled.set()

    def _fallback(self):
        self.using_index = False
        self.status.setText(f'« {self.query} » — Everything indisponible. Parcours des lecteurs locaux…')

    def _finished(self, paths, cancelled, error):
        self.destroyed.disconnect(self.job.cancelled.set)
        self.job = None
        self.cancel_button.hide()
        if self.size_job is not None:
            self.size_job.cancelled.set()
            self.size_job = None
        self.sizes = None
        self.preview.failed.clear()
        self.model.replace(paths)
        self.folder_button.setEnabled(False)
        self._sort_results()
        source = 'Index Everything' if self.using_index else 'Lecteurs locaux accessibles'
        message = f'{len(paths):,} image(s) · {source}'.replace(',', ' ')
        if cancelled:
            message += ' · recherche annulée'
        if error:
            message += f' · {error}'
        self.status.setText(f'« {self.query} » — {message}')

    def _sort_results(self):
        criterion = self.sort.currentData()
        paths = self.model.paths
        by_size = criterion == 'size' and bool(paths)
        pending_sizes = by_size and self.sizes is None
        self.sizing.setVisible(pending_sizes)
        if pending_sizes:
            if self.size_job is None:
                self.size_job = FileSizes(paths)
                self.size_job.signals.finished.connect(self._sizes_ready)
                self.destroyed.connect(self.size_job.cancelled.set)
                QThreadPool.globalInstance().start(self.size_job)
            return
        reverse = self.order.currentData()
        selected = self.grid.currentIndex().data(Qt.ItemDataRole.UserRole)
        if by_size:
            known = [path for path in paths if path in self.sizes]
            ordered = sorted(known, key=lambda path: (self.sizes[path], path.casefold()), reverse=reverse)
            ordered.extend(sorted((path for path in paths if path not in self.sizes), key=str.casefold))
        elif criterion == 'path':
            ordered = sorted(paths, key=str.casefold, reverse=reverse)
        elif criterion == 'similarity':
            ordered = sorted(paths, key=lambda path: (self.model.scores.get(path, 0), path.casefold()), reverse=reverse)
        else:
            ordered = sorted(paths, key=lambda path: (os.path.basename(path).casefold(), path.casefold()), reverse=reverse)
        self.model.replace(ordered)
        if selected in self.model.rows:
            index = self.model.index(self.model.rows[selected], 0)
            self.grid.setCurrentIndex(index)
            self.grid.scrollTo(index)

    def _sizes_ready(self, job):
        self.destroyed.disconnect(job.cancelled.set)
        if job is self.size_job:
            self.size_job = None
            self.sizes = job.sizes
            self._sort_results()

    def _open_image(self, index):
        if index.isValid():
            self.open_image.emit(list(self.model.paths), index.data(Qt.ItemDataRole.UserRole))

    def _clicked(self, index):
        if not QApplication.keyboardModifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier):
            self._open_image(index)

    def select_path(self, path):
        row = self.model.rows.get(path)
        if row is not None:
            index = self.model.index(row, 0)
            self.grid.setCurrentIndex(index)
            self.grid.scrollTo(index)

    def update_paths(self, changes):
        paths = self.model.paths
        if not changes or not any(path in changes for path in paths):
            return
        selected = self.grid.currentIndex().data(Qt.ItemDataRole.UserRole)
        updated = []
        for path in paths:
            if path not in changes:
                updated.append(path)
                continue
            new = changes[path]
            if new and is_image_file(new) and self._matches_path(new):
                updated.append(new)
                if path in self.model.scores:
                    self.model.scores[new] = self.model.scores.pop(path)
            else:
                self.model.scores.pop(path, None)
        if self.size_job is not None:
            self.size_job.cancelled.set()
            self.size_job = None
        self.sizes = None
        self.model.replace(list(dict.fromkeys(updated)))
        self._sort_results()
        self.select_path(changes.get(selected, selected))
        self.status.setText(f'« {self.query} » — {len(updated)} image(s)')

    def _matches_path(self, path):
        return re.search(filename_pattern(self.query), Path(path).name, re.IGNORECASE)

    def _context_menu(self, pos):
        index = self.grid.indexAt(pos)
        if not index.isValid():
            return
        path = index.data(Qt.ItemDataRole.UserRole)
        self.grid.setCurrentIndex(index)
        menu = QMenu(self.grid)
        menu.addAction('Ouvrir en plein écran').triggered.connect(lambda: self._open_image(index))
        menu.addAction('Imprimer… (Ctrl+P)').triggered.connect(lambda: self.print_requested.emit(path))
        menu.addAction('Images similaires sur Yandex et Google Lens (S)').triggered.connect(lambda: search_similar_images(path))
        menu.addAction('Images similaires sur le PC…').triggered.connect(lambda: self.visual_search_requested.emit(path))
        menu.addAction('Luminosité…').triggered.connect(lambda: self._brightness(path))
        menu.addAction('Définir comme papier peint…').triggered.connect(lambda: self._wallpaper(path))
        menu.addSeparator()
        targets = self.transfer_destinations()
        if targets:
            for label, copy in [('Copier vers un onglet', True), ('Déplacer vers un onglet', False)]:
                submenu = menu.addMenu(label)
                for title, folder in targets:
                    submenu.addAction(title).triggered.connect(
                        lambda checked=False, folder=folder, copy=copy:
                        self.transfer_requested.emit([path], folder, copy))
        menu.addAction('Ouvrir le dossier').triggered.connect(self._open_current_folder)
        menu.addAction('Afficher dans l’explorateur Windows').triggered.connect(lambda: reveal_in_explorer(path))
        for label, cut in [('Copier', False), ('Couper', True)]:
            menu.addAction(label).triggered.connect(lambda checked=False, cut=cut: self._copy_path(path, cut))
        menu.addAction('Renommer…').triggered.connect(lambda: self._rename(path))
        rotation = menu.addMenu('Faire pivoter')
        for label, degrees, mirror in [('Miroir horizontal', 0, True), ('90° vers la gauche', -90, False),
                                       ('90° vers la droite', 90, False)]:
            rotation.addAction(label).triggered.connect(
                lambda checked=False, degrees=degrees, mirror=mirror: self._rotate(path, degrees, mirror))
        conversion = menu.addMenu('Convertir…')
        for extension in ('.jpg', '.png', '.webp', '.bmp'):
            group = conversion.addMenu(extension[1:].upper())
            for label, replace in [('Créer une copie', False), ('Remplacer le format initial', True)]:
                group.addAction(label).triggered.connect(
                    lambda checked=False, extension=extension, replace=replace: self._convert(path, extension, replace))
        menu.addAction('Copier le chemin d’accès').triggered.connect(lambda: QApplication.clipboard().setText(path))
        menu.addSeparator()
        menu.addAction('Supprimer').triggered.connect(lambda: self._delete(path))
        menu.exec(self.grid.viewport().mapToGlobal(pos))

    def _rename(self, path):
        name, accepted = QInputDialog.getText(self, 'Renommer', 'Nouveau nom (sans extension)', text=Path(path).stem)
        if accepted:
            try:
                changes = rename_with_suggestion(self, [path], name, rename_images)
                if changes:
                    self.images_renamed.emit(changes)
            except (OSError, ValueError) as error:
                QMessageBox.warning(self, 'Renommage impossible', str(error))

    def _brightness(self, path):
        from src.ui.brightness_dialog import edit_brightness
        saved = edit_brightness(path, self)
        if saved:
            self.image_modified.emit(saved)

    def _wallpaper(self, path):
        from src.ui.wallpaper_dialog import choose_wallpaper
        choose_wallpaper(path, self)

    def _rotate(self, path, degrees, mirror):
        try:
            self.image_modified.emit(str(rotate_image_file(path, degrees, mirror)))
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, 'Rotation impossible', str(error))

    def _convert(self, path, extension, replace):
        try:
            destination = convert_image_format(path, extension, overwrite=replace)
            self.images_converted.emit([(path, str(destination), replace)])
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, 'Conversion impossible', str(error))

    def _delete(self, path):
        if QMessageBox.question(self, 'Supprimer l’image', f'Supprimer « {Path(path).name} » ?') == QMessageBox.StandardButton.Yes:
            try:
                trash_image(path)
                self.image_deleted.emit(path)
            except OSError as error:
                QMessageBox.warning(self, 'Suppression impossible', str(error))

    def _copy_path(self, path, cut=False):
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(path)])
        mime.setData('application/x-tabatab-cut', b'1' if cut else b'0')
        mime.setData('application/x-qt-windows-mime;value="Preferred DropEffect"',
                     (2 if cut else 1).to_bytes(4, 'little'))
        QApplication.clipboard().setMimeData(mime)

    def _open_current_folder(self):
        path = self.grid.currentIndex().data(Qt.ItemDataRole.UserRole)
        if path:
            self.open_folder.emit(str(Path(path).parent))
