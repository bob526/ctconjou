"""Read values from public XLSX source lists without a spreadsheet dependency."""
import posixpath
import re
import xml.etree.ElementTree as ET
from zipfile import ZipFile

MAIN = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


def read_xlsx(path):
    with ZipFile(path) as archive:
        strings = []
        if "xl/sharedStrings.xml" in archive.namelist():
            root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
            strings = ["".join(t.text or "" for t in si.iter(MAIN + "t")) for si in root]
        relationships = {r.get("Id"): r.get("Target") for r in ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))}
        workbook = ET.fromstring(archive.read("xl/workbook.xml"))
        for sheet in workbook.find(MAIN + "sheets"):
            target = relationships[sheet.get(REL + "id")]
            member = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join("xl", target))
            rows = []
            with archive.open(member) as stream:
                for _, row in ET.iterparse(stream, events=("end",)):
                    if row.tag != MAIN + "row":
                        continue
                    values = {}
                    for cell in row.findall(MAIN + "c"):
                        match = re.match(r"([A-Z]+)", cell.get("r", "A1"))
                        column = 0
                        for letter in match[1]:
                            column = column * 26 + ord(letter) - 64
                        value = cell.findtext(MAIN + "v", "")
                        if cell.get("t") == "s" and value:
                            value = strings[int(value)]
                        elif cell.get("t") == "inlineStr":
                            value = "".join(t.text or "" for t in cell.iter(MAIN + "t"))
                        values[column - 1] = value.strip()
                    if values:
                        rows.append((int(row.get("r", "1")), [values.get(i, "") for i in range(max(values) + 1)]))
                    row.clear()
            yield sheet.get("name"), rows
