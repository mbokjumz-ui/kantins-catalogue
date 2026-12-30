import csv
from datetime import datetime
from html import escape
from xml.etree import ElementTree as ET

from catalog import display_path


def export(stream, format_name, rows):
    columns = ["Media", "Path", "Byte", "Diubah", "Koleksi", "Lokasi", "Peminjam", "Catatan", "Atribut"]
    if format_name == "csv":
        writer = csv.writer(stream)
        writer.writerow(columns)
    elif format_name == "html":
        stream.write('<!doctype html><meta charset="utf-8"><title>Kantin\'s Catalogue</title><table border="1"><tr>')
        stream.write("".join(f"<th>{field}</th>" for field in columns) + "</tr>")
    else:
        stream.write('<?xml version="1.0" encoding="UTF-8"?><Katalog>')
    for row in rows:
        date = datetime.fromtimestamp(row["modified"]).isoformat() if row["date_known"] else ""
        values = [row["volume_label"], display_path(row["path"]), row["size"], date,
                  row["collection"], row["physical"], row["lent"], row["notes"], row["custom"]]
        values = [str(value) if value is not None else "" for value in values]
        if format_name == "csv":
            writer.writerow(["'" + v if v.startswith(("=", "+", "-", "@")) else v for v in values])
        elif format_name == "html":
            stream.write("<tr>" + "".join(f"<td>{escape(v)}</td>" for v in values) + "</tr>")
        else:
            item = ET.Element("Entri")
            for key, value in zip(columns, values):
                ET.SubElement(item, key).text = "".join(c for c in value if c >= " " or c in "\n\t")
            stream.write(ET.tostring(item, encoding="unicode"))
    if format_name == "xml":
        stream.write("</Katalog>")
    elif format_name == "html":
        stream.write("</table>")
