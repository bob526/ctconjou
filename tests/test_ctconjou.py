import contextlib
import csv
import hashlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from xml.sax.saxutils import escape
from zipfile import ZipFile

from ctconjou_lib.cli import show_query
from ctconjou_lib.database import ROOT, classify, connect, discover_sources, rebuild, search
from ctconjou_lib.indexes import read_indexes
from ctconjou_lib.names import normalize, source_aliases
from ctconjou_lib.ods import SourceRow, read_ods


def write_xlsx(path, sheets):
    main = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
    rel = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
    with ZipFile(path, 'w') as z:
        sheet_xml = ''.join(f'<sheet name="{escape(name)}" sheetId="{i}" r:id="rId{i}"/>'
                            for i, name in enumerate(sheets, 1))
        z.writestr('xl/workbook.xml', f'<workbook xmlns="{main}" xmlns:r="{rel}"><sheets>{sheet_xml}</sheets></workbook>')
        rel_xml = ''.join(f'<Relationship Id="rId{i}" Target="worksheets/sheet{i}.xml"/>' for i in range(1, len(sheets)+1))
        z.writestr('xl/_rels/workbook.xml.rels', f'<Relationships>{rel_xml}</Relationships>')
        for i, rows in enumerate(sheets.values(), 1):
            body = []
            for row_number, values in enumerate(rows, 1):
                cells = ''.join(f'<c r="{chr(65+j)}{row_number}" t="inlineStr"><is><t>{escape(v)}</t></is></c>'
                                for j, v in enumerate(values))
                body.append(f'<row r="{row_number}">{cells}</row>')
            z.writestr(f'xl/worksheets/sheet{i}.xml', f'<worksheet xmlns="{main}"><sheetData>{"".join(body)}</sheetData></worksheet>')


def index_fixture(directory):
    directory.mkdir(parents=True, exist_ok=True)
    sources = []
    for index in ('SCIE', 'SSCI', 'A&HCI', 'EI'):
        path = directory / (index.replace('&', '') + ('.xlsx' if index == 'EI' else '.csv'))
        if index == 'EI':
            write_xlsx(path, {
                'SERIALS': [['Source title', 'Source Type', 'ISSN', 'EISSN'],
                            ['Synthetic Engineering Journal', 'Journal', '1234567X', ''],
                            ['Not a Scholarly Journal', 'Trade Journal', '', ''],
                            ['Lecture Notes in Testing', 'Book Series', '', '']],
                'NON-SERIALS': [['Source title', 'Source Type'],
                                ['Testing Conference 2026', 'Proceeding'], ['A Book', 'Book']],
                'DISCONTINUED': [['Source title', 'Source Type'], ['Discontinued Journal', 'Journal']],
            })
        else:
            with path.open('w', newline='', encoding='utf-8-sig') as f:
                writer = csv.writer(f)
                writer.writerow(['Journal title', 'ISSN', 'eISSN'])
                writer.writerow([index + ' Example Journal', '1234-567X', ''])
        sources.append({'index': index, 'filename': path.name,
                        'source_date': '2026-08', 'download_url': 'https://example.org/source',
                        'sha256': hashlib.sha256(path.read_bytes()).hexdigest()})
    (directory / 'sources.json').write_text(json.dumps({'sources': sources}))


class CatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.database = Path(cls.temp.name) / 'catalog.sqlite3'
        cls.metadata = rebuild(database=cls.database)
        cls.connection = connect(cls.database)

    @classmethod
    def tearDownClass(cls):
        cls.connection.close()
        cls.temp.cleanup()

    def exact(self, query, kind=None):
        return [r for r in search(self.connection, query, kind) if r['score'] == 0]

    def test_fast_preserves_acronym_and_name_substring(self):
        result = search(self.connection, 'FAST')
        self.assertEqual(result[0]['name'], 'USENIX Conference on File and Storage Technologies')
        self.assertEqual(result[0]['grade'], 'B')
        self.assertEqual(result[1]['name'], 'FSE - Fast Software Encryption')
        self.assertEqual(result[1]['grade'], 'B')
        self.assertEqual([r['id'] for r in result], [r['id'] for r in search(self.connection, 'Fast')])

    def test_aliases_and_long_transaction_names(self):
        for query in ('TPAMI', 'IEEE Transactions on Pattern Analysis and Machine Intelligence',
                      'IEEE Trans on Pattern Analysis and Machine Intelligence'):
            with self.subTest(query=query):
                result = self.exact(query)
                self.assertEqual(len(result), 1)
                self.assertEqual(result[0]['grade'], 'A')
        for query in ('NeurIPS', 'JACM', 'TOSEM', 'JBHI', 'TNNLS'):
            self.assertEqual(self.exact(query)[0]['grade'], 'A')

    def test_acronym_collision_is_not_used_for_rank(self):
        results = search(self.connection, 'International Semantic Web Conference')
        self.assertFalse(any(r['grade'] in ('A', 'B') for r in results))
        results = search(self.connection, 'Foundations of Software Engineering')
        self.assertTrue(results)
        self.assertFalse(any(r['name'] == 'FSE - Fast Software Encryption' for r in results))

    def test_deleted_uai_and_merged_duplicates(self):
        for name in ('UAI', 'ICML', 'NIPS', 'EMSOFT'):
            with self.subTest(name=name):
                rows = self.exact(name)
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]['grade'], 'A')
        uai = self.exact('UAI')[0]
        self.assertFalse(any(e.get('grade') == 'B' for e in uai['details']['evidence']))
        self.assertEqual(len(self.metadata['deleted']), 1)

    def test_negative_lists_do_not_override_valid_b(self):
        for query in ('IEEE Access', 'Scientific Reports'):
            result = self.exact(query)[0]
            self.assertEqual(result['grade'], 'B')
            self.assertIn('A', result['details']['negative'])
        result = self.exact('ESWA')[0]
        self.assertEqual(result['grade'], 'C')
        self.assertIn('B', result['details']['negative'])

    def test_all_required_indexes_can_supply_c(self):
        for name, index in [('Nature', 'SCIE'), ('Social Forces', 'SSCI'), ('Art History', 'A&HCI')]:
            result = self.exact(name)[0]
            self.assertEqual(result['grade'], 'C')
            self.assertIn(index, {e.get('index') for e in result['details']['evidence']})
        counts = self.metadata['index_counts']
        self.assertEqual(counts, {'SCIE/journal': 9425, 'SSCI/journal': 3537,
                                'A&HCI/journal': 1799, 'EI/journal': 4613, 'EI/conference': 53498})

    def test_exception_priority_over_indexed(self):
        result = self.exact('JIT')[0]
        self.assertIsNone(result['grade'])
        self.assertIn('不計入畢業點數', classify(result))
        self.assertTrue(any(e.get('index') for e in result['details']['evidence']))
        self.assertIn('1.0 點', classify(self.exact('TCE')[0]))
        self.assertIn('不歸類為期刊', classify(self.exact('LNCS')[0]))
        self.assertIn('不歸類為期刊', classify(self.exact('Lecture Notes in Future Testing')[0]))
        wseas = self.exact('WSEAS Transactions on Computers')[0]
        self.assertIn('95.9.21', classify(wseas))

    def test_issn_is_an_alias(self):
        self.assertEqual(self.exact('0957-4174')[0]['name'], 'Expert Systems with Applications')

    def test_indexed_conference_is_per_edition(self):
        name = '11th International Conference on Fast Sea Transportation, FAST 2011 - Proceedings'
        result = self.exact(name, 'conference')[0]
        self.assertEqual(result['grade'], 'C')
        self.assertIn('2011', result['name'])
        self.assertIn('僅限此屆', result['details']['evidence'][0]['note'])
        self.assertEqual(self.exact(name.replace('2011', '2099')), [])

    def test_parent_conference_rank_is_not_given_to_workshop(self):
        name = '1st International Conference on Learning Representations, ICLR 2013 - Workshop Track Proceedings'
        self.assertEqual(self.exact(name)[0]['grade'], 'C')
        parent = '11th International Conference on Learning Representations, ICLR 2023'
        self.assertEqual(self.exact(parent)[0]['grade'], 'A')

    def test_missing_and_nontext_queries(self):
        for query in ('Nonexistent Journal ZZZ123999', '   ', '%_'):
            self.assertEqual(search(self.connection, query), [])
        self.assertEqual(search(self.connection, "'; DROP TABLE venues; --"), [])
        self.assertTrue(self.exact('ICML'))

    def test_kind_and_limit(self):
        self.assertTrue(all(r['kind'] == 'journal' for r in search(self.connection, 'FAST', 'journal')))
        self.assertTrue(all(r['kind'] == 'conference' for r in search(self.connection, 'FAST', 'conference')))
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            show_query(self.connection, 'FAST', limit=2)
        output = stream.getvalue()
        self.assertIn('前 2 筆', output)
        self.assertIn('FSE - Fast Software Encryption', output)

    def test_title_variants_linked_by_issn_keep_department_grade(self):
        for query in ('FUTURE GENERATION COMPUTER SYSTEMS-THE INTERNATIONAL JOURNAL OF ESCIENCE',
                      '0167-739X', 'IEEE TRANSACTIONS ON SYSTEMS MAN CYBERNETICS-SYSTEMS', '2168-2216'):
            with self.subTest(query=query):
                results = self.exact(query)
                self.assertEqual(len(results), 1)
                self.assertEqual(results[0]['grade'], 'A')

    def test_full_sources_and_notes_retained(self):
        icc = self.exact('ICC')[0]
        self.assertTrue(any('Oral' in e.get('note', '') for e in icc['details']['evidence']))
        self.assertTrue(any(e.get('row') == 99 for e in icc['details']['evidence']))

    def test_cli_spaces_quotes_and_different_cwd(self):
        prefix = [str(ROOT / 'ctconjou'), '--database', str(self.database), '--exact']
        outputs = []
        for args in (['IEEE', 'Transactions', 'on', 'Computers'], ['IEEE Transactions on Computers']):
            result = subprocess.run(prefix + args, cwd=self.temp.name, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('A 級期刊', result.stdout)
            outputs.append(result.stdout)
        self.assertEqual(*outputs)

    def test_interactive_multiple_queries_and_eof(self):
        prefix = [str(ROOT / 'ctconjou'), '--database', str(self.database), '--exact']
        for input_ in ('\nTPAMI\nESWA\n:quit\n', 'TPAMI\nESWA\n'):
            result = subprocess.run(prefix, input=input_, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0)
            self.assertIn('A 級期刊', result.stdout)
            self.assertIn('C 級期刊', result.stdout)
            self.assertGreaterEqual(result.stdout.count('ctconjou>'), 3)

    def test_no_match_says_not_listed(self):
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            show_query(self.connection, 'Nonexistent Journal ZZZ123999')
        self.assertIn('不在清單內', stream.getvalue())
        self.assertNotIn('C 級', stream.getvalue())


class SourceTests(unittest.TestCase):
    def test_actual_ods_counts(self):
        sources, _ = discover_sources(ROOT / 'resource')
        self.assertEqual(len(read_ods(sources['A'], 'journal', 'A')), 90)
        self.assertEqual(len(read_ods(sources['B'], 'journal', 'B')), 183)
        conf = read_ods(sources['conference'], 'conference')
        self.assertEqual(len(conf), 168)
        self.assertEqual(sum(r.deleted for r in conf), 1)

    def test_general_names_and_first_os_result(self):
        paths = [Path('/fake/A級期刊_old.ods'), Path('/fake/A級期刊_new.ods'),
                 Path('/fake/B類期刊_latest.ODS'), Path('/fake/Top_conf_List2026.ods'),
                 Path('/fake/博士班期刊論文類別認定辦法2026.pdf'), Path('/fake/點數例外期刊列表2026.pdf')]
        with patch.object(Path, 'iterdir', return_value=iter(paths)), patch.object(Path, 'is_file', return_value=True):
            sources, warnings = discover_sources(Path('/fake'))
        self.assertEqual(sources['A'], paths[0])
        self.assertEqual(len(warnings), 1)
        with patch.object(Path, 'iterdir', return_value=iter([paths[1], paths[0], *paths[2:]])), patch.object(Path, 'is_file', return_value=True):
            sources, _ = discover_sources(Path('/fake'))
        self.assertEqual(sources['A'], paths[1])

    def test_formatting_and_no_publisher_alias(self):
        self.assertEqual(normalize('  ＦＡＳＴ  '), 'fast')
        self.assertEqual(normalize('Security & Privacy'), normalize('Security and Privacy'))
        self.assertNotIn('Elsevier', source_aliases('Heliyon (Elsevier)', 'journal'))

    def test_indexes_filter_books_and_discontinued(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            index_fixture(directory)
            _, records = read_indexes(directory)
            self.assertEqual(len(records), 5)
            self.assertEqual(sum(r['kind'] == 'conference' for r in records), 1)
            self.assertFalse(any(r['name'] in ('A Book', 'Discontinued Journal', 'Not a Scholarly Journal') for r in records))
            self.assertEqual(records[-2]['ids'], ['1234-567X'])

    def test_hash_mismatch_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            index_fixture(directory)
            (directory / 'SCIE.csv').write_text('changed')
            with self.assertRaisesRegex(ValueError, '內容已變更'):
                read_indexes(directory)

    def test_missing_index_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            index_fixture(directory)
            manifest = json.loads((directory / 'sources.json').read_text())
            manifest['sources'].pop()
            (directory / 'sources.json').write_text(json.dumps(manifest))
            with self.assertRaisesRegex(ValueError, '四份完整快照'):
                read_indexes(directory)

    def test_index_import_tool(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            source, destination = directory / 'source', directory / 'destination'
            index_fixture(source)
            result = subprocess.run([sys.executable, str(ROOT / 'tools/import_indexes.py'),
                '--scie', str(source/'SCIE.csv'), '--ssci', str(source/'SSCI.csv'),
                '--ahci', str(source/'AHCI.csv'), '--ei', str(source/'EI.xlsx'),
                '--destination', str(destination), '--wos-date', '2026-08', '--ei-date', '2026-08',
                '--wos-source', 'https://example.org/wos', '--ei-source', 'https://example.org/ei'],
                text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(len(read_indexes(destination)[1]), 5)


class RebuildSafetyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.resources = self.root / 'resource'
        self.resources.mkdir()
        for path in (ROOT / 'resource').iterdir():
            if path.is_file():
                shutil.copyfile(path, self.resources / path.name)
        self.database = self.root / 'catalog.sqlite3'

    def tearDown(self):
        self.temp.cleanup()

    def test_failed_build_keeps_old_database(self):
        self.database.write_bytes(b'old database')
        next(self.resources.glob('A*.ods')).write_bytes(b'broken ods')
        with self.assertRaises(Exception):
            rebuild(self.resources, self.database)
        self.assertEqual(self.database.read_bytes(), b'old database')

    def test_changed_pdf_keeps_old_database(self):
        self.database.write_bytes(b'old database')
        next(self.resources.glob('博士*.pdf')).write_bytes(b'new rules')
        with self.assertRaisesRegex(ValueError, '規則版本不同'):
            rebuild(self.resources, self.database)
        self.assertEqual(self.database.read_bytes(), b'old database')

    def test_atomic_replace_failure_cleans_temporary_file(self):
        self.database.write_bytes(b'old database')
        with patch('ctconjou_lib.database.read_indexes', return_value=({}, [])), patch('ctconjou_lib.database.os.replace', side_effect=OSError('disk failure')):
            with self.assertRaisesRegex(OSError, 'disk failure'):
                rebuild(self.resources, self.database)
        self.assertEqual(self.database.read_bytes(), b'old database')
        self.assertEqual(list(self.root.glob('.ctconjou-*')), [])

    def test_rebuild_replaces_instead_of_appending(self):
        with patch('ctconjou_lib.database.read_indexes', return_value=({}, [])):
            rebuild(self.resources, self.database)
            with contextlib.closing(connect(self.database)) as db:
                before = db.execute('SELECT count(*) FROM venues').fetchone()[0]
            rebuild(self.resources, self.database)
            with contextlib.closing(connect(self.database)) as db:
                self.assertEqual(db.execute('SELECT count(*) FROM venues').fetchone()[0], before)

    def test_missing_and_corrupt_database_have_clear_errors(self):
        with self.assertRaisesRegex(ValueError, 'build'):
            connect(self.database)
        self.assertFalse(self.database.exists())
        self.database.write_bytes(b'broken sqlite')
        with self.assertRaisesRegex(ValueError, 'build'):
            connect(self.database)

    def test_negative_rules_with_overlapping_positive_lists(self):
        rows = [SourceRow('IEEE Access', 'journal', 'A', 'test.ods', 'Sheet1', 1),
                SourceRow('Scientific Reports', 'journal', 'A', 'test.ods', 'Sheet1', 2),
                SourceRow('Scientific Reports', 'journal', 'B', 'test.ods', 'Sheet1', 3),
                SourceRow('Expert Systems with Applications', 'journal', 'A', 'test.ods', 'Sheet1', 4),
                SourceRow('Expert Systems with Applications', 'journal', 'B', 'test.ods', 'Sheet1', 5),
                SourceRow('Journal of Internet Technology', 'journal', 'A', 'test.ods', 'Sheet1', 6)]
        with patch('ctconjou_lib.database.read_ods', side_effect=[rows, [], []]), patch('ctconjou_lib.database.read_indexes', return_value=({}, [])):
            rebuild(self.resources, self.database)
        with contextlib.closing(connect(self.database)) as db:
            def one(query):
                return next(r for r in search(db, query) if r['score'] == 0)
            self.assertIsNone(one('IEEE Access')['grade'])  # Neg-A doesn't imply Pos-B.
            self.assertEqual(one('Scientific Reports')['grade'], 'B')
            self.assertIsNone(one('Expert Systems with Applications')['grade'])
            self.assertIn('不計入畢業點數', classify(one('JIT')))


if __name__ == '__main__':
    unittest.main()
