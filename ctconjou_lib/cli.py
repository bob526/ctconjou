"""Traditional Chinese command-line and REPL interface."""
import argparse
from pathlib import Path
import sqlite3
import sys
from zipfile import BadZipFile
import xml.etree.ElementTree as ET

from .database import ROOT, classify, connect, rebuild, search
from .names import normalize


def show_query(connection, query, kind=None, exact=False, limit=20, details=False):
    if not normalize(query):
        print("請輸入包含文字或數字的期刊／會議名稱。")
        return
    results = search(connection, query, kind)
    if exact:
        results = [r for r in results if r["score"] == 0]
    if not results:
        print(f"不在清單內：{query}")
        print("目前系上名單與索引快照皆無符合名稱／別名；可改用全名或 ISSN 查詢。")
        return
    print(f"找到 {len(results)} 筆：")
    visible = results[:limit] if limit else results
    for result in visible:
        info = result["details"]
        print(f"\n{classify(result)} — {result['name']}")
        print(f"  比對：{'名稱／別名精確符合' if result['score'] == 0 else '名稱／別名部分符合'}「{result['matched']}」")
        if result["kind"] == "conference" and result["grade"] == "C":
            print("  判定：EI 收錄的此屆論文集，依本工具指定規則歸 C 級會議。")
        if info["negative"]:
            print("  限制：列於 " + "、".join("Neg-" + n for n in info["negative"]))
        indexes = sorted({e["index"] + "（" + e["source_date"] + "）" for e in info["evidence"] if "index" in e})
        if indexes:
            print("  索引收錄：" + "、".join(indexes))
        if info["identifiers"]:
            print("  ISSN：" + "、".join(info["identifiers"]))
        evidence_rows = info["evidence"] if details else info["evidence"][:3]
        for evidence in evidence_rows:
            location = evidence["source"]
            if "sheet" in evidence:
                if evidence["sheet"]:
                    location += f" / {evidence['sheet']}"
                location += f" / 第 {evidence['row']} 列"
            if evidence.get("area"):
                location += " / " + evidence["area"]
            print("  來源：" + location)
            if details and evidence.get("title"):
                print("  來源名稱：" + evidence["title"])
            if evidence.get("note"):
                print("  附註：" + evidence["note"])
            if details and evidence.get("url"):
                print("  網址：" + evidence["url"])
        if len(evidence_rows) < len(info["evidence"]):
            print(f"  另有 {len(info['evidence']) - len(evidence_rows)} 筆來源，可加 --details 查看。")
    if len(visible) < len(results):
        print(f"\n已列出前 {len(visible)} 筆；使用 --limit 0 顯示全部，或 --exact／更完整名稱縮小範圍。")


def parser():
    result = argparse.ArgumentParser(
        prog="ctconjou", description="離線查詢系上期刊／會議分級；build 重建資料庫，無名稱時進入互動模式。",
        epilog="例：./ctconjou FAST | ./ctconjou IEEE Transactions on Computers | ./ctconjou build")
    result.add_argument("name", nargs="*", help="期刊／會議名稱，空白不必加引號")
    result.add_argument("--kind", choices=["journal", "conference"], help="僅查期刊或會議")
    result.add_argument("--exact", action="store_true", help="僅列出名稱／別名精確符合的項目")
    result.add_argument("--limit", type=int, default=20, help="最多顯示筆數，預設 20；0 表示全部")
    result.add_argument("--details", action="store_true", help="顯示全部來源紀錄與索引下載網址")
    result.add_argument("--resource-dir", type=Path, default=ROOT / "resource", help="來源目錄，預設為程式旁的 resource")
    result.add_argument("--database", type=Path, default=ROOT / "ctconjou.sqlite3", help="SQLite 資料庫路徑")
    return result


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.name == ["build"]:
            if args.exact or args.kind:
                raise ValueError("build 不接受查詢選項 --exact 或 --kind")
            info = rebuild(args.resource_dir, args.database)
            print(f"資料庫已重建：{args.database}")
            for source in info["sources"].values():
                print("  來源：" + source["name"])
            for message in info["warnings"]:
                print("提醒：" + message)
            for label, count in sorted(info["counts"].items()):
                print(f"  {label}：{count} 筆")
            print(f"  略過刪除資料：{len(info['deleted'])} 筆")
            for index, count in info["index_counts"].items():
                print(f"  匯入索引 {index}：{count} 筆來源紀錄")
            return 0
        if args.limit < 0:
            raise ValueError("--limit 不可小於 0")
        connection = connect(args.database)
        try:
            if args.name:
                show_query(connection, " ".join(args.name), args.kind, args.exact, args.limit, args.details)
            else:
                print("請輸入期刊／會議名稱；輸入 :quit、:q、exit，或按 Ctrl-D／Ctrl-C 離開。")
                while True:
                    try:
                        query = input("ctconjou> ").strip()
                    except (EOFError, KeyboardInterrupt):
                        print()
                        break
                    if query.casefold() in {":quit", ":q", "exit", "quit"}:
                        break
                    if query:
                        show_query(connection, query, args.kind, args.exact, args.limit, args.details)
        finally:
            connection.close()
        return 0
    except (OSError, ValueError, sqlite3.Error, BadZipFile, ET.ParseError, KeyError, TypeError) as error:
        print(f"錯誤：{error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\n已取消。", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
