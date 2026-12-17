"""Go server profile of the rewrite scheduler, end to end with a scripted agent and the real Go gate."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from grea.development.rewrite import goserver, merge, scheduler

pytestmark = pytest.mark.skipif(shutil.which('go') is None, reason='needs the Go toolchain')
FAKE = Path(__file__).with_name('server_rewrite_fake_agent.py')


def make_project(root):
    project = root / 'Server'
    (project / 'internal/a').mkdir(parents=True)
    (project / 'internal/b').mkdir(parents=True)
    (project / 'docs').mkdir()
    (project / 'go.mod').write_text('module example.invalid/game\n\ngo 1.26.0\n')
    (project / 'internal/a/a.go').write_text('package a\n\nfunc A() int { return 1 }\n')
    (project / 'internal/a/a_test.go').write_text('package a\n\nimport "testing"\n\nfunc TestA(t *testing.T) {\n\tif A() != 1 {\n\t\tt.Fatal(A())\n\t}\n}\n')
    (project / 'internal/b/b.go').write_text('package b\n\nfunc B() int { return 2 }\n')
    (project / 'docs/ARCHITECTURE.md').write_text('# target\n')
    fw = project / 'third_party/grea-server'
    fw.mkdir(parents=True)
    (fw / 'kernel.go').write_text('package kernel\n')
    sha = hashlib.sha256((fw / 'kernel.go').read_bytes()).hexdigest()
    (project / 'grea-server.lock.json').write_text(json.dumps(dict(files=[dict(path='kernel.go', sha256=sha)])))
    spec = root / 'spec.json'
    spec.write_text(json.dumps(dict(schemaVersion=1, architecture='docs/ARCHITECTURE.md', shared=['go.sum'],
                                    phases=['core', 'feature'],
                                    items=[dict(id='C01-Alpha', phase='core', title='alpha', goal='do alpha', scope=['internal/a/']),
                                           dict(id='F01-Beta', phase='feature', title='beta', goal='do beta', scope=['internal/b/'])])))
    return project, spec


def agent(root):
    path = root / 'agent.json'
    path.write_text(json.dumps(dict(start=[sys.executable, str(FAKE)], resume=[sys.executable, str(FAKE), '--resume', '{thread}'],
                                    thread=dict(type='thread.started', field='thread_id'), usage=dict(type='turn.completed', field='usage'))))
    return str(path)


@pytest.fixture
def env(tmp_path, monkeypatch):
    project, spec = make_project(tmp_path)
    monkeypatch.setenv('FAKE_AGENT_LOG', str(tmp_path / 'agent.log'))
    monkeypatch.setenv('FAKE_AGENT_MODE', 'good')
    return tmp_path, project, spec


def plan(root, project, spec):
    return goserver.create(project, spec, root / 'run', dict(agent=agent(root), jobs=2, reworkLimit=1, timeoutMinutes=5, idleMinutes=5))


def test_items_run_phase_by_phase_merge_and_apply(env):
    root, project, spec = env
    created = plan(root, project, spec)
    assert created['status'] == 'ok' and created['totals']['items'] == dict(core=1, feature=1)
    result = scheduler.execute_all(root / 'run')
    assert result['counts'] == dict(merged=2), result
    integration = root / 'run/integration'
    assert (integration / 'internal/a/c01.go').is_file() and (integration / 'internal/b/f01.go').is_file()
    applied = merge.apply(root / 'run', project)
    assert applied['status'] == 'ok' and (project / 'internal/b/f01.go').is_file()
    calls = [json.loads(l) for l in (root / 'agent.log').read_text().splitlines()]
    assert [c['item'] for c in calls] == ['C01-Alpha', 'F01-Beta']
    from grea.development.rewrite import report
    summary = report.build(root / 'run')['summary']
    assert summary['accepted'] == 2 and summary['linesTotal'] == 0 and summary['minutesPerThousandLines'] is None


def test_out_of_scope_edit_is_reworked_in_the_same_session(env, monkeypatch):
    root, project, spec = env
    monkeypatch.setenv('FAKE_AGENT_MODE', 'outside')
    plan(root, project, spec)
    result = scheduler.execute_all(root / 'run', only=('C01-Alpha',), phase='core')
    assert result['counts'].get('merged') == 1
    calls = [json.loads(l) for l in (root / 'agent.log').read_text().splitlines()]
    assert [c['resumed'] for c in calls] == [False, True]
    assert not (root / 'run/integration/outside.txt').exists()


def test_framework_copy_edits_fail_the_item(env, monkeypatch):
    root, project, spec = env
    monkeypatch.setenv('FAKE_AGENT_MODE', 'framework')
    plan(root, project, spec)
    result = scheduler.execute_all(root / 'run', phase='core')
    assert result['counts'].get('failed') == 1
    failures = result['failed']['C01-Alpha']
    assert any('框架副本' in f for f in failures), failures


def test_plan_refuses_a_project_that_fails_the_gate(env):
    root, project, spec = env
    (project / 'internal/a/a.go').write_text('package a\n\nfunc A() int { return "x" }\n')
    with pytest.raises(Exception, match='gate'):
        plan(root, project, spec)


def test_apply_recreates_symbolic_links(env):
    root, project, spec = env
    plan(root, project, spec)
    integration = root / 'run/integration'
    (integration / 'configs').mkdir()
    os.symlink(os.path.join('..', 'internal', 'a'), integration / 'configs/a-link', target_is_directory=True)
    merge.commit(integration, 'add link')
    applied = merge.apply(root / 'run', project)
    assert applied['status'] == 'ok'
    link = project / 'configs/a-link'
    assert link.is_symlink() and os.readlink(link) == os.path.join('..', 'internal', 'a')


def test_removal_targets_must_be_gone_except_kept_paths(tmp_path):
    for name in ('old/a.go', 'cmd/keep/main.go', 'cmd/legacy/main.go', 'gone.txt'):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text('x')
    item = dict(removes=['old/', 'cmd/', 'missing/'], keeps=['cmd/keep/'])
    assert goserver.still_present(tmp_path, item) == ['old/', 'cmd/']
    (tmp_path / 'cmd/legacy/main.go').unlink()
    for f in (tmp_path / 'old').iterdir():
        f.unlink()
    assert goserver.still_present(tmp_path, item) == []


def test_only_the_removal_item_declares_removal_targets(tmp_path):
    spec = tmp_path / 'spec.json'
    spec.write_text(json.dumps(dict(schemaVersion=1, items=[
        dict(id='C01-Alpha', phase='core', title='a', goal='g', scope=['internal/a/'], removes=['old/'])])))
    with pytest.raises(Exception, match='removes'):
        goserver._spec(spec)


def test_operating_system_metadata_never_enters_the_integration_history(env):
    root, project, spec = env
    plan(root, project, spec)
    integration = root / 'run/integration'
    (integration / '.DS_Store').write_bytes(b'finder')
    (integration / 'internal' / 'Thumbs.db').parent.mkdir(exist_ok=True)
    (integration / 'internal' / 'Thumbs.db').write_bytes(b'explorer')
    status = subprocess.run(['git', 'status', '--porcelain'], cwd=integration, capture_output=True, text=True).stdout
    assert '.DS_Store' not in status and 'Thumbs.db' not in status


def test_snapshot_keeps_links_inside_the_module_and_drops_outside_ones(tmp_path):
    project = tmp_path / 'Server'
    (project / 'game-config/Mainline').mkdir(parents=True)
    (project / 'go.mod').write_text('module example.invalid/game\n\ngo 1.26.0\n')
    (project / 'game-config/Mainline/Mainline.json').write_text('{}')
    shared = project / 'configs/server/game-config'
    shared.mkdir(parents=True)
    (shared / 'OriginalMainline.json').symlink_to(Path('../../../game-config/Mainline/Mainline.json'))
    (project / 'configs/server/local').mkdir()
    (project / 'configs/server/local/game-config').symlink_to(Path('../game-config'), target_is_directory=True)
    (tmp_path / 'outside.json').write_text('{}')
    (shared / 'Outside.json').symlink_to(Path('../../../../outside.json'))
    copy = tmp_path / 'copy'
    goserver.snapshot(project, copy)
    assert (copy / 'configs/server/game-config/OriginalMainline.json').read_text() == '{}'
    assert (copy / 'configs/server/local/game-config/OriginalMainline.json').read_text() == '{}'
    assert (copy / 'configs/server/local/game-config').is_symlink()
    assert not (copy / 'configs/server/game-config/Outside.json').exists()
