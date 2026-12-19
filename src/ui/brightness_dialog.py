"""Preview and save a brightness-only adjustment."""
import tempfile
from pathlib import Path

from PIL import Image, ImageEnhance, ImageOps
from PIL.ImageQt import ImageQt
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import QDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QSlider, QVBoxLayout

from src.utils.file_ops import get_unique_destination_path
from src.utils.operation_history import history


def brightness_image(image, percent):
    # Treat transparency independently from the visible pixels.
    if image.mode not in ('RGB', 'RGBA', 'L', 'LA'):
        image = image.convert('RGBA' if 'transparency' in image.info or 'A' in image.getbands() else 'RGB')
    return ImageEnhance.Brightness(image).enhance(1 + percent / 100)


def load_brightness_source(path):
    with Image.open(path) as source:
        if getattr(source, 'n_frames', 1) != 1 or (source.format == 'ICO' and len(source.ico.sizes()) > 1):
            raise ValueError('La luminosité est réservée aux images fixes à une seule page ou taille.')
        return ImageOps.exif_transpose(source), source.format


def save_brightness(path, percent, overwrite=False):
    source = Path(path)
    destination = source if overwrite else get_unique_destination_path(source.parent, f'{source.stem}_luminosite{source.suffix}')
    image, image_format = load_brightness_source(source)
    adjusted = brightness_image(image, percent)
    kwargs = {key: adjusted.info[key] for key in ('icc_profile', 'exif', 'dpi') if key in adjusted.info}
    if image_format == 'JPEG':
        adjusted = adjusted.convert('RGB')
        kwargs.update(quality=95, subsampling=0)
    if image_format == 'ICO':
        kwargs['sizes'] = [adjusted.size]
    with tempfile.NamedTemporaryFile(dir=destination.parent, suffix=destination.suffix, delete=False) as handle:
        temporary = Path(handle.name)
    try:
        adjusted.save(temporary, format=image_format, **kwargs)
        with Image.open(temporary) as encoded:
            if encoded.size != adjusted.size:
                raise ValueError('Le format de sortie ne conserve pas les dimensions de l’image.')
        history.commit_save('Luminosité', temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)
    return str(destination)


class BrightnessDialog(QDialog):
    def __init__(self, path, parent=None):
        super().__init__(parent)
        self.path = path
        self.saved_path = None
        image, _ = load_brightness_source(path)
        image.thumbnail((780, 500), Image.Resampling.LANCZOS)
        self.source = image
        self.setWindowTitle('Luminosité')
        layout = QVBoxLayout(self)
        self.preview = QLabel(self)
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.preview)
        row = QHBoxLayout()
        row.addWidget(QLabel('Assombrir', self))
        self.slider = QSlider(Qt.Orientation.Horizontal, self)
        self.slider.setRange(-100, 100)
        self.slider.setAccessibleName('Luminosité')
        row.addWidget(self.slider, 1)
        row.addWidget(QLabel('Éclaircir', self))
        self.value = QLabel('0 %', self)
        self.value.setMinimumWidth(55)
        row.addWidget(self.value)
        reset = QPushButton('Réinitialiser', self)
        reset.clicked.connect(lambda: self.slider.setValue(0))
        row.addWidget(reset)
        layout.addLayout(row)
        buttons = QHBoxLayout()
        cancel = QPushButton('Annuler', self)
        cancel.clicked.connect(self.reject)
        self.copy = QPushButton('Enregistrer une copie', self)
        self.copy.clicked.connect(lambda: self._save(False))
        self.overwrite = QPushButton('Remplacer l’original', self)
        self.overwrite.clicked.connect(lambda: self._save(True))
        buttons.addWidget(cancel)
        buttons.addStretch()
        buttons.addWidget(self.copy)
        buttons.addWidget(self.overwrite)
        layout.addLayout(buttons)
        self.slider.valueChanged.connect(self._update)
        self._update(0)

    def _update(self, value):
        self.value.setText(f'{value:+d} %' if value else '0 %')
        self.preview.setPixmap(QPixmap.fromImage(ImageQt(brightness_image(self.source, value).convert('RGBA'))))
        self.copy.setEnabled(value != 0)
        self.overwrite.setEnabled(value != 0)

    def _save(self, overwrite):
        try:
            self.saved_path = save_brightness(self.path, self.slider.value(), overwrite)
        except (OSError, ValueError, KeyError) as error:
            QMessageBox.warning(self, 'Enregistrement impossible', str(error))
            return
        self.accept()


def edit_brightness(path, parent):
    try:
        dialog = BrightnessDialog(path, parent)
    except (OSError, ValueError) as error:
        QMessageBox.warning(parent, 'Luminosité indisponible', str(error))
        return None
    dialog.exec()
    result = dialog.saved_path
    dialog.deleteLater()
    return result
