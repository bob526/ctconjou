"""Read reproducible SCI/SCIE, SSCI, A&HCI and EI source-list snapshots."""
import csv
import hashlib
import json
from pathlib import Path
import re

from .xlsx import read_xlsx


def issns(*values):
    result = []
    for value in values:
        value = re.sub(r"[^0-9Xx]", "", value)
        if len(value) == 8:
            result.append(value[:4] + "-" + value[4:].upper())
    return sorted(set(result))


def read_indexes(directory: Path):
    manifest = json.loads((directory / "sources.json").read_text(encoding="utf-8"))
    required = {"SCIE", "SSCI", "A&HCI", "EI"}
    if len(manifest["sources"]) != 4 or {s["index"] for s in manifest["sources"]} != required:
        raise ValueError("索引來源必須包含 SCIE、SSCI、A&HCI、EI 四份完整快照")
    records = []
    for source in manifest["sources"]:
        path = directory / source["filename"]
        if path.parent.resolve() != directory.resolve():
            raise ValueError("索引來源檔必須位於索引資料夾")
        if hashlib.sha256(path.read_bytes()).hexdigest() != source["sha256"]:
            raise ValueError(f"{path.name} 內容已變更，請使用 tools/import_indexes.py 更新來源資訊")
        count = 0
        if source["index"] != "EI":
            with path.open(encoding="utf-8-sig", newline="") as stream:
                reader = csv.DictReader(stream)
                if not {"Journal title", "ISSN", "eISSN"} <= set(reader.fieldnames or []):
                    raise ValueError(f"{path.name} 缺少 Journal title、ISSN、eISSN 欄位")
                for number, row in enumerate(reader, 2):
                    name = row["Journal title"].strip()
                    if name:
                        records.append(dict(name=name, kind="journal", ids=issns(row["ISSN"], row["eISSN"]),
                                            source=source, sheet="", row=number))
                        count += 1
        else:
            for sheet, rows in read_xlsx(path):
                if sheet not in {"SERIALS", "NON-SERIALS"}:
                    continue
                header = next((values for _, values in rows if values and values[0] == "Source title"), None)
                if not header or "Source Type" not in header:
                    raise ValueError(f"{path.name} / {sheet} 缺少來源欄位")
                for number, values in rows:
                    row = dict(zip(header, values))
                    source_type = row.get("Source Type")
                    # Trade journals, books, book series and discontinued titles
                    # are not automatically treated as academic journals/events.
                    if source_type not in {"Journal", "Proceeding"}:
                        continue
                    records.append(dict(name=row["Source title"],
                                        kind="journal" if source_type == "Journal" else "conference",
                                        ids=issns(row.get("ISSN", ""), row.get("EISSN", "")),
                                        source=source, sheet=sheet, row=number))
                    count += 1
        if not count:
            raise ValueError(f"{path.name} 未讀到任何索引紀錄")
    return manifest, records
