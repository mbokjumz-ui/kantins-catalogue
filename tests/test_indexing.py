import io
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from xml.etree import ElementTree
from zipfile import ZipFile

from PIL import Image

from catalog import Catalog
from reports import export


class OfflineTests(unittest.TestCase):
    def test_deep_scan_search_reports_and_organization(self):
        with TemporaryDirectory() as directory:
            base = Path(directory)
            catalog = Catalog(base / "db")
            for label in ("A", "B"):
                root = base / label
                root.mkdir()
                (root / "Café.txt").write_text("Hujan di Bandung")
                Image.new("RGB", (60, 90)).save(root / "foto.png")
                with ZipFile(root / "data.zip", "w") as archive:
                    archive.writestr("satu/dua/data.csv", "a,b")
                    archive.writestr("../escape", "invalid")
                volume, _ = catalog.scan(root, label, None, Event(), lambda *_: None, deep=True)
                root.rename(base / ("offline-" + label))
                self.assertTrue(catalog.properties(volume, b"foto.png")[4])
                self.assertFalse(catalog.is_local_entry(volume, b"data.zip/satu/dua/data.csv"))
                members = catalog.entries(volume, b"data.zip/satu/dua", "", 0, 50)
                self.assertEqual([entry["name"] for entry in members], ["data.csv"])
            catalog.save_metadata(volume, b"", "", "Rak 2", [], ("Buku", "Ayu", "Tahun=2024"))
            rows = catalog.entries(None, b"", 'cafe AND ("hujan di" OR panas)', 0, 50, duplicates=True)
            self.assertEqual(len(rows), 2)
            rows = catalog.entries(None, b"", 'Ayu AND 2024 AND foto', 0, 50, collection="Buku")
            self.assertEqual(len(rows), 1)
            for fmt in ("html", "csv", "xml"):
                output = io.StringIO()
                export(output, fmt, rows)
                self.assertIn("foto.png", output.getvalue())
                self.assertIn("Rak 2", output.getvalue())
                if fmt == "xml":
                    ElementTree.fromstring(output.getvalue())


class CategoryTests(unittest.TestCase):
    def test_offline_scope_move_and_remove(self):
        with TemporaryDirectory() as directory:
            base = Path(directory)
            catalog = Catalog(base / "db")
            root = catalog.create_category("Foto")
            child = catalog.create_category("Bali", root)
            leaf = catalog.create_category("2025", child)
            source = base / "disk"
            source.mkdir()
            (source / "Pantai.txt").write_text("Isi pribadi")
            media, _ = catalog.scan(source, "CD", None, Event(), lambda *_: None, category=leaf)
            source.rename(base / "offline")
            catalog = Catalog(base / "db")
            scope = ("category", root)
            self.assertEqual(len(catalog.browse(scope, b"", "pantai", None, 0, 5)), 1)
            self.assertFalse(catalog.browse(scope, b"", "pribadi", None, 0, 5))
            catalog.remove_category(child)
            self.assertEqual(len(catalog.browse(scope, b"", "pantai", None, 0, 5)), 1)
            catalog.move_volume(media, None)
            self.assertFalse(catalog.browse(scope, b"", "pantai", None, 0, 5))
            self.assertEqual(len(catalog.browse(("loose", None), b"", "", None, 0, 5)), 1)


