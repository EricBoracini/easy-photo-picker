from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch

from backend import Photo, Store
from fileops import _RecycleSink, send_to_trash, transfer_photo


class FileOperationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.source = root / "photo.jpg"
        self.source.write_bytes(b"original photo bytes")
        self.folder = root / "destination"
        self.folder.mkdir()
        self.target = self.folder / self.source.name
        self.store = Store(root / "annotations")
        self.addCleanup(self.store.close)
        self.photo = Photo(str(self.source), "picked", 4, "purple")
        self.store.save(self.photo)

    def transfer(self, move):
        return transfer_photo(self.photo, str(self.folder), move, self.store)

    def test_copy_preserves_bytes_timestamp_and_marks_at_both_paths(self):
        old_time = 1_700_000_000_000_000_000
        os.utime(self.source, ns=(old_time, old_time))
        self.assertEqual(self.transfer(False), str(self.target))
        self.assertEqual(self.target.stat().st_mtime_ns, self.source.stat().st_mtime_ns)
        self.assertEqual(self.target.read_bytes(), self.source.read_bytes())
        self.assertEqual(self.store.load(self.target), Photo(str(self.target), "picked", 4, "purple"))
        self.assertEqual(self.store.load(self.source), self.photo)
        self.assertFalse(self.store.is_hidden(self.source))

    def test_move_saves_synced_copy_before_removing_source(self):
        save = self.store.save
        sync = os.fsync

        def verify_at_save(photo):
            fsync.assert_called_once()
            self.assertEqual(self.target.read_bytes(), self.source.read_bytes())
            save(photo)

        with patch("fileops.os.fsync", wraps=sync) as fsync:
            with patch.object(self.store, "save", side_effect=verify_at_save):
                self.assertEqual(self.transfer(True), str(self.target))
        self.assertFalse(self.source.exists())
        self.assertEqual(self.target.read_bytes(), b"original photo bytes")
        self.assertEqual(self.store.load(self.target), Photo(str(self.target), "picked", 4, "purple"))

    def test_move_clears_stale_destination_exclusion(self):
        self.store.set_hidden(self.target, True)
        self.assertEqual(self.transfer(True), str(self.target))
        self.assertFalse(self.store.is_hidden(self.target))
        self.assertFalse(self.source.exists())
        self.assertEqual(self.store.load(self.target).flag, "picked")

    def test_existing_target_is_never_overwritten(self):
        self.target.write_bytes(b"existing bytes")
        with self.assertRaises(FileExistsError):
            self.transfer(True)
        self.assertEqual(self.target.read_bytes(), b"existing bytes")
        self.assertEqual(self.source.read_bytes(), b"original photo bytes")

    def test_target_created_at_exclusive_open_survives(self):
        original_open = Path.open

        def open_with_competitor(path, mode="r", *args, **kwargs):
            if path == self.target and mode == "xb":
                with original_open(path, "xb") as competing_file:
                    competing_file.write(b"competitor bytes")
            return original_open(path, mode, *args, **kwargs)

        with patch.object(Path, "open", open_with_competitor):
            with self.assertRaises(FileExistsError):
                self.transfer(True)
        self.assertEqual(self.target.read_bytes(), b"competitor bytes")
        self.assertTrue(self.source.exists())

    def test_rejects_source_folder_even_through_path_alias(self):
        with self.assertRaisesRegex(ValueError, "source folder"):
            transfer_photo(self.photo, str(self.folder / ".."), True, self.store)
        self.assertEqual(self.source.read_bytes(), b"original photo bytes")

    def test_failed_copy_removes_partial_target_and_keeps_source(self):
        def interrupted_copy(source, target):
            target.write(source.read(5))
            raise OSError("copy interrupted")

        with patch("fileops.shutil.copyfileobj", side_effect=interrupted_copy):
            with self.assertRaisesRegex(OSError, "copy interrupted"):
                self.transfer(True)
        self.assertFalse(self.target.exists())
        self.assertEqual(self.source.read_bytes(), b"original photo bytes")
        self.assertEqual(self.store.load(self.target), Photo(str(self.target)))

    def test_fsync_failure_rolls_back_before_annotation(self):
        with patch("fileops.os.fsync", side_effect=OSError("sync failed")):
            with patch.object(self.store, "save") as save:
                with self.assertRaisesRegex(OSError, "sync failed"):
                    self.transfer(True)
                save.assert_not_called()
        self.assertFalse(self.target.exists())
        self.assertEqual(self.source.read_bytes(), b"original photo bytes")

    def test_save_failure_removes_copy_and_keeps_source(self):
        with patch.object(self.store, "save", side_effect=OSError("save failed")):
            with self.assertRaisesRegex(OSError, "save failed"):
                self.transfer(True)
        self.assertFalse(self.target.exists())
        self.assertEqual(self.source.read_bytes(), b"original photo bytes")
        self.assertEqual(self.store.load(self.source), self.photo)

    def test_source_unlink_failure_leaves_completed_copy_and_original(self):
        unlink = Path.unlink

        def refuse_source(path):
            if path == self.source:
                raise PermissionError("source locked")
            unlink(path)

        with patch.object(Path, "unlink", refuse_source):
            with self.assertRaisesRegex(PermissionError, "source locked"):
                self.transfer(True)
        self.assertEqual(self.source.read_bytes(), self.target.read_bytes())
        self.assertEqual(self.store.load(self.target).flag, "picked")

    def test_recycle_failure_propagates_and_leaves_original(self):
        with patch("fileops.send2trash", side_effect=OSError("recycle unavailable")) as recycle:
            with self.assertRaisesRegex(OSError, "recycle unavailable"):
                send_to_trash(self.source)
        recycle.assert_called_once_with(str(self.source))
        self.assertEqual(self.source.read_bytes(), b"original photo bytes")


@unittest.skipUnless(os.name == "nt", "Windows COM progress sink")
class RecycleSinkTests(unittest.TestCase):
    def setUp(self):
        import pythoncom
        from win32com.server.exception import COMException
        from win32com.shell import shellcon

        self.com_error = pythoncom.com_error
        self.flag = shellcon.TSF_DELETE_RECYCLE_IF_POSSIBLE
        self.make_sink = lambda: _RecycleSink(self.flag, COMException)
        self.sink = self.make_sink()

    def test_pre_delete_vetoes_non_recycle_operation(self):
        with self.assertRaisesRegex(self.com_error, "cannot recycle"):
            self.sink.PreDeleteItem(0, None)
        self.assertFalse(self.sink.approved)
        self.assertFalse(self.sink.recycled)

    def test_post_delete_requires_recycle_item_and_successful_hresult(self):
        for hr, item, message in [
            (0, None, "did not report"),
            (-2147024891, object(), "0x80070005"),
            (0x80070005, object(), "0x80070005"),
        ]:
            with self.subTest(hr=hr, item=item):
                self.sink = self.make_sink()
                self.sink.PreDeleteItem(self.flag, None)
                with self.assertRaisesRegex(self.com_error, message):
                    self.sink.PostDeleteItem(self.flag, None, hr, item)
                self.assertFalse(self.sink.recycled)

    def test_post_delete_accepts_confirmed_recycle_item(self):
        self.sink.PreDeleteItem(self.flag, None)
        self.sink.PostDeleteItem(self.flag, None, 0, object())
        self.assertTrue(self.sink.recycled)


if __name__ == "__main__":
    unittest.main()
