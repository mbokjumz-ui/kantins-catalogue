from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from catalog import Catalog, ScanCancelled
from whereisit import ReportError


# Simulated WhereIsIt Report Generator output using its documented report fields.
REPORT = r"""<?xml version="1.0" encoding="windows-1252"?>
<REPORT Title="Koleksi">
  <ITEM ItemType="Catalog"><NAME>Koleksi film</NAME></ITEM>
  <ITEM ItemType="Disk">
    <NAME>DVD Café</NAME><DISK_NUM>01</DISK_NUM><DISK_LOCATION>Lemari A</DISK_LOCATION>
    <FLAG>Cadangan</FLAG><CATEGORY>Film</CATEGORY>
  </ITEM>
  <ITEM ItemType="File">
    <NAME>Été</NAME><EXT>jpg</EXT><DISK_NUM>01</DISK_NUM><PATH>\Foto\Perjalanan\</PATH>
    <SIZE>4 000</SIZE><DATE>2021-DEC-04</DATE><TIME>16:20:30</TIME>
    <FLAG>Favorit;Foto</FLAG><CATEGORY>Liburan</CATEGORY>
    <DESCRIPTION>Foto di Musée &amp; taman</DESCRIPTION>
  </ITEM>
  <ITEM ItemType="Folder">
    <NAME>Perjalanan</NAME><DISK_NUM>01</DISK_NUM><PATH>\Foto\</PATH>
    <DESCRIPTION>Arsip perjalanan</DESCRIPTION>
  </ITEM>
  <ITEM ItemType="Disk"><NAME>DVD kosong</NAME><DISK_NUM>02</DISK_NUM></ITEM>
  <ITEM ItemType="Catalog"><NAME>Koleksi dokumen</NAME></ITEM>
  <ITEM ItemType="Disk"><NAME>Dokumen</NAME><DISK_NUM>01</DISK_NUM></ITEM>
  <ITEM ItemType="File">
    <NAME>Manual.PDF</NAME><EXT>pdf</EXT><DISK_NUM>01</DISK_NUM>
    <DISK_LOCATION>Rak B</DISK_LOCATION>
  </ITEM>
</REPORT>"""


class CatalogTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.database = self.root / "catalog.sqlite3"
        self.report = self.root / "whereisit.xml"
        self.report.write_bytes(REPORT.encode("cp1252"))
        self.catalog = Catalog(self.database)

    def import_report(self):
        return self.catalog.import_report(self.report, Event(), lambda *_: None)

    def test_import_hierarchy_tags_categories_descriptions_and_locations(self):
        film, empty, documents = self.import_report()
        volumes = {row["id"]: row for row in self.catalog.volumes()}
        self.assertEqual(volumes[film]["source"], "Koleksi film")
        self.assertEqual(volumes[film]["location"], "Lemari A")
        self.assertEqual(volumes[film]["root"], "")
        self.assertEqual((volumes[film]["files"], volumes[film]["folders"]), (1, 2))
        self.assertEqual(volumes[empty]["files"], 0)
        self.assertEqual(volumes[documents]["location"], "Rak B")
        self.assertEqual(volumes[documents]["source"], "Koleksi dokumen")
        top = self.catalog.entries(film, b"", "", 0, 10)
        self.assertEqual([row["name"] for row in top], ["Foto"])
        photo = self.catalog.entries(None, b"", "MUSÉE", 0, 10, "liburan", 0)[0]
        self.assertEqual(photo["parent"], b"Foto/Perjalanan")
        self.assertEqual(photo["name"], "Été.jpg")
        self.assertEqual(photo["size"], 4000)
        self.assertEqual(photo["date_known"], 1)
        manual = self.catalog.entries(documents, b"", "manual", 0, 10)[0]
        self.assertEqual(manual["name"], "Manual.PDF")
        self.assertIsNone(manual["size"])
        self.assertEqual(manual["date_known"], 0)
        self.assertEqual(self.catalog.metadata(film, b"")[2], ["Cadangan", "Film"])
        self.assertEqual(self.catalog.entries(None, b"", "lemari a", 0, 10, "film", 0)[0]["path"],
                         photo["path"])

    def test_import_rolls_back_on_invalid_xml_paths_and_cancellation(self):
        invalid = [
            REPORT.replace("</REPORT>", ""),
            REPORT.replace(r"\Foto\Perjalanan", r"\..\Perjalanan"),
            '<?xml version="1.0"?><!DOCTYPE REPORT [<!ENTITY x "value">]><REPORT/>',
            '<DATAPACKET/>',
        ]
        for content in invalid:
            with self.subTest(content=content[:70]):
                self.report.write_bytes(content.encode("cp1252"))
                with self.assertRaises(ReportError):
                    self.import_report()
                self.assertEqual(self.catalog.volumes(), [])
        records = "".join(
            f'<ITEM ItemType="File"><NAME>{number:05}.txt</NAME></ITEM>'
            for number in range(1100)
        )
        self.report.write_text(
            f'<REPORT><ITEM ItemType="Disk"><NAME>Arsip</NAME></ITEM>{records}</REPORT>'
        )
        event = Event()
        with self.assertRaises(ScanCancelled):
            self.catalog.import_report(self.report, event, lambda *_: event.set())
        self.assertEqual(self.catalog.volumes(), [])

    def test_link_and_rescan_retain_metadata(self):
        film, _, _ = self.import_report()
        root = self.root / "DVD mount"
        folder = root / "Foto" / "Perjalanan"
        folder.mkdir(parents=True)
        path = "Foto/Perjalanan/Été.jpg".encode()
        file = root / path.decode()
        file.touch()
        volume = next(row for row in self.catalog.volumes() if row["id"] == film)
        with self.assertRaises(OSError):
            self.catalog.local_path(volume, path)

        self.catalog.link_volume(film, root)
        volume = next(row for row in self.catalog.volumes() if row["id"] == film)
        self.assertEqual(self.catalog.local_path(volume, path), file)
        alias = root / "alias"
        try:
            alias.symlink_to(self.report)
        except OSError as error:
            # Windows 7 requires the symbolic link privilege.
            if getattr(error, "winerror", None) != 1314:
                raise
        else:
            with self.assertRaises(OSError):
                self.catalog.local_path(volume, b"alias")
        self.catalog.save_metadata(film, path, "Catatan baru", "", ["Pilihan"])
        self.catalog.scan(root, volume["label"], film, Event(), lambda *_: None)
        self.assertEqual(self.catalog.metadata(film, path), ("Catatan baru", "", ["Pilihan"]))
        self.assertEqual(self.catalog.entries(film, b"", "", 0, 10, "pilihan")[0]["path"], path)
        with patch("catalog.mount_signature", return_value="wrong volume"):
            with self.assertRaises(OSError):
                self.catalog.local_path(volume, path)
            with self.assertRaises(OSError):
                self.catalog.scan(root, volume["label"], film, Event(), lambda *_: None)

    def test_upgrade_existing_catalog_in_place(self):
        legacy = self.root / "legacy.sqlite3"
        with closing(sqlite3.connect(legacy)) as db:
            db.executescript("""
                CREATE TABLE volumes (
                    id INTEGER PRIMARY KEY, label TEXT NOT NULL, root TEXT NOT NULL,
                    signature TEXT NOT NULL, scanned_at TEXT NOT NULL,
                    files INTEGER NOT NULL, folders INTEGER NOT NULL, unreadable INTEGER NOT NULL
                );
                CREATE TABLE entries (
                    volume_id INTEGER NOT NULL, parent BLOB NOT NULL, path BLOB NOT NULL,
                    name TEXT NOT NULL, name_folded TEXT NOT NULL, path_folded TEXT NOT NULL,
                    directory INTEGER NOT NULL, size INTEGER, modified REAL NOT NULL
                );
                INSERT INTO volumes VALUES (1, 'Disk lama', '/media/archive', 'test',
                                            '2026-01-01 00:00:00', 1, 0, 0);
                INSERT INTO entries VALUES (1, x'', x'612e747874', 'a.txt', 'a.txt', 'a.txt', 0, 20, 1);
            """)
        upgraded = Catalog(legacy)
        self.assertEqual(upgraded.volumes()[0]["label"], "Disk lama")
        entry = upgraded.entries(1, b"", "", 0, 10)[0]
        self.assertEqual(entry["date_known"], 1)
        self.assertEqual(entry["size"], 20)
        self.assertEqual(Catalog(legacy).volumes()[0]["source"], "")
        self.assertEqual(upgraded.existing_media(self.root), [])


if __name__ == "__main__":
    unittest.main()
