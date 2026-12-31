import os
import html
from datetime import datetime
from pathlib import Path
from PyQt6.QtCore import QDir, QModelIndex, QPersistentModelIndex, QSize, Qt, pyqtSignal, QMimeData, QUrl, QTimer, QEvent, QRect, QThreadPool
from PyQt6.QtGui import QIcon, QFont, QDrag, QKeySequence, QColor, QPixmap, QImage, QBrush
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QInputDialog,
    QMessageBox,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QSlider,
    QSplitter,
    QTreeView,
    QVBoxLayout,
    QWidget,
    QAbstractItemView,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QProgressDialog,
    QSizePolicy,
    QColorDialog,
    QDialog,
    QScrollArea,
    QStyle,
)

from src.ui.thumbnail_view import ThumbnailView
from src.utils.folder_scan import FolderScan, network_path, scan_folder
from src.utils.duplicates import DuplicateScan, recycle_duplicates
from src.utils.image_loader import ThumbnailManager
from src.ui.drag_feedback import drop_action, paint_destination, set_large_drag_cursors
from src.ui.breadcrumb_bar import BreadcrumbBar
from src.ui.cross_duplicates_dialog import CrossDuplicatesDialog
from src.ui.folder_actions import create_folder, delete_folders
from src.utils.file_ops import rename_folder
from src.utils.favorites import export_favorites, import_favorites
from src.ui.folder_model import FolderModel
from src.utils.windows_integration import open_folder_in_explorer
from src.utils.file_ops import is_image_file
from PIL import Image, ImageOps


class FavoriteDelegate(QStyledItemDelegate):
    @staticmethod
    def close_rect(rect):
        return QRect(rect.right() - 23, rect.top(), 24, rect.height())

    def paint(self, painter, option, index):
        text_option = QStyleOptionViewItem(option)
        text_option.rect.setRight(option.rect.right() - 24)
        super().paint(painter, text_option, index)
        painter.save()
        painter.setPen(QColor('#ff5252'))
        font = QFont(option.font)
        font.setPixelSize(20)
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(self.close_rect(option.rect), Qt.AlignmentFlag.AlignCenter, '×')
        painter.restore()


class FolderColorDelegate(QStyledItemDelegate):
    """Paint a visible color band and a soft row tint for colored folders."""

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        brush = index.data(Qt.ItemDataRole.BackgroundRole)
        if isinstance(brush, QBrush) and brush.style() != Qt.BrushStyle.NoBrush:
            color = brush.color()
            painter.save()
            tint = QColor(color)
            tint.setAlpha(42)
            painter.fillRect(option.rect, tint)
            painter.fillRect(QRect(option.rect.left(), option.rect.top(), 6, option.rect.height()), color)
            painter.restore()


class FavoritesList(QListWidget):
    order_changed = pyqtSignal()
    files_dropped = pyqtSignal(list, str, bool)
    remove_requested = pyqtSignal(str)
    paste_requested = pyqtSignal(str)

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.StandardKey.Paste):
            item = self.currentItem()
            if item:
                self.paste_requested.emit(item.data(ROLE_PATH))
            event.accept()
            return
        super().keyPressEvent(event)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setDragDropOverwriteMode(False)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.setItemDelegate(FavoriteDelegate(self))
        self._drop_item = None

    def mousePressEvent(self, event):
        item = self.itemAt(event.position().toPoint())
        if (event.button() == Qt.MouseButton.LeftButton and item
                and FavoriteDelegate.close_rect(self.visualItemRect(item)).contains(event.position().toPoint())):
            path = item.data(ROLE_PATH)
            self.remove_requested.emit(path)
            event.accept()
            return
        super().mousePressEvent(event)

    def viewportEvent(self, event):
        if event.type() in (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop) and event.mimeData().hasUrls():
            handlers = {QEvent.Type.DragEnter: self.dragEnterEvent,
                        QEvent.Type.DragMove: self.dragMoveEvent, QEvent.Type.Drop: self.dropEvent}
            handlers[event.type()](event)
            return True
        return super().viewportEvent(event)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.setDropAction(drop_action(event))
            event.accept()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event):
        if not event.mimeData().hasUrls():
            super().dragMoveEvent(event)
            return
        item = self.itemAt(event.position().toPoint())
        self._drop_item = item if item and Path(item.data(ROLE_PATH)).is_dir() else None
        self.viewport().update()
        if self._drop_item:
            event.setDropAction(drop_action(event))
            event.accept()
        else:
            event.ignore()

    def dragLeaveEvent(self, event):
        self._drop_item = None
        self.viewport().update()
        super().dragLeaveEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._drop_item:
            paint_destination(self.viewport(), self.visualItemRect(self._drop_item))

    def dropEvent(self, event):
        self._drop_item = None
        self.viewport().update()
        if event.mimeData().hasUrls():
            item = self.itemAt(event.position().toPoint())
            if not item or not Path(item.data(ROLE_PATH)).is_dir():
                event.ignore()
                return
            paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
            paths = [path for path in paths if Path(path).is_file() or Path(path).is_dir()]
            if not paths:
                event.ignore()
                return
            destination = item.data(ROLE_PATH)
            copy = drop_action(event) == Qt.DropAction.CopyAction
            if not copy and all(Path(path).parent.resolve() == Path(destination).resolve() for path in paths):
                event.ignore()
                return
            if isinstance(event.source(), ThumbnailView):
                event.source()._pending_internal_drop = (paths, destination, copy)
            else:
                self.files_dropped.emit(paths, destination, copy)
            event.setDropAction(Qt.DropAction.CopyAction if copy else Qt.DropAction.MoveAction)
            event.accept()
            return
        if event.source() is not self:
            event.ignore()
            return
        super().dropEvent(event)
        if event.isAccepted():
            QTimer.singleShot(0, self.order_changed.emit)


class DuplicateCard(QWidget):
    clicked = pyqtSignal()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class DuplicatePreview(QLabel):
    clicked = pyqtSignal()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
            event.accept()
        else:
            super().mouseReleaseEvent(event)


