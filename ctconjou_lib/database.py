"""Rebuild and query a portable SQLite database. All queries are offline."""
from collections import Counter
from contextlib import closing
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile

from .names import base_name, normalize, source_aliases
from .ods import read_ods
from .indexes import read_indexes

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_VERSION = 2
INDEXES = "SCI／SCIE／EI／SSCI／A&HCI"


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def discover_sources(directory: Path):
    patterns = {
        "A": r"A\s*[級类類]\s*期刊.*\.ods",
        "B": r"B\s*[級类類]\s*期刊.*\.ods",
        "conference": r"Top[-_ ]*conf[-_ ]*List.*\.ods",
        "policy": r"博士班期刊論文類別認定辦法.*\.pdf",
        "exceptions": r"點數例外期刊列表.*\.pdf",
    }
    candidates = {key: [] for key in patterns}
    # Deliberately don't sort: use the first file returned by the OS.
    for path in directory.iterdir():
        if path.is_file():
            for key, pattern in patterns.items():
                if re.fullmatch(pattern, path.name, re.I):
                    candidates[key].append(path)
    missing = [key for key, paths in candidates.items() if not paths]
    if missing:
        raise ValueError("缺少來源檔：" + "、".join(patterns[key] for key in missing))
    warnings = []
    for key, paths in candidates.items():
        if len(paths) > 1:
            warnings.append(f"{key} 有多個來源，採用 OS 第一個回傳的 {paths[0].name}；"
                            "請手動移除不需要的舊檔。其他檔案：" + "、".join(p.name for p in paths[1:]))
    return {key: paths[0] for key, paths in candidates.items()}, warnings


