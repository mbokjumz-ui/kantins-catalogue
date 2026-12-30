"""Optional local extraction for offline browsing."""
import base64
import io
import json
import re
import subprocess
import unicodedata
import urllib.request
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from system_tools import system_environment



def fold(value):
    return "".join(c for c in unicodedata.normalize("NFD", value.casefold())
                   if not unicodedata.combining(c))


def command(*args):
    return subprocess.check_output(args, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   timeout=45, env=system_environment())


def thumbnail(image):
    image.thumbnail((320, 240))
    data = io.BytesIO()
    image.convert("RGB").save(data, "JPEG", quality=80)
    return data.getvalue()


def describe(data, model):
    payload = json.dumps(dict(model=model, stream=False,
        prompt="Deskripsikan foto ini secara singkat dalam bahasa Indonesia dan beri kata kunci.",
        images=[base64.b64encode(data).decode()])).encode()
    request = urllib.request.Request("http://127.0.0.1:11434/api/generate", payload,
                                     {"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=90) as response:
        return json.load(response)["response"]


def document(path):
    parts = []
    with zipfile.ZipFile(path) as archive:
        for name in archive.namelist():
            if not re.fullmatch(r"word/document.xml|ppt/slides/slide\d+.xml|xl/sharedStrings.xml|"
                                r"xl/worksheets/sheet\d+.xml|content.xml|meta.xml|docProps/core.xml|"
                                r".*\.(?:opf|xhtml)", name):
                continue
            if archive.getinfo(name).file_size > 8_000_000:
                continue
            root = ElementTree.fromstring(archive.read(name))
            parts.append(" ".join(root.itertext())[:16000])
            if sum(map(len, parts)) >= 16000:
                break
    return "\n".join(parts)


def extract(path, model):
    from PIL import Image, ExifTags
    import mutagen
    ext = path.suffix.lower()
    text, picture = "", None
    if ext in {".jpg", ".jpeg", ".webp", ".gif", ".png", ".bmp", ".tif", ".tiff", ".ico"}:
        with Image.open(path) as image:
            fields = [f"{image.width} × {image.height}"]
            exif = image.getexif()
            for key, value in {**exif, **exif.get_ifd(0x8769)}.items():
                if not isinstance(value, bytes):
                    fields.append(f"{ExifTags.TAGS.get(key, key)}: {str(value)[:256]}")
            picture = thumbnail(image)
            text = "\n".join(fields)
        if model:
            try:
                text += "\n" + describe(picture, model)
            except Exception as error:
                text += f"\nAI gagal: {error}"
    elif ext in {".txt", ".md", ".csv", ".htm", ".html", ".fb2"}:
        with path.open("rb") as stream:
            text = stream.read(32000).decode("utf-8", "replace")
        if ext in {".htm", ".html", ".fb2"}:
            text = re.sub("<[^>]*>", " ", text)
    elif ext in {".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp", ".epub"}:
        text = document(path)
    elif ext == ".pdf":
        text = command("pdftotext", "-l", "10", path, "-").decode("utf8", "replace")
        picture = command("pdftoppm", "-singlefile", "-scale-to", "320", "-jpeg", path)
    elif ext in {".mp3", ".wav", ".flac", ".ogg", ".m4a", ".wma", ".opus", ".oga"}:
        audio = mutagen.File(path, easy=True)
        if audio:
            text = audio.pprint()
    elif ext in {".mp4", ".mkv", ".avi", ".mov", ".webm", ".m4v", ".mpeg"}:
        text = command("ffprobe", "-protocol_whitelist", "file", "-show_entries",
                       "stream=codec_name,width,height:format=duration", path).decode()
        picture = command("ffmpeg", "-protocol_whitelist", "file", "-i", path,
                          "-frames:v", "1", "-vf", "scale=320:-2", "-f", "mjpeg", "-")
    return text[:16000].replace("\x00", " "), picture


def archive_members(path):
    if path.suffix.lower() in {".zip", ".jar"}:
        with zipfile.ZipFile(path) as archive:
            for entry in archive.infolist():
                yield entry.filename, entry.is_dir(), entry.file_size
    else:
        listing = command("7z", "l", "-slt", "-ba", "--", path).decode("utf8", "replace")
        for block in listing.split("\n\n"):
            info = dict(line.split(" = ", 1) for line in block.splitlines() if " = " in line)
            if "Path" in info:
                folder = info.get("Folder") == "+" or info.get("Attributes", "").startswith("D")
                yield info["Path"], folder, int(info.get("Size") or 0)


def inspect_file(filename, model, check):
    path = Path(filename)
    if path.suffix.lower() not in {".zip", ".jar", ".7z", ".rar", ".iso", ".nrg", ".zipx"}:
        text, picture = extract(path, model)
        return text, picture, {}
    members = {}
    for name, folder, size in archive_members(path):
        check()
        parts = [p for p in name.replace("\\", "/").split("/") if p and p != "."]
        if not parts or ".." in parts or len(parts) > 128:
            continue
        for i in range(1, len(parts)):
            members["/".join(parts[:i])] = (True, None)
        members["/".join(parts)] = (folder, None if folder else size)
    return f"Arsip · {len(members)} entri", None, members


def search_expression(query, params):
    """Compile only operators and placeholders. All terms remain SQL parameters."""
    tokens = re.findall(r'"[^"]*"|[()]|[^()"\s]+', query)
    if not any(t in {"AND", "OR", "(", ")"} for t in tokens) and '"' not in query:
        tokens = [query]
    depth = 0
    expect_term = True
    expression = []
    terms = []
    for token in tokens:
        if token in ("AND", "OR"):
            if expect_term:
                break
            expect_term = True
            expression.append(token)
        elif token == ")":
            if expect_term or not depth:
                break
            depth -= 1
            expression.append(token)
        else:
            if not expect_term:
                expression.append("AND")
            if token == "(":
                depth += 1
                expression.append(token)
                expect_term = True
            else:
                terms.append(fold(token.strip('"')))
                expression.append("instr(haystack, ?) > 0")
                expect_term = False
    else:
        if not depth and not expect_term and len(tokens) < 128:
            params.extend(terms)
            return "(" + " ".join(expression) + ")"
    params.append(fold(query))
    return "instr(haystack, ?) > 0"
