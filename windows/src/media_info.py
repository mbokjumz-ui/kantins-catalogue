"""Collect previews from local audio, video, images, and icons."""
from contextlib import closing
from threading import Lock
import json
import os
from pathlib import Path
import shutil
import subprocess
import time

from office_preview import EXTENSIONS, office_preview
from system_tools import system_environment


IMAGE_EXTENSIONS = frozenset("""
    avif bmp cur gif heic heif icns ico jfif jpeg jpg jxl png svg svgz tga tif tiff webp
""".split())
MEDIA_EXTENSIONS = frozenset("""
    3gp 3g2 aac ac3 aif aiff alac amr ape asf au avi caf dts eac3 f4v flac flv m2t m2ts m2v
    m4a m4b m4v mjpeg mjpg mk3d mka mkv mov mp2 mp3 mp4 mpeg mpg mts mxf oga ogg ogv
    opus rm rmvb ts vob wav webm wma wmv wv
""".split())
# Only allow ordinary file formats. Playlists and concatenation scripts can open other sources.
FILE_FORMATS = (
    "aac,ac3,aiff,amr,ape,asf,au,avi,caf,dts,eac3,flac,flv,matroska,webm,mjpeg,"
    "mov,mp3,mpeg,mpegts,mpegvideo,mxf,ogg,rm,wav,wv"
)
PROBE_FIELDS = (
    "format=format_name,duration,bit_rate:"
    "stream=index,codec_type,codec_name,profile,bit_rate,width,height,avg_frame_rate,"
    "sample_rate,channels,channel_layout:stream_disposition=attached_pic:stream_tags=language,comment"
)
PROBE_TIMEOUT = 10
THUMBNAIL_SIZE = (320, 240)
MAX_IMAGE_PIXELS = 64_000_000


def media_tool(name):
    bundled = Path(__file__).resolve().with_name(name + (".exe" if os.name == "nt" else ""))
    return str(bundled) if bundled.is_file() else shutil.which(name)


SUPPORTED = IMAGE_EXTENSIONS | MEDIA_EXTENSIONS | EXTENSIONS | {"pdf"}


class MediaIndexer:
    def __init__(self):
        self.ffprobe = media_tool("ffprobe")
        self.ffmpeg = media_tool("ffmpeg")

    def inspect(self, filename, check=lambda: None):
        filename = os.fsdecode(filename)
        extension = os.path.splitext(filename)[1][1:].lower()
        if extension not in SUPPORTED:
            return "", None
        check()
        content, picture = "", None
        try:
            if extension in EXTENSIONS:
                try:
                    content, picture = office_preview(filename, extension)
                except Exception:
                    # A damaged document must not roll back the volume scan.
                    pass
            elif extension == "pdf":
                content, picture = pdf_preview(filename)
            elif extension in IMAGE_EXTENSIONS:
                content, picture = image_preview(filename)
            elif self.ffprobe:
                data = probe(self.ffprobe, filename, check)
                content = media_description(data)
                if self.ffmpeg:
                    index = preview_stream(data.get("streams", []))
                    if index is not None:
                        picture = frame_preview(self.ffmpeg, filename, index, check)
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
        check()
        return content, picture


def probe(executable, filename, check):
    args = [
        executable, "-v", "error", "-protocol_whitelist", "file", "-format_whitelist", FILE_FORMATS,
        "-show_entries", PROBE_FIELDS, "-of", "json", "-i", filename,
    ]
    return json.loads(run_tool(args, check))


def preview_stream(streams):
    """Prefer real video, then front cover, then any embedded audio artwork."""
    cover = None
    has_audio = False
    for stream in streams:
        if stream.get("codec_type") == "audio":
            has_audio = True
        if stream.get("codec_type") != "video":
            continue
        if not stream.get("disposition", {}).get("attached_pic"):
            return stream["index"]
        comment = stream.get("tags", {}).get("comment", "").casefold()
        if cover is None or "front" in comment:
            cover = stream["index"]
    return cover if has_audio else None


def frame_preview(executable, filename, index, check):
    args = [
        executable, "-v", "error", "-nostdin", "-protocol_whitelist", "file",
        "-format_whitelist", FILE_FORMATS, "-threads", "2", "-i", filename,
        "-map", f"0:{index}", "-frames:v", "1", "-an", "-sn",
        "-vf", "scale='min(320,iw)':'min(240,ih)':force_original_aspect_ratio=decrease",
        "-c:v", "mjpeg", "-q:v", "4", "-f", "image2pipe", "pipe:1",
    ]
    return run_tool(args, check) or None


def run_tool(args, check):
    deadline = time.monotonic() + PROBE_TIMEOUT
    with subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, env=system_environment(),
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as process:
        try:
            while True:
                check()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(args, PROBE_TIMEOUT)
                try:
                    output, _ = process.communicate(timeout=min(0.2, remaining))
                except subprocess.TimeoutExpired:
                    continue
                break
        finally:
            if process.poll() is None:
                process.kill()
        if process.returncode:
            raise subprocess.CalledProcessError(process.returncode, args)
    return output


