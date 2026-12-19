from PyQt6.QtCore import QMarginsF, QRectF, Qt
from PyQt6.QtGui import QPageLayout, QPageSize, QPainter, QPen, QPixmap
from PyQt6.QtPrintSupport import QPrinter, QPrinterInfo
from PyQt6.QtWidgets import (
    QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
    QMessageBox, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)


MM = QPageLayout.Unit.Millimeter


def image_rect(area, pixmap, size_fraction, horizontal, vertical):
    scale = min(area.width() / pixmap.width(), area.height() / pixmap.height()) * size_fraction
    width, height = pixmap.width() * scale, pixmap.height() * scale
    return QRectF(area.x() + (area.width() - width) * horizontal,
                  area.y() + (area.height() - height) * vertical, width, height)


class PrintPreview(QWidget):
    def __init__(self, dialog):
        super().__init__(dialog)
        self.dialog = dialog
        self.setMinimumSize(250, 300)

    def paintEvent(self, event):
        layout = self.dialog.page_layout
        if layout is None:
            return
        page = layout.fullRect(MM)
        scale = min((self.width() - 24) / page.width(), (self.height() - 24) / page.height())
        width, height = page.width() * scale, page.height() * scale
        with QPainter(self) as painter:
            painter.fillRect(self.rect(), Qt.GlobalColor.darkGray)
            painter.translate((self.width() - width) / 2, (self.height() - height) / 2)
            painter.scale(scale, scale)
            painter.fillRect(page, Qt.GlobalColor.white)
            pen = QPen(Qt.GlobalColor.gray, 0)
            pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.drawRect(layout.paintRect(MM))
            self.dialog.draw_image(painter, layout.paintRect(MM))


