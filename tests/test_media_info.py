import io
from importlib.util import find_spec
import shutil
import subprocess
import unittest
import wave
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

from PIL import Image

from catalog import Catalog
from media_info import MediaIndexer, preview_stream


class MediaInfoTests(unittest.TestCase):
    @unittest.skipUnless(find_spec("pypdfium2"), "requires PDFium")
    def test_first_pdf_page(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "Pages.PDF"
            first = Image.new("RGB", (600, 800), "green")
            second = Image.new("RGB", (600, 800), "red")
            first.save(path, save_all=True, append_images=[second])
            indexer = MediaIndexer()
            content, picture = indexer.inspect(path)
            self.assertIn("2 halaman", content)
            with Image.open(io.BytesIO(picture)) as preview:
                self.assertEqual(preview.size, (180, 240))
                self.assertGreater(preview.getpixel((10, 10))[1], 100)
            path.write_bytes(b"invalid")
            self.assertEqual(indexer.inspect(path), ("", None))

    def test_cover_selection_prefers_front_but_keeps_real_video(self):
        streams = [{"codec_type": "audio", "index": 0}]
        for index, side in enumerate(("back", "front"), 1):
            streams.append({"codec_type": "video", "index": index,
                            "disposition": {"attached_pic": 1},
                            "tags": {"comment": f"Cover ({side})"}})
        self.assertEqual(preview_stream(streams), 2)
        streams.append({"codec_type": "video", "index": 3})
        self.assertEqual(preview_stream(streams), 3)

    def test_thumbnail_updates_and_survives_backup(self):
        with TemporaryDirectory() as directory:
            base = Path(directory)
            root = base / "media"
            root.mkdir()
            image = root / "Ikon É.ico"
            Image.new("RGBA", (256, 256), (250, 5, 10, 128)).save(image)
            (root / "rusak.png").write_bytes(b"invalid")
            catalog = Catalog(base / "catalog.sqlite3")
            key, _ = catalog.scan(root, "Disk", None, Event(), lambda *_: None)
            path = image.name.encode()
            content, picture = catalog.properties(key, path)[3:]
            self.assertEqual(content, "256 × 256 piksel")
            with Image.open(io.BytesIO(picture)) as thumbnail:
                self.assertEqual(thumbnail.size, (240, 240))
                self.assertEqual(thumbnail.convert("RGBA").getpixel((100, 100))[3], 128)
            self.assertIsNone(catalog.properties(key, b"rusak.png")[4])

            Image.new("RGBA", (48, 48)).save(image)
            catalog.sync(catalog.volumes()[0], Event(), lambda *_: None)
            self.assertEqual(catalog.properties(key, path)[3], "48 × 48 piksel")
            with patch.object(MediaIndexer, "inspect") as inspect:
                catalog.sync(catalog.volumes()[0], Event(), lambda *_: None)
                inspect.assert_not_called()

            destination = base / "destination"
            destination.mkdir()
            other, _ = catalog.scan(destination, "Tujuan", None, Event(), lambda *_: None)
            original = next(volume for volume in catalog.volumes() if volume["id"] == key)
            catalog.file_action(original, path, "copy", destination)
            self.assertEqual(catalog.properties(other, path)[3], "48 × 48 piksel")

            root.rename(base / "offline")
            backup = base / "backup.sqlite3"
            catalog.backup(backup)
            restored = Catalog(base / "restored.sqlite3")
            restored.restore(backup)
            rows = restored.browse(("volume", key), b"", "", None, 0, 20)
            self.assertIn((key, path), restored.thumbnails(rows))
            self.assertEqual(restored.properties(key, path)[3], "48 × 48 piksel")

    @unittest.skipUnless(shutil.which("ffprobe") and shutil.which("ffmpeg"), "requires FFmpeg")
    def test_scan_stores_each_audio_and_video_track(self):
        with TemporaryDirectory() as directory:
            base = Path(directory)
            root = base / "media"
            root.mkdir()
            audio = root / "Suara.wav"
            with wave.open(str(audio), "wb") as stream:
                stream.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
                stream.writeframes(b"\x00" * 1600)
            video = root / "Video.mkv"
            subprocess.run([
                "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=64x48:rate=25:duration=0.1",
                "-i", str(audio), "-c:v", "mpeg4", "-c:a", "pcm_s16le", str(video),
            ], check=True)
            catalog = Catalog(base / "catalog.sqlite3")
            key, _ = catalog.scan(root, "Disk", None, Event(), lambda *_: None)
            audio_info = catalog.properties(key, b"Suara.wav")[3]
            self.assertIn("Bitrate 128 kb/s", audio_info)
            self.assertIn("Sample rate 8000 Hz", audio_info)
            self.assertIsNone(catalog.properties(key, b"Suara.wav")[4])
            video_info, picture = catalog.properties(key, b"Video.mkv")[3:]
            with Image.open(io.BytesIO(picture)) as frame:
                self.assertEqual(frame.size, (64, 48))
                frame.verify()
            for field in ("Codec mpeg4", "Resolusi 64 × 48", "Frame rate 25 fps",
                          "Codec pcm_s16le", "Sample rate 8000 Hz"):
                self.assertIn(field, video_info)
