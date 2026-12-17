"""Keep the roadmap's resume point and the CI release policy aligned with the product."""
import json
import re
import unittest
from fnmatch import fnmatchcase
from pathlib import Path

import grea
from conftest import SLOW, shard_files

ROOT = Path(__file__).resolve().parents[2]


def task_view():
    text = (ROOT / 'proposals/lifecycle-roadmap.md').read_text(encoding='utf-8')
    block = re.search(r'```manager-task-view\n(.*?)\n```', text, re.S)
    return json.loads(block[1])


def workflow_mapping(text):
    """Read the workflow's two-space mappings; step sequences are opaque."""
    workflow = {}
    parents = [workflow]
    for raw in text.splitlines():
        line = raw.lstrip()
        if not line or line.startswith(('#', '-')):
            continue
        depth = (len(raw) - len(line)) // 2
        if depth >= len(parents):
            continue
        del parents[depth + 1:]
        key, separator, value = line.partition(':')
        if not separator or key in parents[-1]:
            raise ValueError(f'Invalid workflow mapping entry: {raw}')
        value = value.strip()
        parents[-1][key] = value or {}
        if not value and key != 'steps':
            parents.append(parents[-1][key])
    return workflow


def workflow_items(value):
    if value.startswith('[') and value.endswith(']'):
        return [item.strip().strip("'\"") for item in value[1:-1].split(',') if item.strip()]
    return [value]


class RoadmapCurrentTests(unittest.TestCase):
    def test_current_version_matches_the_product(self):
        self.assertEqual(task_view()['currentVersion'], grea.__version__)

    def assert_resume_task_exists(self, view):
        task_id = view.get('activeImplementationTask') or view['lastCompletedImplementationTask']
        ids = [task['id'] for task in view.get('tasks', [])]
        self.assertEqual(ids.count(task_id), 1, task_id)

    def test_resume_task_exists_exactly_once(self):
        self.assert_resume_task_exists(task_view())

    def test_without_an_active_task_the_last_completed_task_must_exist(self):
        view = dict(task_view(), activeImplementationTask=None)
        self.assert_resume_task_exists(view)
        with self.assertRaises(AssertionError):
            self.assert_resume_task_exists(dict(view, lastCompletedImplementationTask='missing-task'))


class WorkflowCurrentTests(unittest.TestCase):
    def setUp(self):
        self.workflow = workflow_mapping((ROOT / '.github/workflows/ci.yml').read_text(encoding='utf-8'))

    def test_ci_runs_on_development_pushes_pull_requests_and_version_tags(self):
        events = self.workflow['on']
        self.assertEqual(set(events), {'push', 'pull_request'})
        self.assertEqual(events['pull_request'], {})
        push = events['push']
        self.assertEqual(set(push), {'branches', 'tags'})
        for kind, ref in (('branches', task_view()['currentBranch']), ('tags', f'v{grea.__version__}')):
            with self.subTest(kind=kind, ref=ref):
                globs = workflow_items(push[kind])
                self.assertTrue(any(fnmatchcase(ref, pattern) for pattern in globs), (ref, globs))

    def test_every_ci_job_must_pass_and_only_reads_the_repository(self):
        jobs = self.workflow['jobs']
        self.assertEqual(set(jobs), {'checks', 'source', 'source-windows', 'bundle', 'install'})
        self.assertEqual(self.workflow['permissions'], {'contents': 'read'})
        for name, job in jobs.items():
            with self.subTest(job=name):
                self.assertNotIn('continue-on-error', job)
                self.assertNotIn('permissions', job)
                self.assertNotIn('if', job)
        self.assertEqual(jobs['source']['runs-on'], 'ubuntu-24.04')
        self.assertEqual(jobs['source-windows']['runs-on'], 'windows-2025')

    def test_the_parts_of_the_suite_cover_every_test_file_once(self):
        text = (ROOT / '.github/workflows/ci.yml').read_text(encoding='utf-8')
        parts = [re.findall(r"'(\d+)/(\d+)'", row) for row in re.findall(r'shard: \[(.*)\]', text)]
        self.assertEqual(len(parts), 2)
        files = {p.relative_to(ROOT / 'tests').as_posix() for p in (ROOT / 'tests').rglob('test_*.py')}
        for rows in parts:
            count = int(rows[0][1])
            self.assertEqual(rows, [(str(i), str(count)) for i in range(1, count + 1)])
            shards = shard_files(count)
            self.assertEqual(set().union(*shards), files)
            self.assertEqual(sum(map(len, shards)), len(files))
        self.assertEqual(set(SLOW) - files, set())


if __name__ == '__main__':
    unittest.main()