class FileActionTests(unittest.TestCase):
    def test_file_operations_and_stale_sources(self):
        with TemporaryDirectory() as directory:
            base = Path(directory)
            root = base / "media"
            root.mkdir()
            catalog = Catalog(base / "db")
            for name in ("copy", "move", "delete", "forget", "changed"):
                (root / name).write_text(name)
            catalog.scan(root, "Disk", None, Event(), lambda *_: None)
            volume = catalog.volumes()[0]
            catalog.file_action(volume, b"copy", "copy", base)
            self.assertEqual((base / "copy").read_text(), "copy")
            with self.assertRaises(FileExistsError):
                catalog.file_action(volume, b"copy", "move", base)
            self.assertTrue((root / "copy").exists())
            catalog.file_action(volume, b"move", "move", base)
            self.assertEqual((base / "move").read_text(), "move")
            self.assertFalse((root / "move").exists())
            catalog.file_action(volume, b"delete", "delete")
            self.assertFalse((root / "delete").exists())
            (root / "changed").write_text("updated")
            with self.assertRaises(OSError):
                catalog.file_action(volume, b"changed", "delete")
            self.assertTrue((root / "changed").exists())
            offline = root.rename(base / "offline")
            catalog.file_action(volume, b"forget", "forget")
            self.assertTrue((offline / "forget").exists())
            self.assertEqual(catalog.volumes()[0]["files"], 2)
            rows = catalog.browse(("volume", volume["id"]), b"", "", None, 0, 10)
            self.assertEqual({row["name"] for row in rows}, {"copy", "changed"})


class FolderActionTests(unittest.TestCase):
    def test_recursive_actions(self):
        with TemporaryDirectory() as directory:
            base = Path(directory)
            root = base / "disk"
            catalog = Catalog(base / "db")
            for name in ("copy", "move", "delete", "forget", "changed"):
                (root / name / "empty").mkdir(parents=True)
                (root / name / "file").write_text(name)
            catalog.scan(root, "Disk", None, Event(), lambda *_: None)
            volume = catalog.volumes()[0]
            with self.assertRaises(OSError):
                catalog.file_action(volume, b"copy", "copy", root / "copy")
            catalog.file_action(volume, b"copy", "copy", base)
            with self.assertRaises(FileExistsError):
                catalog.file_action(volume, b"copy", "move", base)
            self.assertTrue((root / "copy/file").exists())
            catalog.file_action(volume, b"move", "move", base)
            self.assertEqual((base / "move/file").read_text(), "move")
            self.assertTrue((base / "move/empty").is_dir())
            self.assertFalse((root / "move").exists())
            catalog.file_action(volume, b"delete", "delete")
            self.assertFalse((root / "delete").exists())
            (root / "changed/new").touch()
            with self.assertRaises(OSError):
                catalog.file_action(volume, b"changed", "delete")
            self.assertTrue((root / "changed/file").exists())
            root.rename(base / "offline")
            catalog.file_action(volume, b"forget", "forget")
            self.assertTrue((base / "offline/forget/file").exists())
            self.assertFalse(catalog.browse(("all", None), b"", "forget", None, 0, 5))
            updated = catalog.volumes()[0]
            self.assertEqual((updated["files"], updated["folders"]), (2, 4))


class FolderSizeTests(unittest.TestCase):
    def test_nested_sizes_offline_upgrade_and_removal(self):
        from contextlib import closing

        with TemporaryDirectory() as directory:
            base = Path(directory)
            root = base / "media"
            (root / "A/B/empty").mkdir(parents=True)
            (root / "A/B/file").write_bytes(b"12345")
            (root / "A/file").write_bytes(b"123")
            (root / "AB").mkdir()
            (root / "AB/file").write_bytes(b"123456789")
            catalog = Catalog(base / "db")
            key, _ = catalog.scan(root, "Disk", None, Event(), lambda *_: None)

            def sizes():
                rows = catalog.browse(("volume", key), b"", "", 1, 0, 50)
                return {r["path"]: r["size"] for r in rows}

            expected = {b"A": 8, b"A/B": 5, b"A/B/empty": 0, b"AB": 9}
            self.assertEqual(sizes(), expected)
            root.rename(base / "offline")
            with closing(catalog.connect()) as db, db:
                db.execute("UPDATE entries SET size=NULL WHERE directory=1")
                db.execute("PRAGMA user_version=0")
            catalog = Catalog(base / "db")
            self.assertEqual(sizes(), expected)
            volume = catalog.volumes()[0]
            catalog.file_action(volume, b"A/file", "forget")
            self.assertEqual(sizes()[b"A"], 5)
            catalog.file_action(volume, b"A/B", "forget")
            self.assertEqual(sizes(), {b"A": 0, b"AB": 9})


