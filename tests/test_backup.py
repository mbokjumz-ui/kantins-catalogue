from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Event
import unittest

from catalog import Catalog


class BackupTests(unittest.TestCase):
    def test_snapshot_includes_wal_and_restores_offline(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            catalog = Catalog(root / "catalog.sqlite3")
            source = root / "source"
            source.mkdir()
            (source / "file").write_text("abc")
            destination = root / "Backup #1.sqlite3"
            with closing(catalog.connect()) as connection:
                category = catalog.create_category("Foto")
                key, _ = catalog.scan(source, "Disk", None, Event(), lambda *_: None, category=category)
                catalog.save_metadata(key, b"file", "lama", "", ["tag"])
                catalog.backup(destination)
                self.assertFalse(Path(str(destination) + "-wal").exists())
                source.rename(root / "offline")
                catalog.remove_volume(key)
                catalog.create_category("Baru")
                catalog.restore(destination)
                self.assertEqual(connection.execute("SELECT count(*) FROM categories").fetchone()[0], 1)
            self.assertEqual(catalog.volumes()[0]["indexed_size"], 3)
            self.assertEqual(catalog.metadata(key, b"file"), ("lama", "", ["tag"]))

    def test_bad_backup_and_active_path(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            catalog = Catalog(root / "catalog.sqlite3")
            catalog.create_category("Tetap")
            invalid = root / "broken.sqlite3"
            invalid.write_bytes(b"not a database")
            with self.assertRaises((ValueError, sqlite3.Error)):
                catalog.restore(invalid)
            for operation in (catalog.backup, catalog.restore):
                with self.assertRaises(ValueError):
                    operation(catalog.database)
            self.assertEqual(catalog.categories()[0]["name"], "Tetap")
