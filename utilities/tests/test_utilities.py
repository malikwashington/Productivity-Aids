"""Tests for the small utilities. Nothing here calls GitHub or AWS: gh is replaced, and the Glue
template runs against stand-in awsglue and pyspark modules.

    python3 -m unittest discover -s utilities/tests
"""
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent


def module_dir(name, script=None):
    """Folder of a registered module, from the nearest registry.json above this file.

    Falls back to the sibling folder under ROOT when there is no registry or the
    name is not in it (the utilities folder copied on its own). On that fallback, if
    a script is given and its file is not there, the test is skipped: the module
    lives outside this copy of utilities/. A registered module's missing file stays
    an error. Limits, not handled: a malformed registry, or one that does not name
    the module, counts as no registry; a copy of utilities/ that lacks one of its
    own modules skips that module's tests.
    """
    for parent in Path(__file__).resolve().parents:
        reg = parent / 'registry.json'
        if reg.is_file():
            try:
                entry = json.loads(reg.read_text(encoding='utf-8'))['modules'][name]
                return parent / entry['path']
            except (OSError, ValueError, KeyError, TypeError):
                break
    if script is not None and not (ROOT / name / script).is_file():
        raise unittest.SkipTest(f'{name} is not in this copy of utilities/')
    return ROOT / name


