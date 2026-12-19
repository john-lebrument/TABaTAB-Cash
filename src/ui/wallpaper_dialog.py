from PIL import Image, ImageOps
from PIL.ImageQt import ImageQt
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import QComboBox, QDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout

from src.utils.wallpaper import WALLPAPER_STYLES, set_wallpaper, wallpaper_image


def wallpaper_preview(image, style, size, scale):
    canvas = Image.new('RGB', size, 'black')
    if style in ('Remplir', 'Étendre sur les écrans'):
        return ImageOps.fit(image, size)
    if style == 'Étirer':
        return image.resize(size)
    if style == 'Ajuster':
        thumb = ImageOps.contain(image, size)
    else:
        thumb = image.resize(tuple(max(1, round(d * scale)) for d in image.size))
    if style == 'Mosaïque':
        for y in range(0, size[1], thumb.height):
            for x in range(0, size[0], thumb.width):
                canvas.paste(thumb, (x, y))
    else:
        canvas.paste(thumb, ((size[0] - thumb.width) // 2, (size[1] - thumb.height) // 2))
    return canvas


class WallpaperDialog(QDialog):
    def __init__(self, path, parent):
        super().__init__(parent)
        self.path = path
        self.image = wallpaper_image(path)
        self.setWindowTitle('Papier peint du bureau Windows')
        layout = QVBoxLayout(self)
        self.preview = QLabel(self)
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.preview)
        self.mode = QComboBox(self)
        self.mode.addItems(list(WALLPAPER_STYLES))
        layout.addWidget(self.mode)
        buttons = QHBoxLayout()
        cancel = QPushButton('Annuler', self)
        cancel.clicked.connect(self.reject)
        apply = QPushButton('Définir comme papier peint', self)
        apply.clicked.connect(self._apply)
        buttons.addWidget(cancel)
        buttons.addWidget(apply)
        layout.addLayout(buttons)
        self.mode.currentTextChanged.connect(self._update)
        self._update(self.mode.currentText())

    def _update(self, mode):
        screen = self.screen()
        geometry = screen.virtualGeometry() if mode == 'Étendre sur les écrans' else screen.geometry()
        scale = min(540 / geometry.width(), 320 / geometry.height())
        size = (max(1, round(geometry.width() * scale)), max(1, round(geometry.height() * scale)))
        self.preview.setPixmap(QPixmap.fromImage(ImageQt(wallpaper_preview(self.image, mode, size, scale))))

    def _apply(self):
        try:
            set_wallpaper(self.path, self.mode.currentText())
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, 'Papier peint impossible', str(error))
            return
        self.accept()


def choose_wallpaper(path, parent):
    try:
        dialog = WallpaperDialog(path, parent)
    except (OSError, ValueError) as error:
        QMessageBox.warning(parent, 'Papier peint impossible', str(error))
        return
    dialog.exec()
    dialog.deleteLater()
