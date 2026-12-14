import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageChops
from PIL.ImageQt import fromqpixmap
from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QDialog

import test_v14
from src.ui.fullscreen_viewer import CropConfirmDialog
from src.ui.ratio_dialog import RATIOS, RatioDialog
from src.utils.file_ops import crop_image


class RatioTests(unittest.TestCase):
    setUpClass = classmethod(test_v14.NewBehaviors.setUpClass.__func__)
    setUp = test_v14.NewBehaviors.setUp
    tearDown = test_v14.NewBehaviors.tearDown
    viewer = test_v14.NewBehaviors.viewer

    def test_shortcut_and_preview_in_both_viewers(self):
        fullscreen = self.viewer()
        self.window._on_request_floating(self.paths, self.paths[0])
        floating = next(iter(self.window.floating_viewers))

        def edit(dialog):
            dialog.show()
            self.app.processEvents()
            canvas = dialog.canvas
            for index, (width, height) in enumerate(RATIOS):
                dialog.ratio.setCurrentIndex(index)
                self.assertAlmostEqual(canvas.frame().width() / canvas.frame().height(), width / height)
                out_width, out_height = canvas.output_size()
                self.assertEqual(out_width * height, out_height * width)
            dialog.ratio.setCurrentText('16:9')
            original = canvas.crop
            QTest.keyClick(canvas, Qt.Key.Key_Plus, Qt.KeyboardModifier.KeypadModifier)
            self.assertLess(canvas.crop.width(), original.width())
            QTest.keyClick(canvas, Qt.Key.Key_Minus)
            self.assertEqual(canvas.crop.size(), original.size())
            QTest.keyClick(canvas, Qt.Key.Key_Equal)
            self.assertLess(canvas.crop.width(), original.width())
            QTest.keyClick(canvas, Qt.Key.Key_Minus, Qt.KeyboardModifier.KeypadModifier)
            self.assertEqual(canvas.crop.size(), original.size())
            QTest.keyClick(canvas, Qt.Key.Key_Plus)
            center = canvas.frame().center().toPoint()
            end = center + QPoint(40, 30)
            before_drag = canvas.crop
            QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=center)
            QTest.mouseMove(canvas, end)
            QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=end)
            self.assertLess(canvas.crop.left(), before_drag.left())
            self.assertLess(canvas.crop.top(), before_drag.top())
            self.assertTrue(canvas.bounds.contains(canvas.crop))
            QTest.keyClick(canvas, Qt.Key.Key_Escape)
            self.assertFalse(dialog.isVisible())
            return dialog.result()

        opened = []

        def capture(dialog):
            # Run assertions outside Qt's key event handler.
            opened.append(dialog)
            return dialog.result()

        with patch.object(RatioDialog, 'exec', capture), patch.object(RatioDialog, 'deleteLater'):
            for viewer in (fullscreen, floating):
                with self.subTest(floating=viewer.floating):
                    QTest.keyClick(viewer.view, Qt.Key.Key_A)
                    self.assertTrue(opened)
                    edit(opened.pop())
                    self.assertTrue(viewer.isVisible())
                    self.assertEqual(viewer.rotation_degrees, 0)
                    QTest.keyClick(viewer.view, Qt.Key.Key_R)
                    self.assertEqual(viewer.rotation_degrees, 90)

    def test_copy_and_overwrite_save_the_previewed_source_pixels(self):
        source = Path(self.paths[0])
        original = source.read_bytes()
        fullscreen = self.viewer()
        fullscreen.rotate_image(90)
        fullscreen.mirror_image()

        def edit(dialog):
            dialog.ratio.setCurrentText('16:9')
            dialog.canvas.zoom(1.7)
            frame = dialog.canvas.crop
            box = (frame.left(), frame.top(), frame.right(), frame.bottom())
            expected = fromqpixmap(fullscreen.current_pixmap).convert('RGB').crop(box)
            dialog.save_requested.emit()
            with Image.open(fullscreen.image_list[fullscreen.current_index]) as saved:
                self.assertEqual(saved.width * 9, saved.height * 16)
                self.assertIsNone(ImageChops.difference(saved.convert('RGB'), expected).getbbox())
            return dialog.result()

        def choose(confirm):
            confirm.choice = choice
            return QDialog.DialogCode.Accepted

        with patch.object(RatioDialog, 'exec', edit), patch.object(CropConfirmDialog, 'exec', choose):
            choice = 'copy'
            fullscreen.open_ratio()
            copy = Path(fullscreen.image_list[fullscreen.current_index])
            self.assertEqual(copy.name, '0_ratio_16x9.png')
            self.assertEqual(source.read_bytes(), original)
            copied = copy.read_bytes()
            choice = 'overwrite'
            fullscreen.open_ratio()
            self.assertEqual(Path(fullscreen.image_list[fullscreen.current_index]), copy)
            self.assertNotEqual(copy.read_bytes(), copied)
            self.assertEqual(sorted(self.root.glob('*ratio*')), [copy])

    def test_failed_ratio_overwrite_leaves_multipage_source_intact(self):
        source = self.root / 'pages.tiff'
        first = Image.new('RGB', (32, 24), 'red')
        second = Image.new('RGB', (32, 24), 'blue')
        first.save(source, save_all=True, append_images=[second])
        original = source.read_bytes()
        with self.assertRaises(ValueError):
            crop_image(source, (0, 0, 16, 9), overwrite=True, output_size=(16, 9))
        self.assertEqual(source.read_bytes(), original)

    def test_tiny_source_still_exports_the_exact_ratio(self):
        source = Path(self.paths[0])
        Image.new('RGB', (3, 5), 'red').save(source)
        viewer = self.viewer()
        dialog = RatioDialog(viewer.current_pixmap, viewer)
        dialog.ratio.setCurrentText('16:9')
        frame = dialog.canvas.crop
        dest = crop_image(source, (frame.left(), frame.top(), frame.right(), frame.bottom()),
                          output_size=dialog.canvas.output_size())
        with Image.open(dest) as saved:
            self.assertEqual(saved.size, (16, 9))
            self.assertEqual(saved.getpixel((0, 0)), (255, 0, 0))