def load(rel, name):
    folder, _, script = rel.partition('/')
    spec = importlib.util.spec_from_file_location(name, module_dir(folder, script) / script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_main(module, argv):
    """(exit code, stdout, stderr) of module.main() with these arguments."""
    out, err = io.StringIO(), io.StringIO()
    code = 0
    with mock.patch.object(sys, 'argv', ['prog', *argv]), redirect_stdout(out), redirect_stderr(err):
        try:
            rv = module.main()
            code = rv if isinstance(rv, int) else 0
        except SystemExit as exc:
            code = exc.code
    return code, out.getvalue(), err.getvalue()


class CreateGithubIssuesTest(unittest.TestCase):
    def setUp(self):
        self.mod = load('github-issues/create_github_issues.py', 'create_github_issues')
        self.tmp = tempfile.TemporaryDirectory()
        self.csv = Path(self.tmp.name, 'tasks.csv')
        self.csv.write_text('id,title,labels,body\nT1,first,bug,b1\nT2,second,,b2\n', encoding='utf-8')

    def tearDown(self):
        self.tmp.cleanup()

    def test_apply_skips_issues_that_already_exist(self):
        calls = []

        def fake_run(cmd, **kwargs):
            calls.append(cmd)
            stdout = json.dumps([{'title': 'T1: first'}]) if cmd[1:3] == ['issue', 'list'] else ''
            return subprocess.CompletedProcess(cmd, 0, stdout=stdout)

        with mock.patch.object(self.mod.subprocess, 'run', side_effect=fake_run):
            code, out, _ = run_main(self.mod, [str(self.csv), 'o/r', '--apply'])
        created = [c for c in calls if c[1:3] == ['issue', 'create']]
        self.assertEqual(code, 0)
        self.assertEqual([c[c.index('--title') + 1] for c in created], ['T2: second'])
        self.assertIn('T1 already exists', out)

    def test_preview_makes_no_calls(self):
        with mock.patch.object(self.mod.subprocess, 'run', side_effect=AssertionError('called gh')):
            code, out, _ = run_main(self.mod, [str(self.csv), 'o/r'])
        self.assertEqual(code, 0)
        self.assertIn('T2: second', out)


class CheckBodyLinksTest(unittest.TestCase):
    def setUp(self):
        self.mod = load('markdown-checks/check-body-links.py', 'check_body_links')
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def check(self, text):
        Path(self.dir, 'doc.md').write_text(text, encoding='utf-8')
        self.mod._LISTDIR_CACHE.clear()
        return run_main(self.mod, [str(self.dir)])

    def test_a_broken_image_in_the_same_directory_is_reported(self):
        code, _, err = self.check('![shot](missing.png)\n')
        self.assertEqual(code, 1)
        self.assertIn('missing.png', err)

    def test_an_existing_image_passes(self):
        Path(self.dir, 'there.png').write_bytes(b'')
        self.assertEqual(self.check('![shot](there.png)\n')[0], 0)

    def test_links_inside_fenced_code_are_not_checked(self):
        code, _, err = self.check('text\n```\n[x](missing.md) `../nope.md`\n```\n~~~\n[y](gone.png)\n~~~\n')
        self.assertEqual(code, 0, err)

    def test_a_link_after_the_fence_is_still_checked(self):
        self.assertEqual(self.check('```\ncode\n```\n[x](missing.md)\n')[0], 1)

    def test_url_schemes_and_encoded_spaces(self):
        Path(self.dir, 'a b').mkdir()
        Path(self.dir, 'a b', 'R.md').write_text('', encoding='utf-8')
        code, _, err = self.check('[t](tel:123) [m](mailto:x@y) [r](a%20b/R.md)\n')
        self.assertEqual(code, 0, err)


class ReadTabularTest(unittest.TestCase):
    def setUp(self):
        self.mod = load('read-tabular/read-tabular.py', 'read_tabular')

    def test_windows_1252_is_not_read_as_control_characters(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, 'w.csv')
            path.write_bytes('name,note\nA,“quoted” – €5\n'.encode('cp1252'))
            code, out, err = run_main(self.mod, [str(path), '--min-bytes', '1000000'])
        self.assertEqual(code, 0, err)
        self.assertIn('“quoted” – €5', out)
        self.assertFalse(any(0x80 <= ord(c) <= 0x9f for c in out))
        self.assertIn('cp1252', err)

    def test_utf8_needs_no_note(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, 'u.csv')
            path.write_text('name\n€\n', encoding='utf-8')
            code, out, err = run_main(self.mod, [str(path), '--min-bytes', '1000000'])
        self.assertEqual(code, 0)
        self.assertNotIn('encoding', err)


class MdtableTest(unittest.TestCase):
    def test_bad_widths_raise_even_under_python_O(self):
        proc = subprocess.run(
            [sys.executable, '-O', '-c',
             'import sys; sys.path.insert(0, sys.argv[1]); from mdtable import table\n'
             'try:\n table(["a"], [], [90])\nexcept ValueError:\n sys.exit(0)\nsys.exit(1)',
             str(ROOT / 'mdtable')], capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_a_header_wider_than_80_raises(self):
        sys.path.insert(0, str(ROOT / 'mdtable'))
        from mdtable import table
        with self.assertRaises(ValueError):
            table(['x' * 90], [], [10])


class GenDocsTest(unittest.TestCase):
    def test_an_empty_jobs_list_is_a_clear_error(self):
        mod = load('glue-job-scaffold/gen_docs.py', 'gen_docs')
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp, 'config.json')
            cfg.write_text(json.dumps({'jobs': []}), encoding='utf-8')
            code, _, _ = run_main(mod, [str(cfg)])
        self.assertIsInstance(code, str)
        self.assertIn('no jobs', code)

    def test_run_through_a_symlink_finds_the_mdtable_beside_the_link(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shared = root / 'shared' / 'gen_docs.py'
            link = root / 'project' / 'glue-job-scaffold' / 'gen_docs.py'
            table = root / 'project' / 'mdtable' / 'mdtable.py'
            for path in (shared, link, table):
                path.parent.mkdir(parents=True)
            shared.write_bytes((module_dir('glue-job-scaffold', 'gen_docs.py') / 'gen_docs.py').read_bytes())
            table.write_bytes((ROOT / 'mdtable' / 'mdtable.py').read_bytes())
            link.symlink_to(shared)
            result = subprocess.run([sys.executable, '-B', str(link)],
                                    capture_output=True, text=True, timeout=60)
        self.assertIn('gen_docs.py config.json', result.stderr + result.stdout)
        self.assertNotIn('ModuleNotFoundError', result.stderr)


def _stub_glue_modules():
    """Stand-ins for awsglue and pyspark, enough to import job_template."""
    names = ['awsglue', 'awsglue.context', 'awsglue.dynamicframe', 'awsglue.utils', 'pyspark',
             'pyspark.context', 'pyspark.sql', 'pyspark.sql.functions', 'pyspark.sql.types']
    mods = {n: types.ModuleType(n) for n in names}
    mods['awsglue.context'].GlueContext = mock.MagicMock()
    mods['awsglue.dynamicframe'].DynamicFrame = mock.MagicMock()
    mods['awsglue.utils'].getResolvedOptions = mock.MagicMock()
    mods['pyspark.context'].SparkContext = mock.MagicMock()
    mods['pyspark.sql'].Window = mock.MagicMock()
    for f in ('col', 'current_timestamp', 'lit', 'row_number'):
        setattr(mods['pyspark.sql.functions'], f, mock.MagicMock())
    mods['pyspark.sql.types'].LongType = mock.MagicMock()
    return mods


class JobTemplateTest(unittest.TestCase):
    def setUp(self):
        with mock.patch.dict(sys.modules, _stub_glue_modules()):
            self.mod = load('glue-job-scaffold/job_template.py', 'job_template')
        self.job = self.mod.transform()
        self.job.src_dbt_name, self.job.dbt_name = 's.src', 's.dst'
        self.job.conn = self.job.temp_dir = self.job.iam_role = 'x'
        self.mod.logger.disabled = True

    def test_rows_are_counted_before_the_write_not_after(self):
        events = []
        df = mock.MagicMock()
        df.cache.return_value = df
        df.count.side_effect = lambda: events.append('count') or 7
        self.job.read_query = mock.MagicMock(return_value=df)
        self.job.assign_surrogate_key = lambda d, k: d
        self.job.add_audit_columns = lambda d: d
        self.job.write_table = lambda d, q: events.append('write')
        with redirect_stdout(io.StringIO()):
            self.job.main_ingestion()
        self.assertEqual(events[-1], 'write', events)
        df.cache.assert_called()

    def test_a_failure_is_not_printed_inside_the_methods(self):
        self.mod.glueContext.create_dynamic_frame.from_options.side_effect = RuntimeError('boom')
        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(RuntimeError):
            self.job.main_ingestion()
        self.assertNotIn('Traceback', out.getvalue())

    def test_an_empty_preaction_is_refused_without_assert(self):
        with self.assertRaises(ValueError):
            self.job.write_table(mock.MagicMock(), '  ')


class SwatchTest(unittest.TestCase):
    """Drives swatch.sh's key handling and rendering by sourcing it in bash."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.file = Path(self.tmp.name, 'f.txt')
        self.file.write_text(''.join(f'line{i}\n' for i in range(1, 11)), encoding='utf-8')

    def tearDown(self):
        self.tmp.cleanup()

    def bash(self, body):
        script = (f'source "{ROOT / "swatch" / "swatch.sh"}"\n'
                  f'clear() {{ :; }}\nFILE="{self.file}"; INTERVAL=1; BODY_ROWS=3\n{body}')
        proc = subprocess.run(['bash', '-c', script], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout

    def keys(self, *keys):
        calls = ''.join(f"handle_key {k}\n" for k in keys)
        return int(self.bash(calls + 'echo "$TOP"').strip().splitlines()[-1])

    def test_the_first_lines_of_the_file_are_shown(self):
        out = self.bash('render')
        self.assertIn('line1\nline2\nline3', out)

    def test_a_count_applies_to_one_motion_only(self):
        self.assertEqual(self.keys('3', 'j', 'j'), 5)

    def test_the_down_arrow_takes_a_count(self):
        self.assertEqual(self.keys('2', "$'\\x1b' '[B'"), 3)

    def test_up_stops_at_the_first_line(self):
        self.assertEqual(self.keys('j', '9', 'k'), 1)

    def test_G_and_j_stop_at_the_last_page(self):
        self.assertEqual(self.keys('G'), 8)
        self.assertEqual(self.keys('5', '0', 'j'), 8)

    def test_q_quits(self):
        self.bash('handle_key q && exit 1; exit 0')

    def test_the_help_names_q(self):
        self.assertIn('q quits', self.bash('render'))


class StandaloneCopyTest(unittest.TestCase):
    """The suite, run from a copy of utilities/ taken on its own."""

    GUARD = 'UTILITIES_STANDALONE_COPY'

    def setUp(self):
        if os.environ.get(self.GUARD):
            self.skipTest('inner run of the standalone copy')

    def _run_copy(self, tmp, change=None):
        """Copy utilities/ into tmp, apply change(copy), run the copy's suite."""
        copy = Path(tmp) / 'utilities'
        shutil.copytree(ROOT, copy, ignore=shutil.ignore_patterns('__pycache__'))
        if change:
            change(copy)
        tests = str(copy / 'tests')
        return subprocess.run(
            [sys.executable, '-B', '-m', 'unittest', 'discover', '-v', '-s', tests, '-t', tests],
            cwd=tmp, env={**os.environ, self.GUARD: '1'},
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            universal_newlines=True, timeout=300)

    def _assert_clean(self, result):
        out = result.stdout
        self.assertEqual(result.returncode, 0, out)
        bad = [ln for ln in out.splitlines()
               if ln.startswith(('ERROR:', 'FAIL:')) or ln.endswith(('... ERROR', '... FAIL'))]
        self.assertEqual(bad, [], out)
        self.assertRegex(out, r'(?m)^OK')

    def _assert_skipped_for(self, result, module):
        self.assertIn(f'{module} is not in this copy of utilities/', result.stdout)

    def _without(self, module):
        def remove(copy):
            shutil.rmtree(copy / module, ignore_errors=True)
        return remove

    def test_a_copy_lacking_a_module_folder_skips_its_tests(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self._run_copy(tmp, self._without('markdown-checks'))
        self._assert_clean(result)
        self._assert_skipped_for(result, 'markdown-checks')

    def test_a_leftover_folder_holding_only_a_pyc_does_not_count_as_the_module(self):
        def leave_a_pyc(copy):
            folder = copy / 'markdown-checks'
            shutil.rmtree(folder, ignore_errors=True)
            cache = folder / '__pycache__'
            cache.mkdir(parents=True, exist_ok=True)
            (cache / 'x.pyc').write_bytes(b'\0')
        with tempfile.TemporaryDirectory() as tmp:
            result = self._run_copy(tmp, leave_a_pyc)
        self._assert_clean(result)
        self._assert_skipped_for(result, 'markdown-checks')

    def test_a_copy_lacking_glue_job_scaffold_skips_its_tests(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self._run_copy(tmp, self._without('glue-job-scaffold'))
        self._assert_clean(result)
        self._assert_skipped_for(result, 'glue-job-scaffold')

    def test_an_unchanged_copy_runs_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self._run_copy(tmp)
        self._assert_clean(result)


if __name__ == '__main__':
    unittest.main()
