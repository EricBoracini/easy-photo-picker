import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from PIL import Image
from PySide6.QtCore import Qt, QItemSelectionModel
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from app import MainWindow, STYLE


class AppTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyleSheet(STYLE)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.folder = self.root / "photos"
        self.folder.mkdir()
        for i in range(4):
            Image.new("RGB", (420, 280), (80+i*35, 140, 100)).save(self.folder/f"photo{i}.jpg")
        (self.folder / "corrupt.png").write_bytes(b"broken file")
        self.window = MainWindow(self.root / "data")
        self.window.show()
        self.window.load_folder(str(self.folder))
        self.wait_for(lambda: len(self.window.model.photos) == 5)

    def tearDown(self):
        self.window.close()
        self.app.processEvents()
        self.temp.cleanup()

    def wait_for(self, predicate, seconds=12):
        until = time.monotonic() + seconds
        while not predicate() and time.monotonic() < until:
            self.app.processEvents()
            QTest.qWait(20)
        self.assertTrue(predicate())

    def test_selection_marks_filters_modes_and_persistence(self):
        w = self.window
        w.select_all()
        self.assertEqual(len(w.selected()), 5)
        w.annotate("flag", "picked")
        w.annotate("rating", 4)
        w.annotate("color", "blue")
        self.assertTrue(all(p.flag == "picked" and p.rating == 4 and p.color == "blue" for p in w.selected()))
        w.flag_filter.setCurrentIndex(1)
        w.star_filter.setCurrentIndex(5)
        w.toggle_filter_color("blue", True)
        self.assertEqual(w.model.rowCount(), 5)
        w.star_filter.setCurrentIndex(6)
        self.assertEqual(w.model.rowCount(), 0)
        w.clear_filters()
        for mode in ("list", "single", "grid"):
            w.set_mode(mode)
            self.assertEqual(w.stack.currentIndex(), {"grid": 0, "list": 1, "single": 2}[mode])
            self.assertEqual(w.current_photo().rating, 4)
            w.fullscreen()
            self.app.processEvents()
            self.assertTrue(w.isFullScreen())
            self.assertTrue(w.overlay.isVisible())
            w.escape()
            self.assertFalse(w.isFullScreen())
        w.background()
        self.assertEqual(w.viewer.background_name, "gray")
        self.assertEqual(w.store.load(w.photos[0].path).color, "blue")
        self.wait_for(lambda: not w.images.pending)
        error = w.images.cache[(str(self.folder / "corrupt.png"), 480)]
        self.assertTrue(error[2])

    def test_hide_restore_and_keyboard_no_marks_while_typing(self):
        w = self.window
        w.select_all()
        w.remove_from_app()
        self.assertEqual(w.model.rowCount(), 0)
        self.assertEqual(len(list(self.folder.iterdir())), 5)
        self.assertTrue(w.store.is_hidden(self.folder / "photo0.jpg"))
        w.restore_hidden()
        self.wait_for(lambda: w.model.rowCount() == 5)
        w.search.setFocus()
        QTest.keyClicks(w.search, "c")
        self.assertEqual(w.search.text(), "c")
        self.assertTrue(all(p.flag == "none" for p in w.photos))
        w.search.clear()
        w.grid.setFocus()
        QTest.keyClick(w.grid, Qt.Key.Key_C)
        self.app.processEvents()
        self.assertEqual(w.current_photo().flag, "picked")

    def test_background_file_move_updates_view_and_marks(self):
        w = self.window
        destination = self.root / "edit"
        destination.mkdir()
        w.selection.setCurrentIndex(w.model.index(1), QItemSelectionModel.SelectionFlag.ClearAndSelect)
        target = w.selected()[0]
        w.annotate("rating", 5)
        w.run_file_operation([target], str(destination), "Movendo fotos", remove=True, transfer=True)
        self.wait_for(lambda: not w.busy)
        self.assertFalse(Path(target.path).exists())
        moved = destination / Path(target.path).name
        self.assertTrue(moved.exists())
        self.assertEqual(w.store.load(moved).rating, 5)
        self.assertEqual(w.model.rowCount(), 4)

    def test_recycle_cancel_never_touches_files(self):
        w = self.window
        w.select_all()
        with patch.object(QMessageBox, "exec", return_value=0):
            with patch("fileops.send_to_trash") as recycle:
                w.trash_selected()
                recycle.assert_not_called()
        self.assertEqual(len(list(self.folder.iterdir())), 5)

    def test_folder_scan_clears_previous_action_targets_immediately(self):
        w = self.window
        self.assertTrue(w.selected())
        new_folder = self.root / "other"
        new_folder.mkdir()
        w.load_folder(str(new_folder))
        self.assertFalse(w.selected())
        self.assertFalse(w.files_button.isEnabled())
        self.assertIsNone(w.viewer.photo)
        self.wait_for(lambda: not w.jobs)
        self.assertEqual(w.model.rowCount(), 0)

    def test_filtered_current_photo_is_always_an_action_target(self):
        w = self.window
        w.photos[0].flag = "picked"
        w.photos[2].flag = "picked"
        w.selection.select(w.model.index(0), QItemSelectionModel.SelectionFlag.ClearAndSelect)
        w.selection.setCurrentIndex(w.model.index(4), QItemSelectionModel.SelectionFlag.NoUpdate)
        w.flag_filter.setCurrentIndex(1)
        self.assertIn(w.viewer.photo, w.selected())
        self.assertEqual(w.viewer.photo.path, w.current_photo().path)
        w.set_mode("single")
        self.assertIn(w.viewer.photo.path, [p.path for p in w.selected()])

    def test_background_cycles_and_persists_all_three_colors(self):
        w = self.window
        w.set_mode("single")
        for color in ("gray", "white", "black"):
            w.background()
            self.assertEqual(w.viewer.background_name, color)
            self.assertEqual(w.settings["background"], color)
        w.fullscreen()
        w.background()
        self.assertEqual(w.viewer.background_name, "gray")
        w.escape()
        import json
        self.assertEqual(json.loads(w.settings_path.read_text(encoding="utf-8"))["background"], "gray")

    def test_metadata_panel_tracks_photo_and_can_hide(self):
        w = self.window
        self.assertTrue(w.metadata.isVisible())
        self.wait_for(lambda: w.metadata.tables["Todos"].rowCount() > 0)
        self.assertEqual(w.metadata.path, w.current_photo().path)
        w.navigate(1)
        self.assertEqual(w.metadata.path, w.current_photo().path)
        w.toggle_metadata()
        self.assertTrue(w.metadata.isHidden())
        self.assertFalse(w.settings["metadata_open"])
        w.toggle_metadata()
        self.assertFalse(w.metadata.isHidden())
        w.deselect()
        self.assertIsNone(w.metadata.path)
        self.assertEqual(w.metadata.tables["Todos"].rowCount(), 0)

    def test_metadata_discards_old_async_result(self):
        w = self.window
        panel = w.metadata
        panel.set_photo(str(self.folder / "photo0.jpg"))
        stale_key = panel.key
        panel.set_photo(str(self.folder / "photo1.jpg"))
        panel.loaded(stale_key, {"Todos": [("Old", "SHOULD NOT APPEAR")]})
        self.assertEqual(panel.tables["Todos"].rowCount(), 0)
        self.assertEqual(panel.filename.text(), "photo1.jpg")


if __name__ == "__main__":
    unittest.main()
