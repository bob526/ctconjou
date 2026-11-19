"""Read the small, fixed-width source tables with the Python standard library."""
from dataclasses import dataclass
from pathlib import Path
import re
import xml.etree.ElementTree as ET
from zipfile import ZipFile

TABLE = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
TEXT = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
STYLE = "{urn:oasis:names:tc:opendocument:xmlns:style:1.0}"


@dataclass
class SourceRow:
    name: str
    kind: str
    grade: str
    source: str
    sheet: str
    row: int
    area: str = ""
    note: str = ""
    deleted: bool = False


def _text(element):
    text = element.text or ""
    for child in element:
        if child.tag == TEXT + "s":
            text += " " * min(int(child.get(TEXT + "c", "1")), 100)
        elif child.tag in (TEXT + "tab", TEXT + "line-break"):
            text += " "
        else:
            text += _text(child)
        text += child.tail or ""
    return text


def read_ods(path: Path, kind: str, grade: str | None = None) -> list[SourceRow]:
    with ZipFile(path) as archive:
        root = ET.fromstring(archive.read("content.xml"))
        style_roots = [root]
        if "styles.xml" in archive.namelist():
            style_roots.append(ET.fromstring(archive.read("styles.xml")))
    styles = {s.get(STYLE + "name"): s for root_ in style_roots
              for s in root_.iter(STYLE + "style")}

    def struck(style_name, seen=None):
        seen = set() if seen is None else seen
        if style_name not in styles or style_name in seen:
            return False
        seen.add(style_name)
        s = styles[style_name]
        props = s.find(STYLE + "text-properties")
        if props is not None and STYLE + "text-line-through-style" in props.attrib:
            return props.get(STYLE + "text-line-through-style") != "none"
        return struck(s.get(STYLE + "parent-style-name"), seen)

    result = []
    for table in root.iter(TABLE + "table"):
        sheet = table.get(TABLE + "name", "")
        sheet_grade = grade
        if kind == "conference":
            match = re.search(r"(?:等級|級別)\s*([AB])", sheet, re.I)
            if not match:
                continue
            sheet_grade = match[1].upper()
        area = ""
        row_number = 0
        for row in table.iter(TABLE + "table-row"):
            # Ignore huge repeated trailing empty rows/columns in LibreOffice files.
            repeat = int(row.get(TABLE + "number-rows-repeated", "1"))
            row_number += 1
            cells = []
            for cell in row:
                if cell.tag not in (TABLE + "table-cell", TABLE + "covered-table-cell"):
                    continue
                text = " ".join(_text(p) for p in cell.findall(TEXT + "p"))
                text = " ".join(text.split())
                # A whole struck cell is deleted; an isolated struck word isn't.
                deleted = struck(cell.get(TABLE + "style-name"))
                if not deleted:
                    runs = [e for e in cell.iter(TEXT + "span") if _text(e).strip()]
                    deleted = bool(runs) and all(struck(e.get(TEXT + "style-name")) for e in runs) and (
                        " ".join(_text(e).strip() for e in runs) == text
                    )
                count = min(int(cell.get(TABLE + "number-columns-repeated", "1")), 7 - len(cells))
                cells.extend([(text, deleted)] * count)
                if len(cells) == 7:
                    break
            cells.extend([("", False)] * (7 - len(cells)))
            if kind == "conference" and cells[1][0] and not cells[2][0]:
                area = cells[1][0]
            if re.fullmatch(r"\d+[.、]?", cells[0][0]):
                name_index, note_index = (1, 5) if kind == "journal" else (2, 6)
                name = cells[name_index][0]
                if name:
                    if repeat != 1:
                        raise ValueError(f"{path.name} {sheet} 第 {row_number} 列：資料列意外重複")
                    note = cells[note_index][0]
                    result.append(SourceRow(name, kind, sheet_grade, path.name, sheet,
                                            row_number, area, note,
                                            cells[name_index][1] or "刪除" in note))
            row_number += repeat - 1
    if not result:
        raise ValueError(f"{path.name}：找不到期刊／會議資料列，請檢查表格格式")
    if kind == "conference" and {r.grade for r in result} != {"A", "B"}:
        raise ValueError(f"{path.name}：必須包含等級 A 與 B 工作表")
    return result