class DuplicateResultsDialog(QDialog):
    """French, image-first summary of already-detected duplicate groups."""

    def __init__(self, groups, errors, count, parent=None, *, resized=False):
        super().__init__(parent)
        self.delete_requested = False
        self.retry_resized = False
        self.recycled = []
        self.resized = resized
        self.group_widgets = {}
        self.groups = [(digest, list(paths)) for digest, paths in groups]
        self.setWindowTitle('Résultats de la recherche des doublons')
        self.resize(760, 680)
        layout = QVBoxLayout(self)
        self.header = QLabel(self)
        self.header.setWordWrap(True)
        layout.addWidget(self.header)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        content = QWidget(scroll)
        groups_layout = QVBoxLayout(content)
        for group in self.groups:
            _, paths = group
            section = QWidget(content)
            section_layout = QVBoxLayout(section)
            section_layout.setContentsMargins(0, 0, 0, 10)
            group_title = QLabel(section)
            section_layout.addWidget(group_title)
            groups_layout.addWidget(section)
            self.group_widgets[id(paths)] = section, group_title
            choices = {}
            cards = {}
            for path in paths:
                card = DuplicateCard(section)
                cards[path] = card
                card.setCursor(Qt.CursorShape.PointingHandCursor)
                row = QHBoxLayout(card)
                row.setContentsMargins(8, 5, 8, 5)
                preview = DuplicatePreview(card)
                preview.setFixedSize(76, 76)
                preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
                preview.setStyleSheet('background: #303030; border: 1px solid #555;')
                pixmap, dimensions = self._preview(path)
                if not pixmap.isNull():
                    preview.setPixmap(pixmap)
                    preview.setToolTip('Ouvrir l’image dans une nouvelle fenêtre')
                    preview.clicked.connect(lambda p=path: self._open_preview(p))
                else:
                    preview.setText('Fichier')
                    preview.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                row.addWidget(preview)
                try:
                    info = Path(path).stat()
                    modified = datetime.fromtimestamp(info.st_mtime).strftime('%d/%m/%Y à %H:%M:%S')
                    size = BrowserTabWidget._format_file_size(info.st_size)
                except OSError:
                    modified, size = 'indisponible', 'indisponible'
                if dimensions:
                    size += f' · {dimensions[0]} × {dimensions[1]} px'
                name = html.escape(Path(path).name)
                safe_path = html.escape(str(path))
                suffix = html.escape(Path(path).suffix.lower() or 'sans extension')
                description = (
                    f'<b>Nom :</b> {name}<br>'
                    f'<b>Format :</b> {suffix}<br>'
                    f'<b>Taille :</b> {html.escape(size)}<br>'
                    f'<b>Modifié le :</b> {html.escape(modified)}<br>'
                    f'<b>Emplacement :</b> {safe_path}')
                details = QLabel(card)
                details.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                details.setTextFormat(Qt.TextFormat.RichText)
                details.setWordWrap(True)
                row.addWidget(details, 1)
                marker = QPushButton(card)
                marker.setFixedWidth(38)
                row.addWidget(marker)
                trash = QPushButton('🗑', card)
                trash.setFixedWidth(38)
                trash.setObjectName('trashDuplicate')
                trash.setToolTip('Envoyer ce fichier à la corbeille')
                trash.setAccessibleName(f'Envoyer {Path(path).name} à la corbeille')
                trash.clicked.connect(lambda checked=False, g=group, p=path, rows=choices, widgets=cards:
                                      self._recycle_one(g, p, rows, widgets))
                row.insertWidget(0, trash)
                choices[path] = (details, description, marker)
                select = lambda p=path, group=paths, rows=choices: self._choose_keeper(group, rows, p)
                card.clicked.connect(select)
                marker.clicked.connect(lambda checked=False, choose=select: choose())
                card.setStyleSheet('QWidget { background: #252525; border-radius: 5px; }')
                section_layout.addWidget(card)
            self._choose_keeper(paths, choices, paths[0])
        if errors:
            failures = QLabel('<b>Fichiers non comparés :</b><br>' +
                              '<br>'.join(html.escape(error) for error in errors), content)
            failures.setWordWrap(True)
            groups_layout.addWidget(failures)
        groups_layout.addStretch()
        scroll.setWidget(content)
        layout.addWidget(scroll, 1)

        buttons = QHBoxLayout()
        buttons.addStretch()
        self.close_button = QPushButton('Fermer', self)
        self.close_button.clicked.connect(self.reject)
        buttons.addWidget(self.close_button)
        if not count and not resized:
            retry = QPushButton('Rechercher les images redimensionnées', self)
            retry.clicked.connect(self._retry)
            buttons.addWidget(retry)
        self.delete_button = QPushButton('Supprimer les doublons', self) if count else None
        if self.delete_button:
            self.delete_button.setStyleSheet('QPushButton { background: #a62626; font-weight: bold; padding: 8px 14px; } QPushButton:hover { background: #c93636; }')
            self.delete_button.clicked.connect(self._delete)
            buttons.addWidget(self.delete_button)
        layout.addLayout(buttons)
        self._update_summary()

    @staticmethod
    def _preview(path, bounds=(72, 72)):
        if not is_image_file(path):
            return QPixmap(), None
        try:
            with Image.open(path) as opened:
                image = ImageOps.exif_transpose(opened).convert('RGBA')
                dimensions = image.size
                image.thumbnail(bounds, Image.Resampling.LANCZOS)
                pixmap = QPixmap.fromImage(QImage(image.tobytes(), image.width, image.height,
                                                 image.width * 4, QImage.Format.Format_RGBA8888).copy())
                return pixmap, dimensions
        except Exception:
            return QPixmap(), None

    def _update_summary(self):
        count = sum(len(paths) - 1 for _, paths in self.groups)
        if not count:
            summary = 'Aucun doublon restant.' if self.recycled else 'Aucun doublon trouvé.'
        else:
            summary = f'<b>{count} fichier(s) en double</b> dans {len(self.groups)} groupe(s).'
            if self.resized:
                summary += ' Images possiblement redimensionnées. Comparez les aperçus avant une mise à la corbeille.'
            summary += ' Cliquez sur une ligne pour choisir le fichier à conserver.'
        self.header.setText(summary)
        if self.delete_button:
            self.delete_button.setVisible(bool(count))
        for number, (_, paths) in enumerate(self.groups, 1):
            _, title = self.group_widgets[id(paths)]
            title.setText(f'<b>GROUPE {number}</b> — {len(paths)} fichiers')

    def _recycle_one(self, group, path, choices, cards):
        digest, paths = group
        reference = next(other for other in paths if other != path)
        removed, failures = recycle_duplicates([(digest, [reference, path])])
        if not removed:
            QMessageBox.warning(self, 'Mise à la corbeille impossible', '\n'.join(failures))
            return
        self.recycled.extend(removed)
        paths.remove(path)
        choices.pop(path)
        card = cards.pop(path)
        card.hide()
        card.deleteLater()
        if len(paths) == 1:
            self.groups.remove(group)
            section, _ = self.group_widgets.pop(id(paths))
            section.hide()
            section.deleteLater()
        else:
            self._choose_keeper(paths, choices, paths[0])
        self._update_summary()

    @staticmethod
    def _choose_keeper(paths, rows, keeper):
        paths.remove(keeper)
        paths.insert(0, keeper)
        for path, (details, description, marker) in rows.items():
            keep = path == keeper
            disposition = 'À CONSERVER' if keep else 'À ENVOYER À LA CORBEILLE'
            details.setText(f'<b>{disposition}</b><br>{description}')
            marker.setText('✓' if keep else '✕')
            marker.setToolTip('Fichier conservé' if keep else 'Cliquer pour conserver ce fichier')
            marker.setAccessibleName(disposition)
            marker.setStyleSheet(f'font-size: 22px; font-weight: bold; color: {"#58db83" if keep else "#ff6464"};')

    def _open_preview(self, path):
        available = self.screen().availableGeometry()
        pixmap, _ = self._preview(path, (int(available.width() * .85), int(available.height() * .85)))
        if pixmap.isNull():
            QMessageBox.warning(self, 'Aperçu indisponible', str(path))
            return
        window = QDialog(self)
        window.setWindowTitle(Path(path).name)
        window.setWindowFlag(Qt.WindowType.WindowMinMaxButtonsHint)
        window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        layout = QVBoxLayout(window)
        image = QLabel(window)
        image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        image.setPixmap(pixmap)
        layout.addWidget(image)
        self.finished.connect(window.close)
        window.show()

    def _retry(self):
        self.retry_resized = True
        self.accept()

    def _delete(self):
        self.delete_requested = True
        self.accept()


