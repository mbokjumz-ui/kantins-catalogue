"""Offline Office previews from saved thumbnails or document content."""
import io
import posixpath
import re
import struct
import textwrap
from xml.etree import ElementTree as ET
from zipfile import ZipFile

OFFICE = {"doc": "Word", "xls": "Excel", "ppt": "PowerPoint"}
EXTENSIONS = {kind + suffix for kind in OFFICE for suffix in ("", "x", "m")}
LIMIT = 16 * 1024 * 1024


def read_part(package, name):
    if package.getinfo(name).file_size > LIMIT:
        raise ValueError("Office part too large")
    return package.read(name)


def xml(package, name):
    return ET.fromstring(read_part(package, name))


def first_part(package, main, tag, default):
    root = xml(package, main)
    node = root.find(".//{*}" + tag)
    if node is None:
        return default
    key = next((value for name, value in node.items() if name.endswith("}id")), None)
    folder, filename = posixpath.split(main)
    for rel in xml(package, f"{folder}/_rels/{filename}.rels"):
        if rel.get("Id") == key:
            return posixpath.normpath(posixpath.join(folder, rel.get("Target"))).lstrip("/")
    return default


def text_runs(node):
    return "".join(t.text or "" for t in node.iterfind(".//{*}t"))


def spreadsheet(package):
    name = first_part(package, "xl/workbook.xml", "sheet", "xl/worksheets/sheet1.xml")
    strings = []
    if "xl/sharedStrings.xml" in package.namelist():
        strings = [text_runs(si) for si in xml(package, "xl/sharedStrings.xml")]
    rows = []
    for row in xml(package, name).iterfind(".//{*}row"):
        values = [""] * 5
        for cell in row.findall("{*}c"):
            column = re.match(r"([A-E])\d+$", cell.get("r", ""))
            if not column:
                continue
            value = cell.findtext("{*}v") or cell.findtext("{*}f") or ""
            if cell.get("t") == "s" and value.isdigit():
                value = strings[int(value)]
            elif cell.get("t") == "inlineStr":
                value = text_runs(cell)
            values[ord(column[1]) - 65] = value
        rows.append(values)
        if len(rows) == 12:
            break
    return rows


def modern(package, kind):
    if kind == "xls":
        return spreadsheet(package)
    if kind == "doc":
        name = "word/document.xml"
    else:
        name = first_part(package, "ppt/presentation.xml", "sldId", "ppt/slides/slide1.xml")
    return [text_runs(p) for p in xml(package, name).iterfind(".//{*}p")][:40]


def slide_text(data, depth=0):
    # PowerPoint binary records have an eight-byte header. Containers nest records.
    offset = 0
    while offset + 8 <= len(data) and depth < 32:
        flags, kind, size = struct.unpack_from("<HHI", data, offset)
        offset += 8
        body = data[offset:offset + size]
        offset += size
        if depth == 0:
            if kind == 1006:  # First Slide container, excluding masters and notes.
                yield from slide_text(body, 1)
                return
        elif kind in (4000, 4008):
            yield body.decode("utf-16le" if kind == 4000 else "cp1252", "replace")
        elif flags & 15 == 15:
            yield from slide_text(body, depth + 1)


def legacy(filename, kind):
    if kind == "xls":
        import xlrd
        book = xlrd.open_workbook(filename, on_demand=True)
        try:
            sheet = book.sheet_by_index(0)
            return [sheet.row_values(i, 0, 5) for i in range(min(12, sheet.nrows))]
        finally:
            book.release_resources()

    import olefile
    with olefile.OleFileIO(filename) as doc:
        name = "WordDocument" if kind == "doc" else "PowerPoint Document"
        if doc.get_size(name) > 4 * LIMIT:
            return []
        data = doc.openstream(name).read()
        if kind == "ppt":
            return list(slide_text(data))[:12]
        if struct.unpack_from("<H", data, 10)[0] & 0x100:
            return []
        start, end = struct.unpack_from("<II", data, 24)
        block = data[start:min(end, start + 4096)]
        encoding = "utf-16le" if b"\x00" in block[:100] else "cp1252"
        return block.decode(encoding, "replace").splitlines()[:40]


def draw_preview(kind, lines):
    from PIL import Image, ImageDraw, ImageFont
    width, height = {"doc": (180, 240), "xls": (320, 208), "ppt": (320, 180)}[kind]
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=10)
    if kind == "xls":
        for i, row in enumerate(lines):
            for j, value in enumerate(row):
                x, y = j * 64, i * 17
                draw.rectangle((x, y, x + 64, y + 17), fill="#dcf0e6" if not i else "white", outline="#c7d5d0")
                draw.text((x + 3, y + 3), str(value)[:10], font=font, fill="#15352a")
        return image
    y = 46 if kind == "ppt" else 14
    title = True
    for paragraph in lines:
        text = " ".join(paragraph[:500].split())
        if not text:
            continue
        size = (18 if kind == "ppt" else 13) if title else 10
        font = ImageFont.load_default(size=size)
        for line in textwrap.wrap(text, int((width - 28) / (size * 0.55))):
            draw.text((12, y), line, font=font, fill="#204975" if title else "#282828")
            y += size + 3
            if y >= height - 12:
                return image
        title = False
        y += 4
    return image


def office_preview(filename, extension):
    from PIL import Image
    kind = extension[:3]
    image = None
    if extension == kind:
        lines = legacy(filename, kind)
    else:
        with ZipFile(filename) as package:
            for name in package.namelist():
                if re.fullmatch(r"docProps/thumbnail\.(png|jpe?g)", name, re.I):
                    try:
                        with Image.open(io.BytesIO(read_part(package, name)), formats=("PNG", "JPEG")) as saved:
                            if saved.width * saved.height <= 16000000:
                                saved.thumbnail((320, 240))
                                candidate = saved.convert("RGB")
                                if all(low == high for low, high in candidate.getextrema()):
                                    continue
                                image = candidate
                                break
                    except (OSError, ValueError):
                        continue
            if image is None:
                lines = modern(package, kind)
    if image is None:
        if not lines:
            return "", None
        image = draw_preview(kind, lines)
    output = io.BytesIO()
    image.save(output, "PNG")
    return OFFICE[kind], output.getvalue()
