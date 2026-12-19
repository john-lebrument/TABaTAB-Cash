import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ['QT_QPA_PLATFORM'] = 'offscreen'

from PIL import Image, ImageDraw, ImageOps
from PyQt6.QtCore import QRectF, Qt, QThreadPool
from PyQt6.QtGui import QColor, QImage, QPainter, QPixmap
from PyQt6.QtPrintSupport import QPrinter
from PyQt6.QtWidgets import QApplication

from src.ui.brightness_dialog import BrightnessDialog, save_brightness
from src.ui.print_dialog import ImagePrintDialog
from src.ui.visual_search_tab import VisualSearchScope, VisualSearchTab
from src.ui.wallpaper_dialog import wallpaper_preview
from src.utils.file_ops import move_file, rename_images, crop_image
from src.utils.operation_history import history
from src.utils.image_loader import ThumbnailManager
from src.utils.visual_search import search_images
from src.utils.wallpaper import WALLPAPER_STYLES, set_wallpaper


class NewFeatures(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.first = len(history.entries)

    def tearDown(self):
        for operation in history.entries[self.first:]:
            history.discard(operation)
        self.temp.cleanup()

    def test_visual_search_variants_and_scope(self):
        reference = Image.new('RGB', (240, 180), '#69421b')
        draw = ImageDraw.Draw(reference)
        draw.rectangle((30, 25, 100, 120), fill='#ff4444')
        draw.ellipse((140, 50, 210, 145), fill='#0066ee')
        draw.polygon([(100, 20), (100, 100), (160, 30)], fill='#d9ef35')
        source = self.root / 'image.png'
        reference.save(source)
        sub = self.root / 'sub'
        sub.mkdir()
        resized = self.root / 'resized.jpg'
        reference.resize((120, 90)).save(resized, quality=75)
        cropped = sub / 'crop.png'
        reference.crop((30, 22, 210, 157)).save(cropped)
        mirrored = sub / 'mirror.png'
        ImageOps.mirror(reference).save(mirrored)
        other = self.root / 'other.png'
        unrelated = Image.new('RGB', (240, 180), 'blue')
        ImageDraw.Draw(unrelated).rectangle((0, 0, 240, 90), fill='white')
        unrelated.save(other)
        results, errors = search_images(source, [self.root], True, 82)
        self.assertFalse(errors)
        self.assertIn(str(resized), results)
        self.assertIn(str(cropped), results)
        self.assertIn(str(mirrored), results)
        self.assertNotIn(str(other), results)
        self.assertNotIn(str(source), results)
        flat_results, _ = search_images(source, [self.root], False, 82)
        self.assertEqual(set(flat_results), {str(resized)})
        cancelled, _ = search_images(source, [self.root], True, 82, lambda: True)
        self.assertFalse(cancelled)

    def test_brightness_undo_and_consecutive_edits(self):
        path = self.root / 'alpha.png'
        Image.new('RGBA', (16, 8), (50, 100, 150, 78)).save(path)
        before = path.read_bytes()
        dialog = BrightnessDialog(str(path))
        dialog.slider.setValue(20)
        self.assertTrue(dialog.overwrite.isEnabled())
        self.assertEqual(path.read_bytes(), before)
        dialog.reject()
        save_brightness(path, 50, True)
        after = path.read_bytes()
        with Image.open(path) as image:
            self.assertEqual(image.getpixel((0, 0)), (75, 150, 225, 78))
        save_brightness(path, -50, True)
        history.undo()
        self.assertEqual(path.read_bytes(), after)
        history.undo()
        self.assertEqual(path.read_bytes(), before)
        copied = Path(save_brightness(path, 20))
        self.assertTrue(copied.exists())
        history.undo()
        self.assertFalse(copied.exists())
        self.assertEqual(path.read_bytes(), before)

    def test_visual_search_tab_runs_worker_and_opens_ranked_result(self):
        source = self.root / 'image.png'
        Image.new('RGB', (40, 30), 'red').save(source)
        second = self.root / 'second.png'
        Image.new('RGB', (20, 15), 'red').save(second)
        scope = VisualSearchScope(str(source), None)
        self.assertEqual(scope.roots, [str(self.root)])
        self.assertTrue(scope.start.isEnabled())
        manager = ThumbnailManager()
        tab = VisualSearchTab(str(source), scope.roots, True, 82, manager)
        tab.refresh()
        QThreadPool.globalInstance().waitForDone()
        self.app.processEvents()
        self.assertIsNone(tab.job)
        self.assertEqual(tab.model.paths, [str(second)])
        self.assertIn('100 %', tab.model.index(0, 0).data(Qt.ItemDataRole.DisplayRole))
        opened = []
        tab.open_image.connect(lambda paths, selected: opened.append((paths, selected)))
        tab._open_image(tab.model.index(0, 0))
        self.assertEqual(opened, [([str(second)], str(second))])
        manager.pool.waitForDone()
        tab.close()
        scope.reject()

    def test_history_move_rename_and_conflict(self):
        source = self.root / 'original.png'
        Image.new('RGB', (20, 20), 'red').save(source)
        original = source.read_bytes()
        target = self.root / 'destination'
        target.mkdir()
        moved = move_file(source, target)
        renamed = Path(rename_images([moved], 'nouveau')[0][1])
        crop_image(renamed, (0, 0, 10, 10), overwrite=True)
        history.undo()
        self.assertEqual(renamed.read_bytes(), original)
        history.undo()
        self.assertEqual(moved.read_bytes(), original)
        source.write_bytes(b'other file')
        with self.assertRaises(FileExistsError):
            history.undo()
        self.assertEqual(source.read_bytes(), b'other file')
        self.assertTrue(moved.exists())
        source.unlink()
        history.undo()
        self.assertEqual(source.read_bytes(), original)

    def test_print_color_and_grayscale(self):
        pixmap = QPixmap(24, 24)
        pixmap.fill(QColor('red'))
        dialog = ImagePrintDialog(pixmap, None)
        dialog.destination.setCurrentIndex(dialog.destination.count() - 1)
        self.assertEqual(dialog.printer().colorMode(), QPrinter.ColorMode.Color)
        canvas = QImage(24, 24, QImage.Format.Format_RGB32)
        with QPainter(canvas) as painter:
            dialog.draw_image(painter, QRectF(0, 0, 24, 24))
        self.assertEqual(canvas.pixelColor(12, 12), QColor('red'))
        dialog.color.setCurrentIndex(1)
        self.assertEqual(dialog.printer().colorMode(), QPrinter.ColorMode.GrayScale)
        with QPainter(canvas) as painter:
            dialog.draw_image(painter, QRectF(0, 0, 24, 24))
        color = canvas.pixelColor(12, 12)
        self.assertEqual(color.red(), color.green())
        self.assertEqual(color.green(), color.blue())
        dialog.reject()

    def test_wallpaper_modes_and_native_call(self):
        image = Image.new('RGB', (30, 20), 'red')
        path = self.root / 'image.png'
        image.save(path)
        self.assertEqual(len(WALLPAPER_STYLES), 6)
        for mode in WALLPAPER_STYLES:
            preview = wallpaper_preview(image, mode, (160, 90), 0.5)
            self.assertEqual(preview.size, (160, 90))
        self.assertEqual(wallpaper_preview(image, 'Centrer', (160, 90), 0.5).getpixel((0, 0)), (0, 0, 0))
        with patch.dict(os.environ, {'LOCALAPPDATA': str(self.root)}), \
                patch('winreg.OpenKey'), patch('winreg.QueryValueEx', return_value=('0', 1)), \
                patch('winreg.SetValueEx') as set_value, patch('ctypes.WinDLL') as dll:
            native = dll.return_value.SystemParametersInfoW
            native.return_value = 1
            destination = set_wallpaper(path, 'Remplir')
            self.assertTrue(destination.is_file())
            self.assertEqual(set_value.call_args_list[0].args[-1], '10')
            native.assert_called_once_with(0x0014, 0, str(destination), 3)


if __name__ == '__main__':
    unittest.main()