def rebuild(resource_dir=ROOT / "resource", database=ROOT / "ctconjou.sqlite3", data_dir=ROOT / "data"):
    sources, warnings = discover_sources(resource_dir)
    policy = load_json(data_dir / "policy.json")
    hashes = {key: hashlib.sha256(path.read_bytes()).hexdigest() for key, path in sources.items()}
    for key in ("policy", "exceptions"):
        if hashes[key] != policy["documents"][key]["sha256"]:
            raise ValueError(f"{sources[key].name} 與已核對的規則版本不同；請依新 PDF 更新 "
                             "data/policy.json（包含規則與 SHA-256）後重建。舊資料庫未變更。")
    rows = read_ods(sources["A"], "journal", "A")
    rows += read_ods(sources["B"], "journal", "B")
    rows += read_ods(sources["conference"], "conference")
    groups = load_json(data_dir / "aliases.json")["groups"]
    group_by_target = {}
    for index, group in enumerate(groups):
        for target in group["targets"]:
            key = group["kind"], normalize(base_name(target))
            if key in group_by_target:
                raise ValueError(f"別名資料重複指定名稱：{target}")
            group_by_target[key] = index

    venues = {}

    def get_venue(name, kind, indexed_title=False):
        key = kind, normalize(name if indexed_title else base_name(name))
        group_id = group_by_target.get(key)
        identity = (kind, f"group:{group_id}") if group_id is not None else key
        if identity not in venues:
            venues[identity] = dict(name=name, kind=kind, grades=set(), aliases=set(),
                                    evidence=[], negative=[], exception=None, identifiers=set())
        venue = venues[identity]
        venue["aliases"].update({name} if indexed_title else source_aliases(name, kind))
        if group_id is not None:
            venue["aliases"].update(groups[group_id]["aliases"])
            # Targets can be historical names; they're names, never rank evidence.
            for target in groups[group_id]["targets"]:
                venue["aliases"].update(source_aliases(target, kind))
        return venue

    deleted = []
    for row in rows:
        if row.deleted:
            deleted.append(asdict(row))
            continue
        venue = get_venue(row.name, row.kind)
        venue["grades"].add(row.grade)
        venue["evidence"].append(asdict(row))
    for level, names in policy["negative"].items():
        for name in names:
            venue = get_venue(name, "journal")
            venue["negative"].append(level)
            venue["evidence"].append({"source": sources["policy"].name, "note": f"Neg-{level}"})
    for exception in policy["exceptions"]:
        venue = get_venue(exception["name"], "journal")
        venue["aliases"].update(exception.get("aliases", []))
        venue["exception"] = exception
        venue["evidence"].append({"source": sources["exceptions"].name,
                                   "note": f"例外列表第 {exception['item']} 項"})
    for journal in policy.get("indexed_journals", []):
        if journal["index"] not in {"SCI", "SCIE", "EI", "SSCI", "A&HCI"} or not journal["evidence"]:
            raise ValueError("indexed_journals 需指定 SCI／SCIE／EI／SSCI／A&HCI 及收錄依據 evidence")
        venue = get_venue(journal["name"], "journal")
        venue["grades"].add("C")
        venue["aliases"].update(journal.get("aliases", []))
        venue["evidence"].append({"source": "data/policy.json indexed_journals",
                                  "note": journal["index"] + "：" + journal["evidence"]})

    index_manifest, indexed_records = read_indexes(resource_dir / "indexes")
    known_names = {}
    conference_titles = {}
    for venue in venues.values():
        for alias in venue["aliases"]:
            key = venue["kind"], normalize(alias)
            known_names.setdefault(key, {})[id(venue)] = venue
            if venue["kind"] == "conference" and len(key[1].split()) >= 4:
                conference_titles.setdefault(key[1], {})[id(venue)] = venue
    title_pattern = re.compile("|".join(re.escape(t) for t in sorted(conference_titles, key=len, reverse=True)))
    by_issn = {}
    index_counts = Counter()

    def merge_venues(preferred, other):
        if preferred is other:
            return
        for field in ("grades", "aliases", "identifiers"):
            preferred[field].update(other[field])
        preferred["evidence"].extend(other["evidence"])
        preferred["negative"] = sorted(set(preferred["negative"] + other["negative"]))
        if other["exception"]:
            if preferred["exception"] and preferred["exception"] != other["exception"]:
                raise ValueError(f"相同 ISSN 出現不一致的例外規則：{preferred['name']}")
            preferred["exception"] = other["exception"]
        for identity, value in venues.items():
            if value is other:
                venues[identity] = preferred
        for names in known_names.values():
            for identity, value in names.items():
                if value is other:
                    names[identity] = preferred
        for identifier in other["identifiers"]:
            by_issn[identifier] = preferred

    for record in indexed_records:
        key = record["kind"], normalize(record["name"])
        candidates = {id(v): v for v in known_names.get(key, {}).values()}
        if not candidates and record["kind"] == "conference" and not re.search(
            r"\b(companion|adjunct|posters?|doctoral|co located)\b", key[1]
        ):
            # Require the full known title, not just an acronym. Keep workshop
            # proceedings separate from their parent conference's rank.
            for match in title_pattern.finditer(key[1]):
                if re.search(r"\bworkshops?\b", key[1]) and not re.search(r"\bworkshop\b", match[0]):
                    continue
                if ((match.start() == 0 or key[1][match.start()-1] == " ") and
                        (match.end() == len(key[1]) or key[1][match.end()] == " ")):
                    candidates = {**candidates, **conference_titles[match[0]]}
        if len(candidates) == 1:
            venue = next(iter(candidates.values()))
        else:
            candidates = {id(by_issn[i]): by_issn[i] for i in record["ids"] if i in by_issn}
            venue = next(iter(candidates.values())) if len(candidates) == 1 else get_venue(record["name"], record["kind"], True)
        # A later source can reveal that an earlier title variant belongs to a
        # department-listed journal. Merge before assigning grades, so querying
        # either full name or ISSN cannot incorrectly report the lower C grade.
        for identifier in record["ids"]:
            if identifier in by_issn:
                merge_venues(venue, by_issn[identifier])
        venue["aliases"].add(record["name"])
        venue["aliases"].update(record["ids"])
        venue["identifiers"].update(record["ids"])
        for identifier in record["ids"]:
            by_issn[identifier] = venue
        # Apply the series exception even to newly imported journal titles.
        for exception in policy["exceptions"]:
            prefix = normalize(exception.get("match_prefix", ""))
            if record["kind"] == "journal" and prefix and key[1].startswith(prefix + " "):
                venue["exception"] = exception
        venue["grades"].add("C")
        source = record["source"]
        index_counts[source["index"] + "/" + record["kind"]] += 1
        venue["evidence"].append({
            "source": source["filename"], "sheet": record["sheet"], "row": record["row"],
            "title": record["name"],
            "index": source["index"], "source_date": source["source_date"],
            "note": f"{source['index']} 收錄；清單版本 {source['source_date']}" +
                    ("；索引依據僅限此屆論文集" if record["kind"] == "conference" else ""),
            "url": source["download_url"],
        })

    metadata = {
        "schema_version": SCHEMA_VERSION,
        "built_at": datetime.now(timezone.utc).isoformat(),
        "sources": {k: {"name": p.name, "sha256": hashes[k]} for k, p in sources.items()},
        "deleted": deleted,
        "warnings": warnings,
        "index_sources": index_manifest,
        "index_counts": dict(index_counts),
        "rules": "Exception-list > Pos-A（非 Neg-A、Neg-B）> Pos-B（非 Neg-B）> 收錄索引的 C 級；不使用 JCR",
    }
    for name in ("aliases.json", "policy.json"):
        metadata[name] = hashlib.sha256((data_dir / name).read_bytes()).hexdigest()
    counts = Counter()
    # Build beside the destination, then atomically replace only after success.
    database.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".ctconjou-", suffix=".sqlite3", dir=database.parent)
    os.close(fd)
    try:
        with closing(sqlite3.connect(temporary)) as connection, connection:
            connection.executescript("""
                CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE venues (id INTEGER PRIMARY KEY, kind TEXT NOT NULL,
                    name TEXT NOT NULL, grade TEXT, details TEXT NOT NULL);
                CREATE TABLE aliases (venue_id INTEGER NOT NULL REFERENCES venues(id),
                    name TEXT NOT NULL, normalized TEXT NOT NULL,
                    PRIMARY KEY (venue_id, name));
                CREATE INDEX alias_normalized ON aliases(normalized);
            """)
            for venue in {id(v): v for v in venues.values()}.values():
                grade = None
                if not venue["exception"]:
                    if "A" in venue["grades"] and not venue["negative"]:
                        grade = "A"
                    elif "B" in venue["grades"] and "B" not in venue["negative"]:
                        grade = "B"
                    elif "C" in venue["grades"]:
                        grade = "C"
                aliases = sorted(venue.pop("aliases"))
                venue["grades"] = sorted(venue["grades"])
                venue["identifiers"] = sorted(venue["identifiers"])
                counts[f"{grade or '未列入／例外'} 級{'期刊' if venue['kind'] == 'journal' else '會議'}"] += 1
                cursor = connection.execute(
                    "INSERT INTO venues(kind,name,grade,details) VALUES (?,?,?,?)",
                    (venue["kind"], venue["name"], grade, json.dumps(venue, ensure_ascii=False)))
                connection.executemany("INSERT INTO aliases VALUES (?,?,?)",
                                       [(cursor.lastrowid, a, normalize(a)) for a in aliases])
            metadata["counts"] = dict(counts)
            connection.executemany("INSERT INTO metadata VALUES (?,?)",
                                   [(k, json.dumps(v, ensure_ascii=False)) for k, v in metadata.items()])
            if connection.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("新資料庫完整性檢查失敗")
        os.replace(temporary, database)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return metadata


