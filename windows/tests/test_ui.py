from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest

from PySide2.QtCore import QThreadPool
from PySide2.QtGui import QColor, QImage
from PySide2.QtWidgets import QApplication

from app import MediaPicker, Window
from catalog import Catalog


class WindowTests(unittest.TestCase):
    def test_window_loads_media_and_shows_search_result(self):
        application = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "Media"
            source.mkdir()
            image = QImage(64, 32, QImage.Format_ARGB32)
            image.fill(QColor("purple"))
            self.assertTrue(image.save(str(source / "Foto Été.png")))
            catalog = Catalog(root / "catalog.sqlite3")
            key, _ = catalog.scan(source, "Disk", None, Event(), lambda *_: None)
            self.assertEqual(key, 1)
            window = Window(catalog)
            window.show()
            if not QThreadPool.globalInstance().waitForDone(5000):
                self.fail("Pemeriksaan media terlalu lama.")
            application.processEvents()
            self.assertIn(key, window.online)
            window.search.setText("ete")
            window.reset()
            self.assertEqual(window.table.topLevelItem(0).text(0), "Foto Été.png")
            content, picture = catalog.properties(key, "Foto Été.png".encode())[3:]
            self.assertEqual(content, "64 × 32 piksel")
            self.assertTrue(QImage.fromData(picture).pixelColor(0, 0) == QColor("purple"))
            picker = MediaPicker(window)
            self.assertGreater(picker.devices.topLevelItemCount(), 0)
            picker.close()
            window.close()


if __name__ == "__main__":
    unittest.main()