class FolderTree(QTreeView):
    files_dropped = pyqtSignal(list, str, bool)
    delete_requested = pyqtSignal(str)
    rename_requested = pyqtSignal(str)
    history_back_requested = pyqtSignal()
    history_forward_requested = pyqtSignal()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.BackButton:
            self.history_back_requested.emit(); event.accept(); return
        if event.button() == Qt.MouseButton.ForwardButton:
            self.history_forward_requested.emit(); event.accept(); return
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_F2:
            if not event.isAutoRepeat() and self.currentIndex().isValid():
                self.rename_requested.emit(self.model().filePath(self.currentIndex()))
            event.accept()
            return
        if event.key() == Qt.Key.Key_Delete:
            if not event.isAutoRepeat() and self.currentIndex().isValid():
                self.delete_requested.emit(self.model().filePath(self.currentIndex()))
            event.accept()
            return
        if event.matches(QKeySequence.StandardKey.Undo):
            from src.ui.history_dialog import undo_operation
            undo_operation(self)
            event.accept()
            return
        super().keyPressEvent(event)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setDragEnabled(True)
        self.setDropIndicatorShown(True)
        self._drop_index = QPersistentModelIndex()
        self.setAutoScroll(False)
        self._drag_position = None
        self._expand_timer = QTimer(self)
        self._expand_timer.setSingleShot(True)
        self._expand_timer.setInterval(700)
        self._expand_timer.timeout.connect(self._expand_hovered_folder)
        self._scroll_timer = QTimer(self)
        self._scroll_timer.setInterval(60)
        self._scroll_timer.timeout.connect(self._scroll_drag)

    def _track_drag(self, position):
        self._drag_position = position
        index = self.indexAt(position)
        if index != self._drop_index:
            self._expand_timer.stop()
            self._drop_index = QPersistentModelIndex(index)
            if index.isValid() and not self.isExpanded(index):
                self._expand_timer.start()
        self.viewport().update()
        if position.y() < 32 or position.y() >= self.viewport().height() - 32:
            if not self._scroll_timer.isActive():
                self._scroll_timer.start()
        else:
            self._scroll_timer.stop()

    def _expand_hovered_folder(self):
        if self._drag_position is not None and self._drop_index.isValid():
            if self.indexAt(self._drag_position) == self._drop_index:
                self.expand(QModelIndex(self._drop_index))

    def _scroll_drag(self):
        if self._drag_position is None:
            self._scroll_timer.stop()
            return
        y = self._drag_position.y()
        direction = -1 if y < 32 else (1 if y >= self.viewport().height() - 32 else 0)
        bar = self.verticalScrollBar()
        bar.setValue(bar.value() + direction * max(1, bar.singleStep()))
        self._track_drag(self._drag_position)

    def _stop_drag(self):
        self._expand_timer.stop()
        self._scroll_timer.stop()
        self._drag_position = None
        self._drop_index = QPersistentModelIndex()
        self.viewport().update()

    def startDrag(self, supported_actions):
        index = self.currentIndex()
        if not index.isValid():
            return
        path = self.model().filePath(index)
        if Path(path) == Path(Path(path).anchor):
            return
        drag = QDrag(self)
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(path)])
        drag.setMimeData(mime)
        set_large_drag_cursors(drag)
        drag.setPixmap(self.model().fileIcon(index).pixmap(64, 64))
        drag.exec(Qt.DropAction.CopyAction | Qt.DropAction.MoveAction, Qt.DropAction.MoveAction)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.setDropAction(drop_action(event))
            event.accept()

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            self._track_drag(event.position().toPoint())
            event.setDropAction(drop_action(event))
            event.accept()
        else:
            self._stop_drag()
            event.ignore()

    def dragLeaveEvent(self, event):
        self._stop_drag()
        super().dragLeaveEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._drop_index.isValid():
            rect = self.visualRect(QModelIndex(self._drop_index))
            rect.setLeft(0)
            rect.setRight(self.viewport().width() - 1)
            paint_destination(self.viewport(), rect)

    def dropEvent(self, event):
        self._stop_drag()
        index = self.indexAt(event.position().toPoint())
        if index.isValid() and event.mimeData().hasUrls():
            from src.utils.file_ops import is_media_file
            paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
            paths = [p for p in paths if Path(p).is_dir() or (Path(p).is_file() and is_media_file(p))]
            copy = drop_action(event) == Qt.DropAction.CopyAction
            self.files_dropped.emit(paths, self.model().filePath(index), copy)
            event.setDropAction(Qt.DropAction.CopyAction if copy else Qt.DropAction.MoveAction)
            event.accept()

ROLE_PATH = Qt.ItemDataRole.UserRole
ROLE_IS_CUSTOM_FAV = Qt.ItemDataRole.UserRole + 1