class ImagePrintDialog(QDialog):
    def __init__(self, pixmap, parent):
        super().__init__(parent)
        self.pixmap = pixmap
        self.page_layout = None
        self.setWindowTitle('Imprimer l’image')
        self.resize(760, 510)
        layout = QHBoxLayout(self)
        self.preview = PrintPreview(self)
        layout.addWidget(self.preview, 1)
        settings = QVBoxLayout()
        layout.addLayout(settings)
        form = QFormLayout()
        settings.addLayout(form)
        self.destination = QComboBox(self)
        for info in QPrinterInfo.availablePrinters():
            self.destination.addItem(info.printerName(), info)
        self.destination.addItem('Enregistrer en PDF', None)
        default = self.destination.findText(QPrinterInfo.defaultPrinterName())
        if default >= 0:
            self.destination.setCurrentIndex(default)
        form.addRow('Imprimante', self.destination)
        self.paper = QComboBox(self)
        form.addRow('Papier', self.paper)
        self.orientation = QComboBox(self)
        self.orientation.addItem('Portrait', QPageLayout.Orientation.Portrait)
        self.orientation.addItem('Paysage', QPageLayout.Orientation.Landscape)
        self.orientation.setCurrentIndex(int(pixmap.width() > pixmap.height()))
        form.addRow('Orientation', self.orientation)
        self.color = QComboBox(self)
        self.color.addItem('Couleur', QPrinter.ColorMode.Color)
        self.color.addItem('Noir et blanc (niveaux de gris)', QPrinter.ColorMode.GrayScale)
        form.addRow('Couleur', self.color)
        self.gray_pixmap = None
        self.margins = []
        for label in ('Marge gauche', 'Marge haute', 'Marge droite', 'Marge basse'):
            margin = QDoubleSpinBox(self)
            margin.setRange(0, 1000)
            margin.setDecimals(1)
            margin.setSuffix(' mm')
            margin.setValue(10)
            form.addRow(label, margin)
            self.margins.append(margin)
            margin.valueChanged.connect(self._layout_changed)
        self.scale = QSpinBox(self)
        self.scale.setRange(1, 100)
        self.scale.setValue(100)
        self.scale.setSuffix(' %')
        form.addRow('Taille dans la zone utile', self.scale)
        self.horizontal = QComboBox(self)
        self.horizontal.addItems(['Gauche', 'Centre', 'Droite'])
        self.horizontal.setCurrentIndex(1)
        form.addRow('Position horizontale', self.horizontal)
        self.vertical = QComboBox(self)
        self.vertical.addItems(['Haut', 'Milieu', 'Bas'])
        self.vertical.setCurrentIndex(1)
        form.addRow('Position verticale', self.vertical)
        self.copies = QSpinBox(self)
        self.copies.setRange(1, 99)
        form.addRow('Exemplaires', self.copies)
        self.status = QLabel(self)
        self.status.setWordWrap(True)
        settings.addWidget(self.status)
        settings.addStretch()
        buttons = QHBoxLayout()
        cancel = QPushButton('Annuler', self)
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        self.print_button = QPushButton(self)
        self.print_button.clicked.connect(self._print)
        buttons.addWidget(self.print_button)
        settings.addLayout(buttons)
        self.destination.currentIndexChanged.connect(self._destination_changed)
        self.paper.currentIndexChanged.connect(self._layout_changed)
        self.orientation.currentIndexChanged.connect(self._layout_changed)
        self.scale.valueChanged.connect(self.preview.update)
        self.horizontal.currentIndexChanged.connect(self.preview.update)
        self.vertical.currentIndexChanged.connect(self.preview.update)
        self.color.currentIndexChanged.connect(self.preview.update)
        self._destination_changed()

    def printer(self):
        info = self.destination.currentData()
        if info is not None:
            printer = QPrinter(info, QPrinter.PrinterMode.HighResolution)
        else:
            printer = QPrinter(QPrinter.PrinterMode.HighResolution)
            printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
        printer.setColorMode(self.color.currentData())
        return printer

    def _destination_changed(self):
        info = self.destination.currentData()
        modes = info.supportedColorModes() if info is not None else []
        monochrome = bool(modes) and QPrinter.ColorMode.Color not in modes
        self.color.model().item(0).setEnabled(not monochrome)
        self.color.setCurrentIndex(1 if monochrome else 0)
        self.color.setToolTip('Cette imprimante ne signale que le noir et blanc.' if monochrome else '')
        self.copies.setEnabled(info is not None)
        self.print_button.setText('Imprimer' if info is not None else 'Enregistrer…')
        default_page = info.defaultPageSize() if info is not None else QPageSize(QPageSize.PageSizeId.A4)
        pages = info.supportedPageSizes() if info is not None else [
            default_page, QPageSize(QPageSize.PageSizeId.Letter), QPageSize(QPageSize.PageSizeId.A3),
        ]
        if default_page.isValid() and default_page not in pages:
            pages.insert(0, default_page)
        self.paper.blockSignals(True)
        self.paper.clear()
        for page in pages or [QPageSize(QPageSize.PageSizeId.A4)]:
            self.paper.addItem(page.name(), page)
        default_index = self.paper.findData(default_page)
        self.paper.setCurrentIndex(max(0, default_index))
        self.paper.blockSignals(False)
        self._layout_changed()

    def _layout_changed(self):
        printer = self.printer()
        printer.setPageSize(self.paper.currentData())
        printer.setPageOrientation(self.orientation.currentData())
        page_layout = printer.pageLayout()
        page_layout.setUnits(MM)
        minimum = page_layout.minimumMargins()
        for control, limit in zip(self.margins, (minimum.left(), minimum.top(), minimum.right(), minimum.bottom())):
            control.blockSignals(True)
            control.setMinimum(limit)
            control.blockSignals(False)
        margins = QMarginsF(*(control.value() for control in self.margins))
        valid = page_layout.setMargins(margins) and not page_layout.paintRect(MM).isEmpty()
        self.page_layout = page_layout if valid else None
        self.print_button.setEnabled(valid)
        self.status.setText('Réduisez les marges pour laisser une zone imprimable.' if not valid else '')
        self.preview.update()

    def draw_image(self, painter, area):
        pixmap = self.pixmap
        if self.color.currentData() == QPrinter.ColorMode.GrayScale:
            if self.gray_pixmap is None:
                # Preserve alpha when converting the preview and PDF to grayscale.
                from PIL.ImageQt import fromqimage, ImageQt
                from PIL import ImageOps
                image = fromqimage(pixmap.toImage()).convert('RGBA')
                gray = ImageOps.grayscale(image).convert('RGBA')
                gray.putalpha(image.getchannel('A'))
                self.gray_pixmap = QPixmap.fromImage(ImageQt(gray))
            pixmap = self.gray_pixmap
        target = image_rect(area, pixmap, self.scale.value() / 100,
                            self.horizontal.currentIndex() / 2, self.vertical.currentIndex() / 2)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawPixmap(target, pixmap, QRectF(pixmap.rect()))

    def _print(self):
        printer = self.printer()
        if printer.outputFormat() == QPrinter.OutputFormat.PdfFormat:
            filename, _ = QFileDialog.getSaveFileName(self, 'Enregistrer le PDF', 'Image.pdf', 'PDF (*.pdf)')
            if not filename:
                return
            printer.setOutputFileName(filename if filename.lower().endswith('.pdf') else filename + '.pdf')
        else:
            printer.setCopyCount(self.copies.value())
        if not printer.setPageLayout(self.page_layout):
            QMessageBox.warning(self, 'Impression impossible', 'L’imprimante refuse cette configuration de page.')
            return
        printer.setFullPage(True)
        painter = QPainter()
        if not painter.begin(printer):
            QMessageBox.warning(self, 'Impression impossible', 'Impossible d’ouvrir la destination choisie.')
            return
        self.draw_image(painter, QRectF(self.page_layout.paintRectPixels(printer.resolution())))
        if not painter.end() or printer.printerState() == QPrinter.PrinterState.Error:
            QMessageBox.warning(self, 'Impression impossible', 'La destination a signalé une erreur.')
            return
        self.accept()
