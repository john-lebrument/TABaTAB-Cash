import threading
import unittest
from unittest.mock import patch
from pathlib import Path
import test_v14
from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtTest import QTest
from src.utils.folder_scan import network_path, scan_folder
from src.ui.main_window import MainWindow


class Responsiveness(unittest.TestCase):
    setUpClass = classmethod(test_v14.NewBehaviors.setUpClass.__func__)
    setUp = test_v14.NewBehaviors.setUp
    tearDown = test_v14.NewBehaviors.tearDown

    def test_slow_share_does_not_block_tabs_or_overwrite_new_folder(self):
        share = r'\\offline.invalid\pictures'
        self.assertTrue(network_path(share))
        started, release = threading.Event(), threading.Event()

        def slow(folder):
            if network_path(folder):
                started.set()
                release.wait(5)
                return {}
            return scan_folder(folder)

        other = self.window.add_tab(str(self.root))
        self.window.tab_widget.setCurrentWidget(self.tab)
        with patch('src.utils.folder_scan.scan_folder', side_effect=slow), patch.object(
                self.tab.tree_model, 'index', wraps=self.tab.tree_model.index) as index:
            try:
                self.tab.navigate_to(share)
                self.assertTrue(started.wait(1))
                self.assertTrue(self.tab._pending)
                self.assertFalse(any(isinstance(c.args[0], str) for c in index.call_args_list))
                self.window.tab_widget.setCurrentWidget(other)
                self.app.processEvents()
                self.assertTrue(other.isVisible())
                self.tab.go_back()
            finally:
                release.set()
            self.window.thumbnail_manager.pool.waitForDone()
            self.app.processEvents()
        self.assertEqual(set(self.grid.all_files), set(self.paths))

    def test_restore_reads_only_active_folder_and_sort_reuses_listing(self):
        self.config.settings.update(tabs=[r'\\offline.invalid\photos', str(self.root)], active_tab=1)
        with patch('src.ui.browser_tab.scan_folder', wraps=scan_folder) as scan, patch(
                'src.utils.folder_scan.scan_folder', return_value={}) as background:
            window = MainWindow(self.config)
            try:
                window.show()
                self.app.processEvents()
                self.assertTrue(window.tab_widget.widget(0)._deferred)
                scan.assert_called_once_with(str(self.root))
                background.assert_not_called()
                with patch.object(Path, 'stat', side_effect=AssertionError):
                    window.get_current_tab_widget().thumb_view.set_sort('created', 'desc')
            finally:
                window.close()
                window.deleteLater()

    def test_four_resize_edges_after_resizing(self):
        self.grid.select_path(self.paths[0])
        QTest.keyClick(self.grid, Qt.Key.Key_B)
        viewer = next(iter(self.window.floating_viewers))
        viewer.resize(480, 320)
        self.app.processEvents()
        for x, y, side in [(1, 160, Qt.Edge.LeftEdge), (478, 160, Qt.Edge.RightEdge),
                           (150, 1, Qt.Edge.TopEdge), (150, 319, Qt.Edge.BottomEdge)]:
            edge = viewer.childAt(QPoint(x, y))
            self.assertEqual(edge.edge, side)
            with patch.object(viewer.windowHandle(), 'startSystemResize') as resize:
                QTest.mouseClick(edge, Qt.MouseButton.LeftButton)
                resize.assert_called_once_with(side)

    def test_share_failure_and_retry_show_results_without_gui_stat(self):
        snapshot = scan_folder(self.root)
        with patch('src.ui.browser_tab.network_path', return_value=True), patch(
                'src.utils.folder_scan.scan_folder', side_effect=[OSError('offline'), snapshot]):
            self.tab.navigate_to(str(self.root))
            self.window.thumbnail_manager.pool.waitForDone()
            self.app.processEvents()
            self.assertIn('offline', self.tab.scan_status.text())
            self.tab.refresh()
            self.window.thumbnail_manager.pool.waitForDone()
            self.app.processEvents()
            self.assertFalse(self.tab.scan_status.isVisible())
            self.assertEqual(set(self.grid.all_files), set(self.paths))

    def test_network_decode_updates_floating_image(self):
        with patch('src.ui.fullscreen_viewer.network_path', return_value=True):
            self.window._on_request_floating(self.paths, self.paths[0])
            viewer = next(iter(self.window.floating_viewers))
            self.window.thumbnail_manager.pool.waitForDone()
            self.app.processEvents()
            self.assertEqual(viewer.current_pixmap.width(), 320)