class BrowserTabWidget(QWidget):
    """
    Independent browser tab representing a folder view with customizable Favorites,
    French Quick Access shortcuts, address bar, folder tree, and thumbnail grid.
    """

    folder_changed = pyqtSignal(str)
    request_fullscreen = pyqtSignal(list, str)  # all_images, clicked_image
    request_floating = pyqtSignal(list, str)
    files_dropped = pyqtSignal(list, str, bool)
    thumbnail_size_saved = pyqtSignal(int)
    open_in_new_tab_requested = pyqtSignal(str)
    favorites_updated = pyqtSignal()
    folder_created = pyqtSignal(str)
    folder_deleted = pyqtSignal(str)
    folder_renamed = pyqtSignal(str, str)

    def __init__(
        self,
        initial_folder: str,
        thumbnail_manager: ThumbnailManager,
        initial_thumb_size: int = 150,
        config_manager=None,
        parent=None,
        defer_load=False,
    ):
        super().__init__(parent)
        self.thumbnail_manager = thumbnail_manager
        self.config = config_manager or (parent.config if hasattr(parent, "config") else None)
        self.current_folder: str = os.path.abspath(initial_folder)
        self.current_thumb_size: int = initial_thumb_size
        self.history_back: list[str] = []
        self.history_forward: list[str] = []
        self.is_navigating_history: bool = False
        self._folder_snapshot = {}
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(400)
        self._refresh_timer.timeout.connect(self._refresh_visible)
        # Poll only visible tabs. Native directory watches on Windows can hold
        # handles that prevent moving or renaming an ancestor of an open folder.
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(1500)
        self._poll_timer.timeout.connect(self._refresh_visible)
        self._poll_timer.start()
        self._duplicate_scan = None
        self._cross_dialog = None

        self._scan_serial = 0
        self._pending = False
        self._repeat = False
        self._deferred = defer_load
        self._init_ui()
        self.thumb_view.reload_network = self.refresh
        self.scan_status = QLabel(self.thumb_view.viewport())
        self.scan_status.setTextFormat(Qt.TextFormat.PlainText)
        self.scan_status.setStyleSheet("padding: 8px; background: #334155; color: white;")
        self.scan_status.hide()
        if not defer_load:
            self.navigate_to(self.current_folder, add_history=False)

    def activate_folder(self):
        if self._deferred:
            self.navigate_to(self.current_folder, add_history=False)
        else:
            # Keep immediate visibility of new files in small local folders.
            self.refresh(only_if_changed=True, background=len(self._folder_snapshot) > 500)

    def _init_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(4, 4, 4, 4)
        main_layout.setSpacing(4)

        # 1. Navigation & Address Bar
        nav_bar = QHBoxLayout()
        nav_bar.setSpacing(6)

        self.btn_back = QPushButton("◀", self)
        self.btn_back.setToolTip("Précédent (Alt + Gauche)")
        self.btn_back.setFixedWidth(32)
        self.btn_back.clicked.connect(self.go_back)
        nav_bar.addWidget(self.btn_back)

        self.btn_forward = QPushButton("▶", self)
        self.btn_forward.setToolTip("Suivant (Alt + Droite)")
        self.btn_forward.setFixedWidth(32)
        self.btn_forward.clicked.connect(self.go_forward)
        nav_bar.addWidget(self.btn_forward)

        self.btn_up = QPushButton("▲", self)
        self.btn_up.setToolTip("Dossier parent (Alt + Haut)")
        self.btn_up.setFixedWidth(32)
        self.btn_up.clicked.connect(self.go_up)
        nav_bar.addWidget(self.btn_up)

        self.breadcrumb = BreadcrumbBar(self)
        self.breadcrumb.navigate_requested.connect(self.navigate_to)
        self.path_edit = self.breadcrumb.edit
        self.path_edit.setPlaceholderText("Entrez le chemin d'un dossier...")
        self.path_edit.returnPressed.connect(self._on_path_entered)
        nav_bar.addWidget(self.breadcrumb, 1)

        # Star Favorite button inside toolbar
        self.btn_fav_star = QPushButton("☆", self)
        self.btn_fav_star.setToolTip("Ajouter/Retirer ce dossier des favoris")
        self.btn_fav_star.setFixedWidth(32)
        self.btn_fav_star.clicked.connect(self.toggle_current_favorite)
        nav_bar.addWidget(self.btn_fav_star)

        self.btn_browse = QPushButton("📁 Parcourir...", self)
        self.btn_browse.clicked.connect(self.browse_folder)
        nav_bar.addWidget(self.btn_browse)

        self.btn_refresh = QPushButton(self)
        self.btn_refresh.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_BrowserReload))
        self.btn_refresh.setIconSize(QSize(22, 22))
        self.btn_refresh.setToolTip("Actualiser (F5)")
        self.btn_refresh.setFixedWidth(32)
        self.btn_refresh.setAccessibleName('Actualiser le dossier')
        self.btn_refresh.setStyleSheet('padding: 3px;')
        self.btn_refresh.clicked.connect(lambda: self.refresh())
        nav_bar.insertWidget(nav_bar.indexOf(self.breadcrumb), self.btn_refresh)

        # 2. Thumbnail Size Controls (Presets up to 600px + Slider + Label)
        nav_bar.addSpacing(8)
        lbl_size = QLabel("Taille :", self)
        nav_bar.addWidget(lbl_size)

        self.combo_presets = QComboBox(self)
        self.combo_presets.addItems([
            "Petites (90px)",
            "Moyennes (160px)",
            "Grandes (260px)",
            "Très grandes (380px)",
            "Géantes (500px)",
            "Maximales (600px)",
        ])
        self.combo_presets.currentIndexChanged.connect(self._on_preset_changed)
        nav_bar.addWidget(self.combo_presets)

        self.slider_size = QSlider(Qt.Orientation.Horizontal, self)
        self.slider_size.setRange(64, 600)
        self.slider_size.setValue(self.current_thumb_size)
        self.slider_size.setFixedWidth(110)
        self.slider_size.valueChanged.connect(self._on_slider_changed)
        nav_bar.addWidget(self.slider_size)

        self.lbl_size_val = QLabel(f"{self.current_thumb_size}px", self)
        self.lbl_size_val.setFixedWidth(46)
        nav_bar.addWidget(self.lbl_size_val)

        main_layout.addLayout(nav_bar)

        sort_bar = QHBoxLayout()
        sort_bar.setSpacing(8)
        sort_label = QLabel('TRIER PAR', self)
        sort_label.setObjectName('sortCriteriaLabel')
        sort_label.setStyleSheet('QLabel { color: #9ecbff; font-weight: 800; letter-spacing: 1px; padding: 5px 7px; background: #18314a; border-radius: 4px; }')
        sort_bar.addWidget(sort_label)
        self.combo_sort = QComboBox(self)
        for label, key in [('Nom', 'name'), ('Date de modification', 'date'),
                           ('Date de création', 'created'), ('Taille du fichier', 'size'),
                           ('Type de fichier', 'type')]:
            self.combo_sort.addItem(label, key)
        saved_sort = self.config.get('sort_by', 'name') if self.config else 'name'
        self.combo_sort.setCurrentIndex(max(0, self.combo_sort.findData(saved_sort)))
        self.combo_order = QComboBox(self)
        self.combo_order.addItem('Croissant ↑', 'asc')
        self.combo_order.addItem('Décroissant ↓', 'desc')
        saved_order = self.config.get('sort_order', 'asc') if self.config else 'asc'
        self.combo_order.setCurrentIndex(max(0, self.combo_order.findData(saved_order)))
        combo_style = ('QComboBox { background: #303d4a; color: white; border: 2px solid #4c8dcc; '
                        'border-radius: 5px; padding: 6px 10px; min-width: 145px; font-weight: 700; } '
                        'QComboBox:hover { border-color: #8bc5ff; background: #394b5b; } '
                        'QComboBox::drop-down { border: 0; width: 24px; }')
        self.combo_sort.setStyleSheet(combo_style)
        self.combo_order.setStyleSheet(combo_style.replace('min-width: 145px', 'min-width: 128px'))
        sort_bar.addWidget(self.combo_sort)
        sort_bar.addWidget(self.combo_order)
        self.btn_videos = QPushButton('Vidéos', self)
        self.btn_videos.setCheckable(True)
        toggle_style = ('QPushButton { background: #50545a; color: white; border: 2px solid #777; '
                        'border-radius: 5px; padding: 6px 14px; font-weight: bold; } '
                        'QPushButton:checked { background: #16853b; border: 2px solid #43f28f; color: white; } '
                        'QPushButton:hover { border-color: #b8c6d4; }')
        self.btn_videos.setStyleSheet(toggle_style)
        self.btn_videos.toggled.connect(lambda checked: self.btn_videos.setText('Vidéos : ON' if checked else 'Vidéos : OFF'))
        self.btn_videos.setText('Vidéos : OFF')
        self.btn_videos.setToolTip('Afficher ou masquer les vidéos ; un double-clic ouvre le lecteur vidéo par défaut')
        self.btn_videos.setChecked(bool(self.config.get('show_videos', False)) if self.config else False)
        sort_bar.addWidget(self.btn_videos)
        self.btn_zips = QPushButton('ZIP : OFF', self)
        self.btn_zips.setCheckable(True)
        self.btn_zips.setStyleSheet(toggle_style)
        self.btn_zips.setChecked(bool(self.config.get('show_zips', False)) if self.config else False)
        self.btn_zips.setText('ZIP : ON' if self.btn_zips.isChecked() else 'ZIP : OFF')
        self.btn_zips.setToolTip('Afficher les archives ZIP ; double-clic pour ouvrir avec Windows')
        self.btn_zips.toggled.connect(self._toggle_zips)
        sort_bar.addWidget(self.btn_zips)
        self.btn_duplicates = QPushButton('Doublons…', self)
        self.btn_duplicates.setToolTip('Rechercher les fichiers identiques et les images aux pixels identiques dans ce dossier uniquement')
        self.btn_duplicates.clicked.connect(lambda: self._find_duplicates())
        sort_bar.addWidget(self.btn_duplicates)
        self.btn_cross_duplicates = QPushButton('Doublons croisés…', self)
        self.btn_cross_duplicates.setToolTip('Comparer un ou plusieurs dossiers avec d’autres dossiers')
        self.btn_cross_duplicates.clicked.connect(lambda: self._open_cross_duplicates())
        sort_bar.addWidget(self.btn_cross_duplicates)
        sort_bar.addStretch()
        hint = QLabel('Ctrl+C : copier  ·  dossier + Ctrl+V : coller dedans  ·  Ctrl+glisser : copier', self)
        hint.setWordWrap(True)
        hint.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        hint.setStyleSheet('color: #888888; padding-right: 8px;')
        main_layout.addLayout(sort_bar)
        main_layout.addWidget(hint)

        # 3. Central Splitter: Left Sidebar (Favorites + Tree) & Right Thumbnail Grid
        self.splitter = QSplitter(Qt.Orientation.Horizontal, self)

        # Left Sidebar container
        left_widget = QWidget(self.splitter)
        left_layout = QVBoxLayout(left_widget)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(2)

        # Favorites header with "+ Ajouter" button
        fav_header = QHBoxLayout()
        fav_header.setContentsMargins(4, 4, 4, 2)
        lbl_fav = QLabel(" ⭐ FAVORIS", left_widget)
        lbl_fav.setStyleSheet("font-weight: bold; color: #0078d4;")
        btn_add_fav = QPushButton("+ Ajouter", left_widget)
        btn_add_fav.setToolTip("Ajouter le dossier courant aux favoris")
        btn_add_fav.setFixedWidth(70)
        btn_add_fav.setStyleSheet("padding: 2px 6px; font-size: 11px;")
        btn_add_fav.clicked.connect(self.add_current_to_favorites)
        fav_header.addWidget(lbl_fav)
        fav_header.addStretch()
        fav_header.addWidget(btn_add_fav)
        self.btn_favorites_menu = QPushButton('⋯', left_widget)
        self.btn_favorites_menu.setToolTip('Importer ou exporter les favoris')
        self.btn_favorites_menu.setFixedWidth(30)
        favorites_menu = QMenu(self.btn_favorites_menu)
        self._add_favorites_exchange_actions(favorites_menu)
        self.btn_favorites_menu.setMenu(favorites_menu)
        fav_header.addWidget(self.btn_favorites_menu)
        left_layout.addLayout(fav_header)

        # Favorites ListWidget
        self.fav_list = FavoritesList(left_widget)
        self.fav_list.order_changed.connect(self._save_favorite_order)
        self.fav_list.files_dropped.connect(self._on_files_dropped)
        self.fav_list.remove_requested.connect(self.remove_custom_favorite)
        self.fav_list.setObjectName("favoritesList")
        self.fav_list.setMaximumHeight(180)
        self.fav_list.setSpacing(1)
        self.fav_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.fav_list.customContextMenuRequested.connect(self._show_fav_context_menu)
        self._populate_favorites()
        self.fav_list.itemClicked.connect(self._on_favorite_clicked)
        left_layout.addWidget(self.fav_list)

        # Folder Tree header
        lbl_tree = QLabel(" 📁 EXPLORATEUR", left_widget)
        lbl_tree.setStyleSheet("font-weight: bold; padding: 4px; color: #888888;")
        left_layout.addWidget(lbl_tree)

        # Folder Tree View
        self.tree_model = FolderModel(self)
        self.tree_model.folder_colors = self.config.get('folder_colors', {}) if self.config else {}
        self._tree_initialized = False
        self.tree_model.setFilter(QDir.Filter.Dirs | QDir.Filter.NoDotAndDotDot | QDir.Filter.Drives)

        self.tree_view = FolderTree(left_widget)
        self.tree_view.history_back_requested.connect(self.go_back)
        self.tree_view.history_forward_requested.connect(self.go_forward)
        self.tree_view.files_dropped.connect(self._on_files_dropped)
        self.tree_view.delete_requested.connect(self._delete_tree_folder)
        self.tree_view.rename_requested.connect(self._rename_tree_folder)
        self.tree_view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tree_view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree_view.customContextMenuRequested.connect(self._show_tree_context_menu)
        self.tree_view.setModel(self.tree_model)
        self.tree_view.setItemDelegate(FolderColorDelegate(self.tree_view))
        for col in range(1, 4):
            self.tree_view.hideColumn(col)
        self.tree_view.setHeaderHidden(True)
        self.tree_view.setIndentation(10)
        self.tree_view.setStyleSheet('QTreeView { padding: 0; } QTreeView::item { padding: 4px 1px; }')
        self.tree_view.setAnimated(False)
        self.tree_view.clicked.connect(self._on_tree_clicked)
        left_layout.addWidget(self.tree_view, 1)

        # Right: Thumbnail Grid
        self.thumb_view = ThumbnailView(self.thumbnail_manager, self.splitter)
        self.thumb_view.cross_duplicates_requested.connect(self._open_cross_duplicates)
        self.thumb_view.history_back_requested.connect(self.go_back)
        self.thumb_view.history_forward_requested.connect(self.go_forward)
        self.thumb_view.favorites_provider = self._favorite_destinations
        self.thumb_view.sort_requested.connect(self._set_sort_from_menu)
        self.fav_list.paste_requested.connect(self.thumb_view.paste_images)
        self.thumb_view.show_videos = self.btn_videos.isChecked()
        self.thumb_view.show_zips = self.btn_zips.isChecked()
        self.btn_videos.toggled.connect(self._toggle_videos)
        self.thumb_view.setThumbnailSize(self.current_thumb_size)
        self.thumb_view.set_sort(self.combo_sort.currentData(), self.combo_order.currentData())
        self.combo_sort.currentIndexChanged.connect(self._on_sort_changed)
        self.combo_order.currentIndexChanged.connect(self._on_sort_changed)
        self.thumb_view.image_double_clicked.connect(self._on_image_double_clicked)
        self.thumb_view.floating_requested.connect(
            lambda path: self.request_floating.emit(list(self.thumb_view.all_files), path))
        self.thumb_view.folder_double_clicked.connect(self.navigate_to)  # Enter subfolder
        self.thumb_view.open_in_new_tab_requested.connect(self.open_in_new_tab_requested)
        self.thumb_view.add_favorite_requested.connect(self.add_folder_to_favorites)
        self.thumb_view.folder_created.connect(self.folder_created)
        self.thumb_view.folder_deleted.connect(self.folder_deleted)
        self.thumb_view.files_dropped.connect(self._on_files_dropped)
        self.thumb_view.thumbnail_size_changed.connect(self._on_view_size_changed)

        self.splitter.addWidget(left_widget)
        self.splitter.addWidget(self.thumb_view)
        self.splitter.setSizes([230, 770])

        main_layout.addWidget(self.splitter, 1)

    def _toggle_videos(self, visible):
        self.thumb_view.set_show_videos(visible)
        if self.config:
            self.config.set('show_videos', visible)

    def _toggle_zips(self, visible):
        self.btn_zips.setText('ZIP : ON' if visible else 'ZIP : OFF')
        self.thumb_view.show_zips = visible
        self.refresh()
        if self.config: self.config.set('show_zips', visible)

    def _open_cross_duplicates(self, folders=None):
        if self._cross_dialog and (self._cross_dialog.isVisible() or self._cross_dialog.scan):
            dialog = self._cross_dialog
        else:
            if self._cross_dialog:
                self._cross_dialog.deleteLater()
            favorites = [(self.fav_list.item(i).text(), self.fav_list.item(i).data(ROLE_PATH))
                         for i in range(self.fav_list.count())]
            dialog = CrossDuplicatesDialog(self.config, favorites, self)
            dialog.files_recycled.connect(lambda: self.refresh())
            self._cross_dialog = dialog
        if folders and not dialog.scan:
            dialog.use_context_folders(folders)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _find_duplicates(self, resized=False, folder=None):
        if self._duplicate_scan is not None: return
        self._duplicate_scan = DuplicateScan(folder or self.current_folder, resized)
        self.btn_duplicates.setEnabled(False)
        message = 'Comparaison des images redimensionnées…' if resized else 'Comparaison exacte des fichiers et images…'
        self._scan_dialog = QProgressDialog(message, 'Annuler', 0, 0, self)
        self._scan_dialog.setWindowTitle('Recherche des doublons')
        self._scan_dialog.setMinimumDuration(0)
        self._scan_dialog.canceled.connect(self._duplicate_scan.cancel)
        self._duplicate_scan.signals.finished.connect(self._duplicates_found)
        QThreadPool.globalInstance().start(self._duplicate_scan)

    def _duplicates_found(self, groups, errors):
        scan = self._duplicate_scan
        self._scan_dialog.close()
        self._duplicate_scan = None
        self.btn_duplicates.setEnabled(True)
        if groups is None or scan.cancelled.is_set(): return
        count = sum(len(paths) - 1 for _, paths in groups)
        dialog = DuplicateResultsDialog(groups, errors, count, self, resized=scan.resized)
        dialog.exec()
        for path in dialog.recycled:
            self.thumbnail_manager.cache.invalidate(path)
        if dialog.recycled and not dialog.delete_requested:
            self.refresh()
        if dialog.retry_resized:
            self._find_duplicates(resized=True, folder=scan.folder)
        elif dialog.delete_requested:
            removed, failures = recycle_duplicates(dialog.groups)
            self.refresh()
            QMessageBox.information(self, 'Doublons', f'{len(removed)} fichier(s) envoyé(s) à la corbeille.' + ('\n' + '\n'.join(failures) if failures else ''))

    @staticmethod
    def _format_file_size(size):
        value = float(size)
        for unit in ('o', 'Ko', 'Mo', 'Go', 'To'):
            if value < 1024 or unit == 'To':
                return f'{value:.0f} {unit}' if unit == 'o' else f'{value:.1f} {unit}'
            value /= 1024

    def _on_sort_changed(self):
        criterion, order = self.combo_sort.currentData(), self.combo_order.currentData()
        self.thumb_view.set_sort(criterion, order)
        if self.config:
            self.config.set('sort_by', criterion)
            self.config.set('sort_order', order)

    def _set_sort_from_menu(self, criterion, order):
        self.combo_sort.blockSignals(True)
        self.combo_order.blockSignals(True)
        self.combo_sort.setCurrentIndex(self.combo_sort.findData(criterion))
        self.combo_order.setCurrentIndex(self.combo_order.findData(order))
        self.combo_sort.blockSignals(False)
        self.combo_order.blockSignals(False)
        self._on_sort_changed()

    def _favorite_destinations(self):
        return [(self.fav_list.item(i).text(), self.fav_list.item(i).data(ROLE_PATH))
                for i in range(self.fav_list.count())]

    def _add_favorites_exchange_actions(self, menu):
        menu.addAction('Exporter les favoris…').triggered.connect(self.export_favorites)
        menu.addAction('Importer les favoris…').triggered.connect(self.import_favorites)

    def export_favorites(self):
        if not self.config:
            return
        filename, _ = QFileDialog.getSaveFileName(self, 'Exporter les favoris', 'TABaTAB_favoris.json', 'Favoris JSON (*.json)')
        if filename:
            try:
                export_favorites(self.config, filename)
            except OSError as error:
                QMessageBox.warning(self, 'Export impossible', str(error))

    def import_favorites(self):
        if not self.config:
            return
        filename, _ = QFileDialog.getOpenFileName(self, 'Importer les favoris', '', 'Favoris JSON (*.json)')
        if filename:
            try:
                import_favorites(self.config, filename)
            except (OSError, ValueError) as error:
                QMessageBox.warning(self, 'Import impossible', str(error))
                return
            self.favorites_updated.emit()
            self._populate_favorites()
            self._update_fav_star_button()
            QMessageBox.information(self, 'Favoris importés', 'Les favoris ont été ajoutés sans doublons. Les dossiers inaccessibles sont conservés et apparaîtront lorsqu’ils seront disponibles.')

    def _show_tree_context_menu(self, pos):
        index = self.tree_view.indexAt(pos)
        path = self.tree_model.filePath(index) if index.isValid() else self.current_folder
        menu = QMenu(self)
        menu.addAction('Nouveau dossier…').triggered.connect(lambda: self._create_tree_folder(path))
        if index.isValid():
            menu.addAction('Doublons croisés…').triggered.connect(lambda: self._open_cross_duplicates([path]))
            menu.addAction('Ouvrir dans l’explorateur').triggered.connect(lambda: open_folder_in_explorer(path))
            colors = menu.addMenu('Couleur du dossier')
            for label, color in [('Rouge vif', '#ff1744'), ('Orange vif', '#ff9100'),
                                 ('Jaune vif', '#ffea00'), ('Vert vif', '#00e676'),
                                 ('Cyan vif', '#00e5ff'), ('Bleu vif', '#2979ff'),
                                 ('Violet vif', '#d500f9'), ('Rose vif', '#ff4081')]:
                action = colors.addAction(label)
                action.setIcon(self._color_swatch(color))
                action.triggered.connect(lambda checked=False, color=color, path=path: self._set_folder_color(path, color))
            colors.addSeparator()
            colors.addAction('Choisir une couleur…').triggered.connect(lambda: self._choose_folder_color(path))
            colors.addAction('Effacer la couleur').triggered.connect(lambda: self._set_folder_color(path, None))
            menu.addAction('Ouvrir dans un nouvel onglet').triggered.connect(lambda: self.open_in_new_tab_requested.emit(path))
            menu.addAction('Ajouter aux favoris').triggered.connect(lambda: self.add_folder_to_favorites(path))
            rename = menu.addAction('Renommer le dossier (F2)')
            rename.setEnabled(Path(path).resolve() != Path(Path(path).resolve().anchor))
            rename.triggered.connect(lambda: self._rename_tree_folder(path))
            delete = menu.addAction('Supprimer le dossier (Suppr)')
            delete.setEnabled(Path(path).resolve() != Path(Path(path).resolve().anchor))
            delete.triggered.connect(lambda: self._delete_tree_folder(path))
        menu.exec(self.tree_view.viewport().mapToGlobal(pos))

    @staticmethod
    def _color_swatch(color):
        from PyQt6.QtGui import QPixmap, QIcon
        pixmap = QPixmap(16, 16)
        pixmap.fill(QColor(color))
        return QIcon(pixmap)

    def _set_folder_color(self, path, color):
        colors = dict(self.config.get('folder_colors', {})) if self.config else dict(self.tree_model.folder_colors)
        key = self.tree_model.color_key(path)
        if color:
            colors[key] = color
        else:
            colors.pop(key, None)
        self.tree_model.folder_colors = colors
        self.tree_model.dataChanged.emit(self.tree_model.index(path), self.tree_model.index(path), [Qt.ItemDataRole.BackgroundRole])
        self.tree_view.viewport().update()
        if self.config:
            self.config.set('folder_colors', colors)

    def _choose_folder_color(self, path):
        initial = QColor(self.tree_model.folder_colors.get(self.tree_model.color_key(path), '#bbdefb'))
        color = QColorDialog.getColor(initial, self, 'Couleur du dossier')
        if color.isValid():
            self._set_folder_color(path, color.name())

    def _rename_tree_folder(self, path):
        source = Path(path).resolve()
        if source == Path(source.anchor):
            return
        name, accepted = QInputDialog.getText(self, 'Renommer le dossier', 'Nouveau nom :', text=source.name)
        if not accepted:
            return
        try:
            destination = rename_folder(str(source), name)
            self.folder_renamed.emit(str(source), destination)
            index = self.tree_model.index(destination)
            self.tree_view.setCurrentIndex(index)
            self.tree_view.scrollTo(index)
        except (ValueError, OSError) as error:
            QMessageBox.warning(self, 'Renommage impossible', str(error))

    def _create_tree_folder(self, parent):
        path = create_folder(self, parent)
        if path:
            self.folder_created.emit(path)
            self.tree_view.expand(self.tree_model.index(parent))

    def _delete_tree_folder(self, path):
        for deleted in delete_folders(self, [path]):
            self.folder_deleted.emit(deleted)

    def _populate_favorites(self):
        """Build shortcuts without touching potentially unavailable network paths."""
        self.fav_list.clear()
        compact_size = QSize(0, 23)
        hidden = self.config.get('hidden_favorites', []) if self.config else []

        # 1. Custom User Favorites first
        custom_favs = self.config.get("custom_favorites", []) if self.config else []
        for fav_path in custom_favs:
            p = Path(fav_path)
            if fav_path:
                item = QListWidgetItem(f"⭐ {p.name}")
                item.setToolTip(fav_path)
                item.setData(ROLE_PATH, str(p.absolute()))
                item.setData(ROLE_IS_CUSTOM_FAV, True)
                item.setSizeHint(compact_size)
                self.fav_list.addItem(item)

        # 2. Standard System Shortcuts
        home = Path.home()
        shortcuts = [
            ("🖼️ Images", home / "Pictures"),
            ("🖥️ Bureau", home / "Desktop"),
            ("📥 Téléchargements", home / "Downloads"),
            ("📄 Documents", home / "Documents"),
            ("🏠 Dossier Personnel", home),
        ]

        for label, path in shortcuts:
            if str(path.absolute()) not in hidden:
                item = QListWidgetItem(label)
                item.setToolTip(str(path))
                item.setData(ROLE_PATH, str(path.absolute()))
                item.setData(ROLE_IS_CUSTOM_FAV, False)
                item.setSizeHint(compact_size)
                self.fav_list.addItem(item)

        # 3. Windows Drives (C:, D:, etc.)
        for drive in QDir.drives():
            drive_path = Path(drive.absoluteFilePath())
            letter = drive_path.drive.rstrip(":")
            if str(drive_path) not in hidden:
                item = QListWidgetItem(f"💾 Disque ({letter}:)")
                item.setToolTip(str(drive_path))
                item.setData(ROLE_PATH, str(drive_path))
                item.setData(ROLE_IS_CUSTOM_FAV, False)
                item.setSizeHint(compact_size)
                self.fav_list.addItem(item)

        for i in range(self.fav_list.count()):
            item = self.fav_list.item(i)
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsDropEnabled)
        order = self.config.get('favorite_order', []) if self.config else []
        if order:
            items = [self.fav_list.takeItem(0) for _ in range(self.fav_list.count())]
            def position(item):
                key = [item.data(ROLE_PATH), bool(item.data(ROLE_IS_CUSTOM_FAV))]
                return order.index(key) if key in order else len(order)
            for item in sorted(items, key=position):
                self.fav_list.addItem(item)

    def _save_favorite_order(self):
        if self.config:
            order = [[self.fav_list.item(i).data(ROLE_PATH), bool(self.fav_list.item(i).data(ROLE_IS_CUSTOM_FAV))]
                     for i in range(self.fav_list.count())]
            self.config.set('favorite_order', order)
            self.favorites_updated.emit()

    def _on_favorite_clicked(self, item: QListWidgetItem):
        path = item.data(ROLE_PATH)
        if path:
            self.navigate_to(path)

    def _show_fav_context_menu(self, pos):
        item = self.fav_list.itemAt(pos)
        if not item:
            menu = QMenu(self)
            self._add_favorites_exchange_actions(menu)
            menu.exec(self.fav_list.viewport().mapToGlobal(pos))
            return

        path = item.data(ROLE_PATH)
        is_custom = item.data(ROLE_IS_CUSTOM_FAV)

        menu = QMenu(self)
        act_open = menu.addAction("📂 Ouvrir")
        act_open.triggered.connect(lambda: self.navigate_to(path))
        menu.addAction('Ouvrir dans l’explorateur').triggered.connect(lambda: open_folder_in_explorer(path))

        act_new_tab = menu.addAction("➕ Ouvrir dans un nouvel onglet")
        act_new_tab.triggered.connect(lambda: self.open_in_new_tab_requested.emit(path))
        menu.addAction('Doublons croisés…').triggered.connect(lambda: self._open_cross_duplicates([path]))

        copy = menu.addAction('Copier les images sélectionnées dans ce dossier')
        copy.setEnabled(bool(self.thumb_view.get_selected_file_paths()))
        copy.triggered.connect(lambda: self.files_dropped.emit(
            [p for p in self.thumb_view.get_selected_file_paths() if Path(p).is_file()], path, True))
        paste = menu.addAction('Coller dans ce dossier (Ctrl+V)')
        mime = QApplication.clipboard().mimeData()
        paste.setEnabled(mime is not None and (mime.hasUrls() or mime.hasImage()))
        paste.triggered.connect(lambda: self.thumb_view.paste_images(path))

        menu.addSeparator()

        act_remove = menu.addAction("🗑 Retirer des favoris")
        act_remove.triggered.connect(lambda: self.remove_custom_favorite(path))

        act_copy = menu.addAction("📋 Copier le chemin")
        act_copy.triggered.connect(lambda: QApplication.clipboard().setText(path))

        menu.addSeparator()
        self._add_favorites_exchange_actions(menu)

        menu.exec(self.fav_list.mapToGlobal(pos))

    def add_current_to_favorites(self):
        self.add_folder_to_favorites(self.current_folder)

    def add_folder_to_favorites(self, path):
        if not path or not self.config or (not network_path(path) and not Path(path).is_dir()):
            return
        favs = list(self.config.get("custom_favorites", []))
        resolved = os.path.abspath(path)
        if not any(Path(fav).absolute() == Path(resolved) for fav in favs):
            favs.append(resolved)
            self.config.set("custom_favorites", favs)
            hidden = self.config.get('hidden_favorites', [])
            self.config.set('hidden_favorites', [fav for fav in hidden if Path(fav).absolute() != Path(resolved)])
            self.favorites_updated.emit()
            self._populate_favorites()
            self._update_fav_star_button()

    def remove_custom_favorite(self, path: str):
        if not self.config:
            return
        favs = list(self.config.get("custom_favorites", []))
        resolved = os.path.abspath(path)
        if resolved in favs:
            favs.remove(resolved)
            self.config.set("custom_favorites", favs)
        else:
            hidden = list(self.config.get('hidden_favorites', []))
            if resolved not in hidden:
                hidden.append(resolved)
                self.config.set('hidden_favorites', hidden)
        self.favorites_updated.emit()
        self._populate_favorites()
        self._update_fav_star_button()

    def toggle_current_favorite(self):
        if not self.current_folder or not self.config:
            return
        favs = list(self.config.get("custom_favorites", []))
        resolved = self.current_folder
        if resolved in favs:
            self.remove_custom_favorite(resolved)
        else:
            self.add_current_to_favorites()

    def _update_fav_star_button(self):
        if not self.config:
            return
        favs = self.config.get("custom_favorites", [])
        resolved = self.current_folder
        if resolved in favs:
            self.btn_fav_star.setText("⭐")
            self.btn_fav_star.setToolTip("Ce dossier est dans vos favoris (cliquer pour retirer)")
        else:
            self.btn_fav_star.setText("☆")
            self.btn_fav_star.setToolTip("Ajouter ce dossier aux favoris")

    def navigate_to(self, folder_path: str, add_history: bool = True):
        resolved_str = os.path.abspath(folder_path)
        remote = network_path(resolved_str)
        if not remote and not os.path.isdir(resolved_str):
            return
        self._deferred = False
        if not self._tree_initialized:
            self.tree_model.setRootPath(QDir.rootPath())
            self._tree_initialized = True
        self._scan_serial += 1
        self._pending = self._repeat = False
        self.scan_status.hide()
        if add_history and not self.is_navigating_history and self.current_folder:
            self.history_back.append(self.current_folder)
            self.history_forward.clear()

        self.current_folder = resolved_str
        self._folder_snapshot = {}
        self.path_edit.setText(resolved_str)
        self.breadcrumb.set_path(resolved_str)
        self._update_fav_star_button()
        self.thumb_view.setFolder(resolved_str, {})
        if remote:
            self.tree_view.clearSelection()
            self._show_scan_status("Ouverture du dossier réseau…")
        else:
            idx = self.tree_model.index(resolved_str)
            if idx.isValid():
                self.tree_view.setCurrentIndex(idx)
                self.tree_view.scrollTo(idx)
        self.refresh()

        self._update_history_buttons()
        self.folder_changed.emit(resolved_str)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.BackButton:
            self.go_back(); event.accept(); return
        if event.button() == Qt.MouseButton.ForwardButton:
            self.go_forward(); event.accept(); return
        super().mousePressEvent(event)

    def go_back(self):
        if self.history_back:
            self.is_navigating_history = True
            prev = self.history_back.pop()
            self.history_forward.append(self.current_folder)
            self.navigate_to(prev, add_history=False)
            self.is_navigating_history = False
            self._update_history_buttons()

    def go_forward(self):
        if self.history_forward:
            self.is_navigating_history = True
            nxt = self.history_forward.pop()
            self.history_back.append(self.current_folder)
            self.navigate_to(nxt, add_history=False)
            self.is_navigating_history = False
            self._update_history_buttons()

    def go_up(self):
        parent = Path(self.current_folder).parent
        if parent != Path(self.current_folder):
            self.navigate_to(str(parent))

    def _show_scan_status(self, message):
        self.scan_status.setText(message)
        self.scan_status.adjustSize()
        self.scan_status.show()
        self.scan_status.raise_()

    def refresh(self, only_if_changed=False, *, background=False):
        if self._deferred:
            return
        if QApplication.instance().property('tabatab_drag_active'):
            self._refresh_timer.start()
            return
        if background or network_path(self.current_folder):
            if self._pending:
                self._repeat |= not only_if_changed
                return
            self._pending = True
            self._only_changes = only_if_changed
            job = FolderScan(self.current_folder, self._scan_serial)
            job.signals.finished.connect(self._scan_finished, Qt.ConnectionType.QueuedConnection)
            QThreadPool.globalInstance().start(job, 1)
            return
        self._scan_serial += 1
        self._pending = False
        try:
            snapshot = scan_folder(self.current_folder)
        except (OSError, ValueError) as error:
            self._show_scan_status(f"Dossier inaccessible — {error}")
            return
        if not only_if_changed or snapshot != self._folder_snapshot:
            self._apply_snapshot(snapshot)

    def _scan_finished(self, serial, snapshot, error):
        if serial != self._scan_serial:
            return
        self._pending = False
        if self._repeat or QApplication.instance().property('tabatab_drag_active'):
            self._repeat = False
            self.refresh()
            return
        if error:
            self._show_scan_status(f"Dossier inaccessible — {error}")
            return
        self.scan_status.hide()
        if not self._only_changes or snapshot != self._folder_snapshot:
            self._apply_snapshot(snapshot)

    def _apply_snapshot(self, snapshot):
        self.scan_status.hide()
        selected = set(self.thumb_view.get_selected_file_paths())
        current = self.thumb_view.currentItem()
        current_path = current.data(ROLE_PATH) if current else None
        scroll = self.thumb_view.verticalScrollBar().value()
        for path, value in self._folder_snapshot.items():
            if snapshot.get(path) != value:
                self.thumbnail_manager.cache.invalidate(str(path))
        self._folder_snapshot = snapshot
        self.thumb_view.setFolder(self.current_folder, snapshot)
        if not selected and not current_path and not scroll:
            return
        for row in range(self.thumb_view.count()):
            item = self.thumb_view.item(row)
            if item.data(ROLE_PATH) == current_path:
                self.thumb_view.setCurrentItem(item)
            item.setSelected(item.data(ROLE_PATH) in selected)
        self.thumb_view.verticalScrollBar().setValue(scroll)

    def _refresh_visible(self):
        if self.isVisible(): self.refresh(only_if_changed=True, background=True)

    def browse_folder(self):
        folder = QFileDialog.getExistingDirectory(
            self, "Sélectionner un dossier d'images", self.current_folder
        )
        if folder:
            self.navigate_to(folder)

    def _on_path_entered(self):
        text = self.path_edit.text().strip()
        if text:
            self.navigate_to(text)

    def _on_tree_clicked(self, index: QModelIndex):
        folder_path = self.tree_model.filePath(index)
        if folder_path:
            self.navigate_to(folder_path)

    def _on_slider_changed(self, value: int):
        self.current_thumb_size = value
        self.lbl_size_val.setText(f"{value}px")
        self.thumb_view.setThumbnailSize(value)
        self.thumbnail_size_saved.emit(value)

    def _on_preset_changed(self, index: int):
        presets = [90, 160, 260, 380, 500, 600]
        if 0 <= index < len(presets):
            size = presets[index]
            self.slider_size.blockSignals(True)
            self.slider_size.setValue(size)
            self.slider_size.blockSignals(False)
            self._on_slider_changed(size)

    def _on_view_size_changed(self, new_size: int):
        self.current_thumb_size = new_size
        self.slider_size.blockSignals(True)
        self.slider_size.setValue(new_size)
        self.slider_size.blockSignals(False)
        self.lbl_size_val.setText(f"{new_size}px")
        self.thumbnail_size_saved.emit(new_size)

    def _on_image_double_clicked(self, file_path: str):
        self.request_fullscreen.emit(self.thumb_view.all_files, file_path)

    def _on_files_dropped(self, source_files: list, target_folder: str, is_copy: bool):
        self.files_dropped.emit(source_files, target_folder, is_copy)

    def _update_history_buttons(self):
        self.btn_back.setEnabled(len(self.history_back) > 0)
        self.btn_forward.setEnabled(len(self.history_forward) > 0)
