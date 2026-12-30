from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from catalog import Catalog, ScanCancelled
from windows_media import indexed_path


class WindowsMediaTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.catalog = Catalog(self.root / "data" / "catalog.sqlite3")
        self.source = self.root / "Sumber"
        self.source.mkdir()
        self.target = self.root / "Tujuan"
        self.target.mkdir()
        self.folder = self.source / "Foto"
        self.folder.mkdir()
        self.file = self.folder / "Été.txt"
        self.file.write_bytes(b"abc")
        self.key, skipped = self.catalog.scan(self.source, "Media", None, Event(), lambda *_: None)
        self.assertEqual(skipped, 0)
        self.path = "Foto/Été.txt".encode("utf-8")

    def volume(self):
        return next(row for row in self.catalog.volumes() if row["id"] == self.key)

    def test_scan_sync_copy_move_and_delete(self):
        self.assertEqual(self.catalog.local_path(self.volume(), self.path), self.file)
        self.assertEqual(self.catalog.entries(self.key, b"Foto", "", 0, 10)[0]["path"], self.path)
        self.file.write_bytes(b"updated")
        self.assertEqual(self.catalog.sync(self.volume(), Event(), lambda *_: None), (0, 1, 0))
        self.catalog.file_action(self.volume(), self.path, "copy", self.target)
        copied = self.target / self.file.name
        self.assertEqual(copied.read_bytes(), b"updated")
        with self.assertRaises(FileExistsError):
            self.catalog.file_action(self.volume(), self.path, "move", self.target)
        self.assertTrue(self.file.exists())
        copied.unlink()
        target_key, _ = self.catalog.scan(self.target, "Tujuan", None, Event(), lambda *_: None)
        self.catalog.file_action(self.volume(), b"Foto", "move", self.target)
        self.assertFalse(self.folder.exists())
        self.assertEqual((self.target / "Foto" / self.file.name).read_bytes(), b"updated")
        target_volume = next(row for row in self.catalog.volumes() if row["id"] == target_key)
        self.catalog.file_action(target_volume, self.path, "delete")
        self.assertFalse((self.target / "Foto" / self.file.name).exists())

    def test_failed_copy_cleans_up_after_file_is_closed(self):
        with patch("catalog.copy_stream", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                self.catalog.file_action(self.volume(), self.path, "copy", self.target)
        self.assertFalse((self.target / self.file.name).exists())
        self.assertTrue(self.file.exists())

    def test_relink_preserves_index_on_cancellation_and_keeps_annotations(self):
        self.catalog.save_metadata(self.key, self.path, "catatan", "", ["foto"])
        new_root = self.root / "Media di lokasi baru"
        self.source.rename(new_root)
        cancelled = Event()
        cancelled.set()
        with self.assertRaises(ScanCancelled):
            self.catalog.scan(new_root, "Media", self.key, cancelled, lambda *_: None, relink=True)
        self.assertEqual(Path(self.volume()["root"]), self.source)
        self.catalog.scan(new_root, "Media", self.key, Event(), lambda *_: None, relink=True)
        self.assertEqual(self.catalog.local_path(self.volume(), self.path), new_root / "Foto" / self.file.name)
        self.assertEqual(self.catalog.metadata(self.key, self.path), ("catatan", "", ["foto"]))

    def test_portable_names_cannot_access_win32_aliases(self):
        for invalid in (b"../file", b"C:/file", b"/file", b"x//y", b"x\\y",
                        b"x:stream", b"nul.txt", b"con .txt", "LPT².txt".encode(),
                        b"name.", b"name ", b"x?y", b"\xff"):
            with self.subTest(invalid=invalid), self.assertRaises(OSError):
                indexed_path(self.source, invalid)


if __name__ == "__main__":
    unittest.main()