def numeric(value):
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if 0 < number < float("inf") else None


def frame_rate(value):
    numerator, _, denominator = str(value).partition("/")
    numerator, denominator = numeric(numerator), numeric(denominator)
    if numerator and denominator:
        return numerator / denominator
    return None


def add_rate(lines, label, value):
    rate = numeric(value)
    if rate:
        lines.append(f"{label} {rate / 1000:g} kb/s")


def media_description(data):
    container = data.get("format", {})
    streams = [
        stream for stream in data.get("streams", [])
        if stream.get("codec_type") in {"audio", "video"}
        and not stream.get("disposition", {}).get("attached_pic")
    ]
    if not streams:
        return ""
    lines = []
    if container.get("format_name"):
        lines.append(f"Format {container['format_name']}")
    duration = numeric(container.get("duration"))
    if duration:
        lines.append(f"Durasi {duration:.2f} detik")
    add_rate(lines, "Bitrate total", container.get("bit_rate"))
    for position, stream in enumerate(streams, 1):
        kind = "Video" if stream["codec_type"] == "video" else "Audio"
        lines.extend(("", f"{kind} #{stream.get('index', position - 1)}"))
        if stream.get("codec_name"):
            lines.append(f"Codec {stream['codec_name']}")
        if stream.get("profile") not in (None, "", "unknown"):
            lines.append(f"Profil {stream['profile']}")
        language = stream.get("tags", {}).get("language")
        if language and language != "und":
            lines.append(f"Bahasa {language}")
        add_rate(lines, "Bitrate", stream.get("bit_rate"))
        if kind == "Video":
            if stream.get("width") and stream.get("height"):
                lines.append(f"Resolusi {stream['width']} × {stream['height']}")
            fps = frame_rate(stream.get("avg_frame_rate"))
            if fps:
                lines.append(f"Frame rate {fps:.5g} fps")
        else:
            if numeric(stream.get("sample_rate")):
                lines.append(f"Sample rate {stream['sample_rate']} Hz")
            if stream.get("channels"):
                layout = stream.get("channel_layout")
                channel_details = f" ({layout})" if layout else ""
                lines.append(f"Kanal {stream['channels']}{channel_details}")
    return "\n".join(lines)[:16000].replace("\x00", " ")


# PDFium requires serialized access, even for different documents.
_pdf_lock = Lock()


def pdf_preview(filename):
    from PySide2.QtGui import QImage
    try:
        import pypdfium2 as pdf
    except ImportError:
        return "", None

    try:
        with _pdf_lock, closing(pdf.PdfDocument(filename)) as document:
            if not len(document):
                return "", None
            with closing(document[0]) as page:
                width, height = page.get_size()
                if not (0 < width < float("inf") and 0 < height < float("inf")):
                    return "", None
                scale = min(THUMBNAIL_SIZE[0] / width, THUMBNAIL_SIZE[1] / height)
                with closing(page.render(scale=scale, prefer_bgrx=True)) as bitmap:
                    pixels = bytes(bitmap.buffer)
                    image = QImage(pixels, bitmap.width, bitmap.height,
                                   bitmap.stride, QImage.Format_RGB32)
                    return f"PDF · {len(document)} halaman", encode_png(image)
    except (pdf.PdfiumError, IndexError, OverflowError):
        return "", None


def image_preview(filename):
    from PySide2.QtCore import QSize, Qt
    from PySide2.QtGui import QImageReader

    reader = QImageReader(filename)
    reader.setAutoTransform(True)
    size = reader.size()
    if os.path.splitext(filename)[1].lower() in {".ico", ".cur"}:
        best = 0
        for frame in range(1, min(reader.imageCount(), 256)):
            if not reader.jumpToImage(frame):
                break
            candidate = reader.size()
            if candidate.width() * candidate.height() > size.width() * size.height():
                best, size = frame, candidate
        reader.jumpToImage(best)
    if not size.isValid() or not 0 < size.width() * size.height() <= MAX_IMAGE_PIXELS:
        return "", None
    # Allow the decoder to scale on read. Fit again after applying EXIF orientation.
    max_side = max(THUMBNAIL_SIZE)
    if max(size.width(), size.height()) > max_side:
        reader.setScaledSize(size.scaled(QSize(max_side, max_side), Qt.KeepAspectRatio))
    image = reader.read()
    if image.isNull():
        return "", None
    if image.width() > THUMBNAIL_SIZE[0] or image.height() > THUMBNAIL_SIZE[1]:
        image = image.scaled(*THUMBNAIL_SIZE, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    return f"{size.width()} × {size.height()} piksel", encode_png(image)


def encode_png(image):
    from PySide2.QtCore import QBuffer, QIODevice

    data = QBuffer()
    data.open(QIODevice.WriteOnly)
    return bytes(data.data()) if image.save(data, "PNG") else None
