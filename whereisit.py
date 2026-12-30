"""Read conventional WhereIsIt XML reports as a stream."""
import re
from collections import defaultdict, deque
from datetime import datetime
from xml.etree.ElementTree import ParseError, XMLParser


class ReportError(ValueError):
    pass


class ReportReader:
    def __init__(self):
        self.title = ""
        self.records = deque()
        self.depth = 0
        self.item_depth = None
        self.kind = ""
        self.fields = None
        self.field = ""
        self.chunks = []

    def start(self, tag, attributes):
        tag = tag.rsplit("}", 1)[-1].upper()
        attributes = {name.upper(): value for name, value in attributes.items()}
        self.depth += 1
        if self.depth == 1:
            if tag != "REPORT":
                raise ReportError("Pilih laporan WhereIsIt dengan format XML standar (menu XML).")
            self.title = attributes.get("TITLE", "").strip()
        if tag == "ITEM":
            if self.item_depth is not None:
                raise ReportError("Entri XML bertumpuk. Ekspor ulang sebagai XML standar.")
            self.item_depth = self.depth
            self.kind = attributes.get("ITEMTYPE", "").strip().casefold()
            self.fields = defaultdict(list)
        elif self.item_depth is not None and self.depth == self.item_depth + 1:
            self.field = tag
            self.chunks = []

    def data(self, text):
        if self.field:
            self.chunks.append(text)

    def end(self, tag):
        if self.item_depth is not None:
            if self.depth == self.item_depth + 1 and self.field:
                self.fields[self.field].append("".join(self.chunks).strip())
                self.field = ""
                self.chunks = []
            elif self.depth == self.item_depth:
                self.records.append((self.kind, self.fields))
                self.item_depth = None
        self.depth -= 1

    def doctype(self, name, public_id, system_id):
        raise ReportError("Laporan XML yang berisi deklarasi DTD tidak didukung.")

    def close(self):
        pass

    def read(self, path, check_cancel):
        parser = XMLParser(target=self)
        try:
            with open(path, "rb") as stream:
                while chunk := stream.read(65536):
                    check_cancel()
                    parser.feed(chunk)
                    while self.records:
                        yield self.records.popleft()
                parser.close()
        except ParseError as error:
            raise ReportError(f"XML WhereIsIt tidak valid ({error}).") from error


def field(fields, *names):
    return next((value for name in names for value in fields.get(name, ()) if value), "")


def tags(fields):
    values = (
        value for name in ("FLAG", "TAG", "TAGS", "CATEGORY", "CATEGORIES")
        for value in fields.get(name, ())
    )
    return [part.strip() for value in values for part in re.split(r"[;,|\n]", value) if part.strip()]


def entry_path(fields, directory):
    name = field(fields, "NAME")
    extension = field(fields, "EXT").lstrip(".")
    if not directory and name and extension and not name.casefold().endswith("." + extension.casefold()):
        name += "." + extension
    folder = field(fields, "PATH").replace("\\", "/")
    folder = re.sub(r"^[a-zA-Z]:", "", folder)
    parents = [part for part in folder.split("/") if part]
    if not name or "/" in name or "\\" in name or any(
        part in (".", "..") for part in [*parents, name]
    ):
        raise ReportError("Laporan berisi path berkas atau folder yang tidak valid.")
    return "/".join([*parents, name]).encode("utf-8")


def file_size(fields):
    value = re.sub(r"\s+", "", field(fields, "SIZE"))
    if re.fullmatch(r"[0-9]{1,3}(?:[,.][0-9]{3})+", value):
        value = value.replace(",", "").replace(".", "")
    if re.fullmatch(r"[0-9]{1,19}", value):
        size = int(value)
        if size < 2**63:
            return size
    return None


def modified_time(fields):
    date = field(fields, "DATE")
    time = field(fields, "TIME") or "00:00:00"
    try:
        return datetime.fromisoformat(f"{date}T{time}").timestamp()
    except (ValueError, OverflowError, OSError):
        pass

    months = "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split()
    aliases = {"MRZ": "MAR", "MÄR": "MAR", "MAI": "MAY", "OKT": "OCT", "DEZ": "DEC"}
    match = re.fullmatch(r"(\d{1,4})-([\wÄä]{3})-(\d{1,4})", date)
    if match:
        first, month, last = match.groups()
        month = aliases.get(month.upper(), month.upper())
        if len(first) == 4:
            first, last = last, first
        if month in months and len(last) == 4:
            date = f"{last}-{months.index(month) + 1:02d}-{int(first):02d}"
    for form in ("%Y-%m-%d", "%d-%m-%Y"):
        try:
            day = datetime.strptime(date, form).date()
            hour = datetime.strptime(time, "%H:%M:%S").time()
            return datetime.combine(day, hour).timestamp()
        except (ValueError, OverflowError, OSError):
            continue
    return None
