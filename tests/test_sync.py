import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from catalog import Catalog, ScanCancelled


class SyncTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.root = base / "disk"
        for folder in ("A", "B", "C"):
            (self.root / folder).mkdir(parents=True)
            (self.root / folder / "file").write_bytes(b"1")
        self.catalog = Catalog(base / "db")
        self.catalog.scan(self.root, "Disk", None, Event(), lambda *_: None)
        self.volume = self.catalog.volumes()[0]

    def sync(self):
        return self.catalog.sync(self.volume, Event(), lambda *_: None)

    def test_skip_clean_folders_and_recompute_sizes(self):
        with patch("catalog.os.scandir", wraps=os.scandir) as scan:
            self.assertEqual(self.sync(), (0, 0, 0))
            scan.assert_not_called()
            (self.root / "A/file").write_bytes(b"123456")
            self.assertEqual(self.sync(), (0, 1, 0))
            scan.assert_called_once_with(os.fsencode(self.root / "A"))
        (self.root / "A/new").mkdir()
        (self.root / "A/new/nested").write_bytes(b"123")
        (self.root / "B/file").unlink()
        (self.root / "B").rmdir()
        self.sync()
        volume = self.catalog.volumes()[0]
        self.assertEqual((volume["files"], volume["folders"], volume["indexed_size"]), (3, 3, 10))
        (self.root / "A").rename(self.root / "Z")
        self.sync()
        self.assertEqual(self.catalog.volumes()[0]["indexed_size"], 10)
        self.assertEqual(self.sync(), (0, 0, 0))

    def test_restart_cancellation_and_type_replacement(self):
        self.catalog = Catalog(self.catalog.database)
        (self.root / "A/file").unlink()
        (self.root / "A/file").mkdir()
        (self.root / "A/file/data").write_bytes(b"123")
        cancel = Event()
        cancel.set()
        with self.assertRaises(ScanCancelled):
            self.catalog.sync(self.volume, cancel, lambda *_: None)
        self.assertEqual(self.catalog.volumes()[0]["indexed_size"], 3)
        self.sync()
        self.assertEqual(self.catalog.volumes()[0]["indexed_size"], 5)
        (self.root / "A/file/data").unlink()
        (self.root / "A/file").rmdir()
        (self.root / "A/file").write_bytes(b"abcde")
        self.sync()
        self.assertEqual(self.catalog.volumes()[0]["indexed_size"], 7)
