import hashlib
import io
import math
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from PyQt6.QtCore import QPoint, QPointF, Qt
from PyQt6.QtGui import QWheelEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QDialog

import test_v14
from src.ui.filename_search_tab import FilenameSearchTab
from src.ui.print_dialog import ImagePrintDialog, MM
from src.ui.ratio_dialog import RatioDialog
from src.utils.app_update import EXECUTABLE, stage_update
from src.utils.file_ops import crop_image


class ViewerFeatures(unittest.TestCase):
    setUpClass = classmethod(test_v14.NewBehaviors.setUpClass.__func__)
    setUp = test_v14.NewBehaviors.setUp
    tearDown = test_v14.NewBehaviors.tearDown
    viewer = test_v14.NewBehaviors.viewer

    def test_wheel_zoom_out_adds_black_bars_to_preview_and_saved_pixels(self):
        source = Path(self.paths[0])
        Image.new('RGB', (160, 90), 'red').save(source)
        viewer = self.viewer()
        dialog = RatioDialog(viewer.current_pixmap, viewer)
        dialog.ratio.setCurrentText('16:9')
        self.assertTrue(all(not dialog.ratio.itemIcon(i).isNull() for i in range(dialog.ratio.count())))
        canvas = dialog.canvas
        dialog.show()
        self.app.processEvents()
        point = canvas.frame().center()
        event = QWheelEvent(point, QPointF(canvas.mapToGlobal(point.toPoint())),
                            QPoint(), QPoint(0, -240), Qt.MouseButton.NoButton,
                            Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
        self.app.sendEvent(canvas, event)
        frame = canvas.crop
        self.assertLess(frame.left(), 0)
        self.assertGreater(frame.right(), 160)
        preview = canvas.grab().toImage()
        self.assertEqual(preview.pixelColor(math.ceil(canvas.frame().left()) + 5, point.toPoint().y()).name(), '#000000')
        dest = crop_image(source, (frame.left(), frame.top(), frame.right(), frame.bottom()),
                          black_padding=True, output_size=canvas.output_size())
        with Image.open(dest) as saved:
            self.assertEqual(saved.size, (160, 90))
            self.assertEqual(saved.getpixel((0, 0)), (0, 0, 0))
            self.assertEqual(saved.getpixel((80, 45)), (255, 0, 0))
        dialog.close()

    def test_ctrl_p_opens_layout_and_exports_landscape_pdf(self):
        viewer = self.viewer()
        output = self.root / 'print.pdf'
        opened = []

        def capture(dialog):
            opened.append(dialog)
            return dialog.result()

        with patch.object(ImagePrintDialog, 'exec', capture), patch.object(ImagePrintDialog, 'deleteLater'):
            QTest.keyClick(viewer.view, Qt.Key.Key_P, Qt.KeyboardModifier.ControlModifier)
            self.assertEqual(len(opened), 1)
            dialog = opened[0]
            dialog.destination.setCurrentIndex(dialog.destination.count() - 1)
            dialog.orientation.setCurrentText('Paysage')
            dialog.margins[0].setValue(25)
            dialog.scale.setValue(60)
            dialog.horizontal.setCurrentText('Droite')
            page = dialog.page_layout.fullRect(MM)
            self.assertGreater(page.width(), page.height())
            self.assertEqual(dialog.page_layout.paintRect(MM).left(), 25)
            with patch('src.ui.print_dialog.QFileDialog.getSaveFileName', return_value=(str(output), 'PDF')):
                dialog.print_button.click()
            self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
            self.assertTrue(output.read_bytes().startswith(b'%PDF'))

    def test_search_click_uses_sorted_fullscreen_sequence_and_updates_after_move(self):
        with patch.object(FilenameSearchTab, 'refresh'):
            self.window.filename_query.setText('*.png')
            self.window._search_filenames()
        results = self.window.tab_widget.currentWidget()
        results.model.replace(list(self.paths))
        results.order.setCurrentIndex(1)
        self.app.processEvents()
        point = results.grid.visualRect(results.model.index(0, 0)).center()
        QTest.mouseClick(results.grid.viewport(), Qt.MouseButton.LeftButton, pos=point)
        viewer = self.window.fullscreen_viewer
        self.assertTrue(viewer.isFullScreen())
        self.assertEqual(viewer.image_list, self.paths[::-1])
        QTest.keyClick(viewer.view, Qt.Key.Key_Right)
        self.assertEqual(viewer.image_list[viewer.current_index], self.paths[1])
        viewer.close_fullscreen()
        self.assertEqual(results.grid.currentIndex().data(Qt.ItemDataRole.UserRole), self.paths[1])
        target = self.root / 'destination'
        target.mkdir()
        self.window.add_tab(str(target), switch_to=False)
        results.transfer_requested.emit([self.paths[1]], str(target), False)
        moved = str(target / '1.png')
        self.assertFalse(Path(self.paths[1]).exists())
        self.assertIn(moved, results.model.paths)
        self.assertNotIn(self.paths[1], results.model.paths)


class UpdateTests(unittest.TestCase):
    def stage(self, directory, entry=None, bad_hash=False):
        root = 'TABaTAB_Cash_Portable_v9.99'
        name = root + '_Windows_x64.zip'
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, 'w') as archive:
            archive.writestr(root + '/' + EXECUTABLE, b'MZnew app')
            archive.writestr(root + '/_internal/asset', b'new runtime')
            if entry is not None:
                archive.writestr(root + '/' + entry, b'invalid')
        contents = stream.getvalue()
        digest = '0' * 64 if bad_hash else hashlib.sha256(contents).hexdigest()

        def respond(url):
            return io.BytesIO(f'{digest}  {name}\n'.encode() if url.endswith('.sha256') else contents)

        with patch('src.utils.app_update._request', side_effect=respond):
            return stage_update(('9.99', root, name, 'https://example.test/', 'sha256:' + digest), directory)

    def test_stage_validates_download_and_does_not_touch_data_or_old_executable(self):
        with tempfile.TemporaryDirectory() as temporary:
            install = Path(temporary)
            (install / 'data').mkdir()
            settings = install / 'data/settings.json'
            settings.write_bytes(b'preferences')
            (install / EXECUTABLE).write_bytes(b'MZold app')
            stage = self.stage(install)
            self.assertEqual((stage / 'bundle' / EXECUTABLE).read_bytes(), b'MZnew app')
            self.assertEqual((install / EXECUTABLE).read_bytes(), b'MZold app')
            for entry, bad_hash in [('data/settings.json', False), ('_internal/../../outside', False), (None, True)]:
                with self.subTest(entry=entry, bad_hash=bad_hash), self.assertRaises(ValueError):
                    self.stage(install, entry, bad_hash)
            self.assertEqual(list(install.glob('.tabatab-update-*')), [stage])
            self.assertEqual(settings.read_bytes(), b'preferences')
