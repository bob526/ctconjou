#!/usr/bin/env python3
"""Validate and install downloaded index lists with explicit provenance."""
import argparse
import csv
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import xml.etree.ElementTree as ET
from zipfile import BadZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from ctconjou_lib.database import ROOT
from ctconjou_lib.indexes import read_indexes
from ctconjou_lib.xlsx import read_xlsx


def main():
    parser = argparse.ArgumentParser(description="匯入已下載的 SCIE／SSCI／A&HCI CSV 或 XLSX 與 EI XLSX，更新索引快照。")
    for name in ("scie", "ssci", "ahci", "ei"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--wos-date", required=True, help="WoS 清單版本日期，例如 2026-08")
    parser.add_argument("--ei-date", required=True, help="EI 清單版本日期，例如 2026-08-07")
    parser.add_argument("--wos-source", required=True, help="實際取得 WoS 清單的來源網址")
    parser.add_argument("--ei-source", required=True, help="實際取得 EI 清單的來源網址")
    parser.add_argument("--destination", type=Path, default=ROOT / "resource" / "indexes")
    args = parser.parse_args()
    args.destination.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix=".index-import-", dir=args.destination) as temp:
            staging = Path(temp)
            sources = []
            for key, index in (("scie", "SCIE"), ("ssci", "SSCI"), ("ahci", "A&HCI"), ("ei", "EI")):
                path = getattr(args, key)
                output = staging / (key.upper() + (".xlsx" if key == "ei" else ".csv"))
                if key != "ei" and path.suffix.lower() == ".xlsx":
                    found = False
                    with output.open("w", encoding="utf-8", newline="") as stream:
                        writer = csv.writer(stream)
                        for _, rows in read_xlsx(path):
                            header = None
                            for _, values in rows:
                                if {"Journal title", "ISSN", "eISSN"} <= set(values):
                                    header = values
                                    if not found:
                                        writer.writerow(["Journal title", "ISSN", "eISSN"])
                                    found = True
                                    continue
                                if header:
                                    row = dict(zip(header, values))
                                    if row.get("Journal title"):
                                        writer.writerow([row.get(k, "") for k in ("Journal title", "ISSN", "eISSN")])
                    if not found:
                        raise ValueError(f"{path} 找不到 Clarivate 欄位")
                else:
                    shutil.copyfile(path, output)
                sources.append({
                    "index": index, "filename": output.name,
                    "source_date": args.ei_date if key == "ei" else args.wos_date,
                    "downloaded_at": date.today().isoformat(),
                    "sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
                    "official_url": ("https://www.elsevier.com/products/engineering-village/databases/compendex"
                                     if key == "ei" else "https://mjl.clarivate.com/collection-list-downloads"),
                    "download_url": args.ei_source if key == "ei" else args.wos_source,
                    "provenance": "使用者匯入的來源快照，版本與下載網址由匯入參數指定",
                })
            (staging / "sources.json").write_text(json.dumps({"sources": sources}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            _, records = read_indexes(staging)
            for source in sources:
                os.replace(staging / source["filename"], args.destination / source["filename"])
            os.replace(staging / "sources.json", args.destination / "sources.json")
            print(f"已驗證並匯入 {len(records)} 筆索引來源紀錄；請執行 ./ctconjou build。")
    except (OSError, ValueError, KeyError, BadZipFile, ET.ParseError) as error:
        print(f"錯誤：{error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