class LiveSizeTests(unittest.TestCase):
    def test_move_between_catalogs_and_delete_without_rescan(self):
        from unittest.mock import patch
        import shutil

        with TemporaryDirectory() as directory:
            base = Path(directory)
            source = base / "source"
            target = base / "target"
            (source / "A/B").mkdir(parents=True)
            (source / "A/B/file").write_bytes(b"12345")
            (source / "A/other").write_bytes(b"123")
            target.mkdir()
            catalog = Catalog(base / "db")
            for root in (source, target):
                catalog.scan(root, root.name, None, Event(), lambda *_: None)
            first, second = catalog.volumes()
            destination = target / "new"
            destination.mkdir()
            usage = shutil.disk_usage(base)._replace(free=123456)
            with patch("catalog.shutil.disk_usage", return_value=usage):
                catalog.file_action(first, b"A/B", "move", destination)
                updated = catalog.volumes()
                self.assertEqual([v["indexed_size"] for v in updated], [3, 5])
                self.assertEqual([v["free_space"] for v in updated], [123456, 123456])
                catalog.file_action(first, b"A/other", "move", source)
                self.assertEqual(catalog.volumes()[0]["indexed_size"], 3)
                self.assertEqual(catalog.browse(("volume", first["id"]), b"", "", 1, 0, 10)[0]["size"], 0)
            with patch("catalog.shutil.disk_usage", return_value=usage._replace(free=456789)):
                catalog.file_action(second, b"new/B/file", "delete")
                self.assertEqual(catalog.volumes()[1]["indexed_size"], 0)
                self.assertEqual(catalog.volumes()[1]["free_space"], 456789)
                catalog.file_action(first, b"other", "move", destination)
                self.assertEqual([v["indexed_size"] for v in catalog.volumes()], [0, 3])
                catalog.file_action(second, b"new", "delete")
                self.assertEqual(catalog.volumes()[1]["indexed_size"], 0)

    def test_copy_updates_destination_without_rescan(self):
        from unittest.mock import patch
        import shutil

        with TemporaryDirectory() as directory:
            base = Path(directory)
            source = base / "source"
            target = base / "target"
            (source / "folder/empty").mkdir(parents=True)
            (source / "folder/file").write_bytes(b"12345")
            target.mkdir()
            catalog = Catalog(base / "db")
            for root in (source, target):
                catalog.scan(root, root.name, None, Event(), lambda *_: None)
            first, second = catalog.volumes()
            destination = target / "new"
            destination.mkdir()
            usage = shutil.disk_usage(base)._replace(free=98765)
            with patch("catalog.shutil.disk_usage", return_value=usage):
                catalog.file_action(first, b"folder", "copy", destination)
                catalog.file_action(first, b"folder/file", "copy", destination)
                updated = catalog.volumes()
                self.assertEqual([v["indexed_size"] for v in updated], [5, 10])
                self.assertEqual(updated[1]["free_space"], 98765)
                self.assertEqual((updated[1]["files"], updated[1]["folders"]), (2, 3))
                rows = catalog.browse(("volume", second["id"]), b"", "", 1, 0, 10)
                self.assertEqual({r["path"]: r["size"] for r in rows},
                                 {b"new": 10, b"new/folder": 5, b"new/folder/empty": 0})
                (destination / "file").unlink()
                catalog.file_action(second, b"new/folder/file", "copy", destination)
                self.assertEqual(catalog.volumes()[1]["indexed_size"], 10)
                catalog.file_action(second, b"new/file", "copy", target)
                self.assertEqual(catalog.volumes()[1]["indexed_size"], 15)
                self.assertTrue((source / "folder/file").exists())