def connect(database):
    if not database.is_file():
        raise ValueError("尚未建立資料庫，請先執行 ./ctconjou build")
    connection = sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        version = connection.execute("SELECT value FROM metadata WHERE key='schema_version'").fetchone()
        if version is None or json.loads(version[0]) != SCHEMA_VERSION:
            raise ValueError("資料庫版本不符，請執行 ./ctconjou build")
    except (sqlite3.Error, ValueError):
        connection.close()
        raise ValueError("資料庫損壞或版本不符，請執行 ./ctconjou build") from None
    return connection


def search(connection, query, kind=None):
    key = normalize(query)
    if not key:
        return []
    # instr is literal, so %, _ and SQL syntax cannot become search operators.
    sql = """SELECT v.*, a.name AS matched, a.normalized FROM venues v
             JOIN aliases a ON a.venue_id=v.id WHERE instr(a.normalized, ?) > 0"""
    parameters = [key]
    if kind:
        sql += " AND v.kind=?"
        parameters.append(kind)
    matches = {}
    for row in connection.execute(sql, parameters):
        score = (0 if row["normalized"] == key else
                 1 if f" {key} " in f" {row['normalized']} " else 2)
        previous = matches.get(row["id"])
        if previous is None or (score, len(row["matched"])) < (previous["score"], len(previous["matched"])):
            matches[row["id"]] = {**dict(row), "score": score, "details": json.loads(row["details"])}
    # The PDF also excludes the entire "Lecture Notes in ..." series.
    # Apply the stored prefix rule to a full name, not to arbitrary substrings.
    if kind != "conference" and not any(r["score"] == 0 for r in matches.values()):
        for row in connection.execute("SELECT * FROM venues WHERE kind='journal' AND grade IS NULL"):
            details = json.loads(row["details"])
            exception = details["exception"] or {}
            prefix = normalize(exception.get("match_prefix", ""))
            if prefix and key.startswith(prefix + " "):
                matches[-row["id"]] = {**dict(row), "name": query, "score": 0,
                                       "matched": query, "details": details}
    return sorted(matches.values(), key=lambda x: (x["score"], x["grade"] or "", x["name"].casefold(), x["kind"]))


def classify(result):
    details = result["details"]
    exception = details["exception"]
    if exception:
        return "例外期刊：" + exception["result"]
    kind = "期刊" if result["kind"] == "journal" else "會議"
    if result["grade"]:
        return f"{result['grade']} 級{kind}"
    return "不在清單內（未符合 A／B 條件，亦無指定索引收錄紀錄）"
