import math

from PyQt6.QtCore import QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PyQt6.QtWidgets import QComboBox, QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget


RATIOS = ((1, 1), (3, 4), (2, 3), (9, 16), (4, 3), (3, 2), (16, 9), (21, 9))
ZOOM_STEP = 1.15


def ratio_icon(width, height, color):
    pixmap = QPixmap(26, 22)
    pixmap.fill(Qt.GlobalColor.transparent)
    scale = min(22 / width, 18 / height)
    w, h = width * scale, height * scale
    with QPainter(pixmap) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(color, 1.5))
        painter.drawRect(QRectF((26 - w) / 2, (22 - h) / 2, w, h))
    return QIcon(pixmap)


class RatioCanvas(QWidget):
    changed = pyqtSignal()

    def __init__(self, pixmap, parent=None):
        super().__init__(parent)
        self.pixmap = pixmap
        self.bounds = QRectF(pixmap.rect())
        self.setMinimumSize(160, 120)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.last_drag_point = None
        self.set_ratio(1, 1)

    def set_ratio(self, width, height):
        divisor = math.gcd(width, height)
        self.units = (width // divisor, height // divisor)
        self.max_units = min(self.bounds.width() / self.units[0], self.bounds.height() / self.units[1])
        self.zoom_factor = 1.0
        self._place_crop(self.bounds.center())

    def _place_crop(self, center):
        # Use whole pixels at normal sizes. A tiny source can be enlarged on export.
        units = self.max_units / self.zoom_factor
        whole_units = int(units)
        if self.max_units >= 1:
            units = max(1, whole_units)
        width, height = (unit * units for unit in self.units)

        def place(midpoint, extent, source):
            position = midpoint - extent / 2
            if self.max_units >= 1:
                position = round(position)
            # Keep the smaller of the frame and the image inside the other.
            low, high = sorted((0, source - extent))
            return min(max(low, position), high)

        x = place(center.x(), width, self.bounds.width())
        y = place(center.y(), height, self.bounds.height())
        self.crop = QRectF(x, y, width, height)
        self.changed.emit()
        self.update()

    def output_size(self):
        units = max(1, min(int(self.max_units), round(self.crop.width() / self.units[0])))
        return tuple(unit * units for unit in self.units)

    def zoom(self, factor):
        self.zoom_factor = min(max(1, self.max_units), max(0.001, self.zoom_factor * factor))
        self._place_crop(self.crop.center())

    def wheelEvent(self, event):
        steps = event.angleDelta().y() / 120 or event.pixelDelta().y() / 40
        if steps:
            self.zoom(ZOOM_STEP ** steps)
        event.accept()

    def frame(self):
        available = QRectF(self.rect()).adjusted(20, 20, -20, -20)
        scale = min(available.width() / self.crop.width(), available.height() / self.crop.height())
        width, height = self.crop.width() * scale, self.crop.height() * scale
        center = available.center()
        return QRectF(center.x() - width / 2, center.y() - height / 2, width, height)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor('#171717'))
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        frame = self.frame()
        painter.fillRect(frame, Qt.GlobalColor.black)
        scale = frame.width() / self.crop.width()
        image_rect = QRectF(frame.x() - self.crop.x() * scale, frame.y() - self.crop.y() * scale,
                           self.bounds.width() * scale, self.bounds.height() * scale)
        painter.drawPixmap(image_rect, self.pixmap, self.bounds)
        shade = QPainterPath()
        shade.addRect(QRectF(self.rect()))
        shade.addRect(frame)
        painter.fillPath(shade, QColor(0, 0, 0, 165))
        painter.setPen(QPen(QColor('white'), 2))
        painter.drawRect(frame)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.last_drag_point = event.position()
            self.drag_center = self.crop.center()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()

    def mouseMoveEvent(self, event):
        if self.last_drag_point is not None:
            self._drag_to(event.position())
            event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.last_drag_point is not None:
            self._drag_to(event.position())
            self.last_drag_point = None
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            event.accept()

    def _drag_to(self, point):
        pixels_per_point = self.crop.width() / self.frame().width()
        self._place_crop(self.drag_center - (point - self.last_drag_point) * pixels_per_point)


class RatioDialog(QDialog):
    save_requested = pyqtSignal()

    def __init__(self, pixmap, parent):
        super().__init__(parent)
        self.setWindowTitle('Ratio de l’image')
        available = parent.screen().availableGeometry()
        self.resize(min(900, available.width()), min(680, available.height()))
        layout = QVBoxLayout(self)
        self.canvas = RatioCanvas(pixmap, self)
        layout.addWidget(self.canvas, 1)
        controls = QHBoxLayout()
        layout.addLayout(controls)

        label = QLabel('Ratio', self)
        controls.addWidget(label)
        self.ratio = QComboBox(self)
        label.setBuddy(self.ratio)
        for width, height in RATIOS:
            icon = ratio_icon(width, height, self.ratio.palette().buttonText().color())
            self.ratio.addItem(icon, f'{width}:{height}', (width, height))
        self.ratio.setIconSize(QSize(26, 22))
        self.ratio.currentIndexChanged.connect(self._change_ratio)
        controls.addWidget(self.ratio)
        for text, description, factor in [('−', 'Dézoomer (−)', 1 / ZOOM_STEP), ('+', 'Zoomer (+)', ZOOM_STEP)]:
            button = QPushButton(text, self)
            button.setToolTip(description)
            button.setAccessibleName(description)
            button.setAutoDefault(False)
            button.clicked.connect(lambda checked=False, factor=factor: self.canvas.zoom(factor))
            controls.addWidget(button)
        self.dimensions = QLabel(self)
        self.canvas.changed.connect(self._update_dimensions)
        self._update_dimensions()
        controls.addWidget(self.dimensions)
        controls.addStretch()
        cancel = QPushButton('Annuler', self)
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        controls.addWidget(cancel)
        save = QPushButton('Enregistrer…', self)
        save.setDefault(True)
        save.clicked.connect(self.save_requested.emit)
        controls.addWidget(save)
        self.canvas.setFocus()

    def _change_ratio(self):
        self.canvas.set_ratio(*self.ratio.currentData())
        self.canvas.setFocus()

    def _update_dimensions(self):
        width, height = self.canvas.output_size()
        self.dimensions.setText(f'{width} × {height} px')

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self.canvas.zoom(ZOOM_STEP)
        elif event.key() in (Qt.Key.Key_Minus, Qt.Key.Key_Underscore):
            self.canvas.zoom(1 / ZOOM_STEP)
        else:
            super().keyPressEvent(event)
            return
        event.accept()
