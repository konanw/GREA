"""Play Mode probe: helper ownership, the command-file protocol, scenario adapter, local server and comparison.

A fake Editor (a Python script speaking the same numbered command/response files) stands in for Unity, so the run
path is exercised end to end without an Editor; the Unity side is checked against real projects separately.
"""
import hashlib
import json
import stat
import sys
import textwrap
from pathlib import Path

import pytest

from path_support import python_fixture_call
from PIL import Image

from grea.development import play_probe as pp

FAKE_EDITOR = textwrap.dedent('''
    import json, os, sys, time
    from pathlib import Path
    stage = Path(os.environ["GREA_DEVELOPMENT_PLAY_PROBE"])
    view = tuple(int(v) for v in os.environ.get("GREA_DEVELOPMENT_PLAY_VIEWPORT", "750x1334").split("x"))
    storage = Path(os.environ["FAKE_STORAGE"])
    storage.mkdir(parents=True, exist_ok=True)
    visits = storage / "visits"
    count = int(visits.read_text()) + 1 if visits.exists() else 1
    visits.write_text(str(count))
    route = os.environ.get("GREA_DEVELOPMENT_PLAY_ROUTE")
    clicked = False
    n = 1
    def node(path):
        if path == "Root/Button":
            return dict(path=path, exists=True, active=True, rect=[100, 100, 200, 200], x=150, y=150, topHit=True, interactable=True)
        if path == "Root/Label":
            return dict(path=path, exists=True, active=True, text="after" if clicked else "before")
        return dict(path=path, exists=False)
    while True:
        command = stage / "commands" / f"{n:06d}.json"
        if not command.exists():
            time.sleep(.01); continue
        c = json.loads(command.read_text())
        body = dict(contract="grea-development-play-probe/1", id=n, status="ok", frame=n, time=0, errors=0, exceptions=0)
        if c["op"] == "hello":
            body.update(screen=list(view), route="http=1 socket=1" if route else "off", visits=count)
        elif c["op"] == "observe":
            body["targets"] = [node(p) for p in c["targets"]]
        elif c["op"] == "pointer":
            steps = c["steps"]
            if any(s["pressed"] for s in steps) and steps[-1]["pressed"] is False and abs(steps[-1]["x"] - 150) < 1:
                clicked = True
            body.update(appliedStates=len(steps), routedModules=1)
        elif c["op"] == "snapshot":
            from PIL import Image
            Image.new("RGB", view, (40, 80, 120) if clicked else (10, 10, 10)).save(stage / (c["name"] + ".png"))
            nodes = [dict(p="Root", r=[0, 0, view[0], view[1]]), dict(p="Root/Label", r=[10, 10, 90, 30], t="after" if clicked else "before")]
            (stage / (c["name"] + ".json")).write_text(json.dumps(dict(contract="grea-development-play-probe/1", name=c["name"], screen=list(view), errors=0, exceptions=0, nodes=nodes)))
            body.update(image=c["name"] + ".png", imageSize=list(view), snapshot=c["name"] + ".json")
        path = stage / "responses" / f"{n:06d}.json"
        path.with_suffix(".tmp").write_text(json.dumps(body))
        path.with_suffix(".tmp").replace(path)
        n += 1
        if c["op"] == "quit":
            sys.exit(0)
''')

FAKE_SERVER = textwrap.dedent('''
    import json, sys
    from pathlib import Path
    args = sys.argv[1:]
    assert args[0] == "companion" and "-watch-stdin" in args
    data = Path(args[args.index("-data") + 1]); data.mkdir(parents=True, exist_ok=True)
    (data / "companion.credential").write_text("x" * 40)
    print("GREA_SERVER_READY " + json.dumps(dict(url="http://127.0.0.1:45678", credentialFile=str(data / "companion.credential"), configVersion="test")), flush=True)
    sys.stdin.read()
''')


def executable(path, body):
    path.write_text('#!' + sys.executable + '\n' + body)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def project(tmp_path, company='Acme', product='Demo'):
    root = tmp_path / 'Project'
    (root / 'ProjectSettings').mkdir(parents=True)
    (root / 'Assets').mkdir()
    (root / 'ProjectSettings/ProjectSettings.asset').write_text(f'PlayerSettings:\n  companyName: {company}\n  productName: {product}\n')
    return root


def test_helper_install_is_idempotent_and_refuses_a_foreign_folder(tmp_path):
    root = project(tmp_path)
    assert pp.install(root)['status'] == 'installed'
    assert pp.install(root)['status'] == 'current'
    helper = root / pp.ROOT
    asmdef = json.loads((helper / 'Runtime/GreaDevelopment.PlayProbe.asmdef').read_text())
    # The runtime half compiles only inside the Editor: it never reaches a Player build.
    assert asmdef['defineConstraints'] == ['UNITY_EDITOR']
    (helper / 'Editor/GreaDevelopmentPlayProbe.cs').write_text('// edited')
    with pytest.raises(Exception):
        pp.install(root)
    with pytest.raises(Exception):
        pp.remove(root)
    assert pp.remove(root, force=True)['status'] == 'removed' and not helper.exists()


def test_route_spec_is_closed(tmp_path):
    good = dict(header='X-Credential', httpPaths=['/login'], socketPaths=['/agent'])
    path = tmp_path / 'route.json'
    path.write_text(json.dumps(good))
    assert pp.read_route(path) == good
    # The base URL and credential come from the server's ready line, never from the project.
    for bad in (dict(good, baseUrl='http://x'), dict(httpPaths=['/a']), dict(good, socketPaths=[''])):
        path.write_text(json.dumps(bad))
        with pytest.raises(Exception):
            pp.read_route(path)


def test_conditions_and_targets_name_hierarchy_paths():
    doc = {'steps': [dict(id='a', action='wait', condition='text:Root/Label', equals='x', timeoutSeconds=1),
                     dict(id='b', action='click', target='Root/Button', timeoutSeconds=1)]}
    assert pp.scenario_paths(doc) == ['Root/Label', 'Root/Button']
    with pytest.raises(ValueError):
        pp.scenario_paths({'steps': [dict(id='a', action='wait', condition='Root/Label', equals=1, timeoutSeconds=1)]})


def scenario(tmp_path, name, steps):
    doc = dict(schemaVersion=1, id=name, steps=steps)
    path = tmp_path / (name + '.json')
    path.write_text(json.dumps(doc))
    return str(path), hashlib.sha256(path.read_bytes()).hexdigest()


def test_run_restarts_editor_and_server_over_one_isolated_save(tmp_path, monkeypatch):
    root = project(tmp_path)
    base = tmp_path / 'Support'
    found = base / 'Acme/Demo'
    found.mkdir(parents=True)
    (found / 'mine.txt').write_text('user data')
    editor = executable(tmp_path / 'Unity', FAKE_EDITOR)
    server = executable(tmp_path / 'server', FAKE_SERVER)
    monkeypatch.setattr(pp.subprocess, 'Popen', python_fixture_call(pp.subprocess.Popen, editor, server))
    (tmp_path / 'bundle').mkdir()
    route = tmp_path / 'route.json'
    route.write_text(json.dumps(dict(header='X-Credential', httpPaths=['/login/authuser'], socketPaths=['/agent'])))
    monkeypatch.setenv('GREA_STORAGE_BASE', str(base))
    # The fake Editor keeps its "save" in the isolated folder, as a game writes persistentDataPath.
    monkeypatch.setenv('FAKE_STORAGE', str(found))
    monkeypatch.setattr('grea.development.unity.editor_path', lambda path: Path(path))
    first = scenario(tmp_path, 'first', [
        dict(id='ready', action='wait', condition='text:Root/Label', equals='before', timeoutSeconds=10),
        dict(id='tap', action='click', target='Root/Button', timeoutSeconds=10),
        dict(id='done', action='wait', condition='text:Root/Label', equals='after', timeoutSeconds=10),
        dict(id='shot', action='capture', timeoutSeconds=10)])
    second = scenario(tmp_path, 'second', [dict(id='shot', action='capture', timeoutSeconds=10)])
    result = pp.run(root, [first, second], tmp_path / 'out', editor, server=(server, tmp_path / 'bundle'), route=route)
    assert result['status'] == 'passed', json.loads((tmp_path / 'out/play-run.json').read_text())
    report = json.loads((tmp_path / 'out/play-run.json').read_text())
    # Each scenario is a fresh Editor and server on the same save: the second saw the first's visit.
    assert [e['hello']['visits'] for e in report['scenarios']] == [1, 2]
    assert all(e['hello']['route'] == 'http=1 socket=1' and e['serverExit'] == 0 for e in report['scenarios'])
    written = json.loads((tmp_path / 'out/01-first/route.json').read_text())
    assert written['baseUrl'] == 'http://127.0.0.1:45678' and written['header'] == 'X-Credential'
    # The run's save is kept as evidence and the user's own folder is put back untouched.
    assert (tmp_path / 'out/storage-after/visits').read_text() == '2'
    assert (found / 'mine.txt').read_text() == 'user data' and not (found / 'visits').exists()
    assert (tmp_path / 'out/01-first/scenario/shot.json').exists()


def snapshot(directory, name, text, color):
    directory.mkdir(parents=True, exist_ok=True)
    nodes = [dict(p='Root', r=[0, 0, 100, 100]), dict(p='Root/Label', r=[10, 10, 50, 20], t=text),
             dict(p='Root/Hidden', r=[10, 10, 50, 20], t='x', a=0)]
    (directory / (name + '.json')).write_text(json.dumps(dict(contract=pp.CONTRACT, name=name, screen=[100, 100], nodes=nodes)))
    Image.new('RGB', (100, 100), color).save(directory / (name + '.png'))


def test_compare_reports_visible_text_and_pixel_changes(tmp_path):
    snapshot(tmp_path / 'a/01-x/scenario', 'shot', 'hello', (0, 0, 0))
    snapshot(tmp_path / 'b/01-x/scenario', 'shot', 'hello', (0, 0, 0))
    assert pp.compare(tmp_path / 'a', tmp_path / 'b', tmp_path / 'same')['status'] == 'same'
    snapshot(tmp_path / 'c/01-x/scenario', 'shot', 'changed', (255, 255, 255))
    result = pp.compare(tmp_path / 'a', tmp_path / 'c', tmp_path / 'diff')
    assert result['status'] == 'different'
    row = result['snapshots'][0]
    assert row['text'] == 1 and row['image'] == 1.0
    report = json.loads((tmp_path / 'diff/play-compare.json').read_text())
    # A transparent node is not visible, so its text never counts.
    assert report['snapshots'][0]['textBag'] == {'changed': 1, 'hello': -1}


def test_compare_does_not_call_unseen_snapshots_the_same(tmp_path):
    snapshot(tmp_path / 'a/01-x/scenario', 'shot', 'hello', (0, 0, 0))
    for name in ('shot', 'extra'):
        snapshot(tmp_path / 'b/01-x/scenario', name, 'hello', (0, 0, 0))
    result = pp.compare(tmp_path / 'a', tmp_path / 'b', tmp_path / 'more')
    assert result['status'] == 'different' and result['onlyInAfter'] == ['01-x/scenario/extra.json']
    (tmp_path / 'empty').mkdir()
    assert pp.compare(tmp_path / 'empty', tmp_path / 'b', tmp_path / 'none')['status'] == 'not_checked'


def test_compare_can_leave_out_nodes_that_change_every_run(tmp_path):
    snapshot(tmp_path / 'a/01-x/scenario', 'shot', 'hello', (0, 0, 0))
    snapshot(tmp_path / 'b/01-x/scenario', 'shot', 'other', (0, 0, 0))
    assert pp.compare(tmp_path / 'a', tmp_path / 'b', tmp_path / 'c', ignore=[r'/Label$'])['status'] == 'same'


def _storage_project(tmp_path, monkeypatch):
    project = tmp_path / 'project'
    (project / 'ProjectSettings').mkdir(parents=True)
    (project / 'ProjectSettings/ProjectSettings.asset').write_text('  companyName: Co\n  productName: Game\n')
    monkeypatch.setenv('GREA_STORAGE_BASE', str(tmp_path / 'support'))
    return project, pp.storage_dir(project)


def test_isolated_storage_takes_over_a_lock_left_by_a_killed_run(tmp_path, monkeypatch):
    project, storage = _storage_project(tmp_path, monkeypatch)
    storage.mkdir(parents=True)
    (storage / 'save').write_text('original')
    killed = tmp_path / 'killed'
    killed.mkdir()
    # A run that set the folder aside, saved something and was killed before restoring it.
    storage.rename(killed / 'storage-found')
    storage.mkdir()
    (storage / 'save').write_text('from killed run')
    lock = pp.Path(str(storage) + '.grea-lock')
    lock.mkdir()
    (lock / 'owner.json').write_text(json.dumps(dict(pid=2 ** 22 + 12345, out=str(killed), found=True)))
    with pp.isolated_storage(project, tmp_path / 'next') as record:
        assert record['found'] and not storage.exists()
    assert (storage / 'save').read_text() == 'original'
    assert (killed / 'storage-interrupted/save').read_text() == 'from killed run'
    assert not lock.exists()


def test_isolated_storage_refuses_a_live_owner_and_an_unknown_lock(tmp_path, monkeypatch):
    project, storage = _storage_project(tmp_path, monkeypatch)
    lock = pp.Path(str(storage) + '.grea-lock')
    lock.mkdir(parents=True)
    with pytest.raises(Exception, match='STORAGE_LOCKED'):
        with pp.isolated_storage(project, tmp_path / 'a'):
            pass
    (lock / 'owner.json').write_text(json.dumps(dict(pid=pp.os.getpid(), out=str(tmp_path / 'other'))))
    with pytest.raises(Exception, match='STORAGE_LOCKED'):
        with pp.isolated_storage(project, tmp_path / 'b'):
            pass
    assert lock.exists()


def test_isolated_storage_clears_what_a_killed_run_left_when_there_was_no_folder_before(tmp_path, monkeypatch):
    project, storage = _storage_project(tmp_path, monkeypatch)
    storage.mkdir(parents=True)
    (storage / 'save').write_text('from killed run')
    killed = tmp_path / 'killed'
    lock = pp.Path(str(storage) + '.grea-lock')
    lock.mkdir()
    (lock / 'owner.json').write_text(json.dumps(dict(pid=2 ** 22 + 12345, out=str(killed), found=False)))
    with pp.isolated_storage(project, tmp_path / 'next') as record:
        assert not record['found']
    assert (killed / 'storage-interrupted/save').read_text() == 'from killed run'


FAKE_PLAYER = textwrap.dedent('''
    import json, os, sys, time
    from pathlib import Path
    stage = Path(os.environ["GREA_DEVELOPMENT_PLAY_PROBE"])
    args = sys.argv[1:]
    view = [int(args[args.index("-screen-width") + 1]), int(args[args.index("-screen-height") + 1])]
    home = os.environ.get("CFFIXED_USER_HOME") or os.environ["FAKE_USER_HOME"]
    data = Path(home) / "Library/Application Support/Acme/Demo"
    data.mkdir(parents=True, exist_ok=True)
    (data / "footprint.bytes").write_text(os.environ.get("GAME_SAVES", ""))
    n = 1
    while True:
        command = stage / "commands" / f"{n:06d}.json"
        if not command.exists():
            time.sleep(.01); continue
        c = json.loads(command.read_text())
        body = dict(status="ok")
        if c["op"] == "hello":
            body.update(batchMode="-batchmode" in args, graphics="Metal", screen=view, persistentDataPath=str(data))
        path = stage / "responses" / f"{n:06d}.json"
        path.with_suffix(".tmp").write_text(json.dumps(body))
        path.with_suffix(".tmp").replace(path)
        n += 1
        if c["op"] == "quit":
            sys.exit(0)
''')


def player_app(tmp_path, background=True):
    import plistlib
    app = tmp_path / 'Demo.app'
    (app / 'Contents/MacOS').mkdir(parents=True)
    info = dict(CFBundleExecutable='Demo')
    if background:
        info['LSBackgroundOnly'] = True
    (app / 'Contents/Info.plist').write_bytes(plistlib.dumps(info))
    executable(app / 'Contents/MacOS/Demo', FAKE_PLAYER)
    return app


def test_player_session_keeps_unity_data_in_its_own_home(tmp_path, monkeypatch):
    user = tmp_path / 'user'
    monkeypatch.setenv('FAKE_USER_HOME', str(user))
    home = tmp_path / 'run/home'
    app = player_app(tmp_path)
    player = app / 'Contents/MacOS/Demo'
    monkeypatch.setattr(pp.subprocess, 'Popen', python_fixture_call(pp.subprocess.Popen, player))
    session = pp.PlayerSession(app, tmp_path / 'run/probe', home=home, env=dict(GAME_SAVES='saves'))
    try:
        hello = session.start(timeout=20)
    finally:
        assert session.close() == 0
    # Unity's persistent data and caches go under the run's home; the user's Library is never touched.
    assert Path(hello['persistentDataPath']).is_relative_to(home)
    assert (home / 'Library/Application Support/Acme/Demo/footprint.bytes').read_text() == 'saves'
    assert not user.exists()


def test_player_session_refuses_a_player_that_would_take_the_foreground(tmp_path):
    session = pp.PlayerSession(player_app(tmp_path, background=False), tmp_path / 'run/probe')
    with pytest.raises(Exception, match='LSBackgroundOnly'):
        session.start(timeout=5)
    assert session.proc is None


# ---- uGUI text input ---------------------------------------------------------------------------------------------

FAKE_TEXT_PLAYER = textwrap.dedent('''
    import hashlib, json, os, sys, time
    from pathlib import Path
    stage = Path(os.environ["GREA_DEVELOPMENT_PLAY_PROBE"])
    FIELD, ENTITY = "Canvas/Rename/Input", "00000000000000a7"
    state = dict(selected=False, focused=False, value="", endEdits=[])
    log = []
    n = 1
    while True:
        command = stage / "commands" / f"{n:06d}.json"
        if not command.exists():
            time.sleep(.01); continue
        c = json.loads(command.read_text(encoding="utf-8"))
        log.append(c)
        body = dict(contract="grea-development-play-probe/1", id=n, status="ok", frame=n, time=0, errors=0, exceptions=0)
        op = c["op"]
        if op == "hello":
            body.update(screen=[750, 1334])
        elif op == "pointer":
            state.update(selected=True, focused=True)
            body.update(appliedStates=len(c["steps"]), routedModules=1)
        elif op == "ui-text-field":
            if c["name"] == FIELD:
                body["field"] = dict(path=FIELD, exists=True, inputField=True, tmpInputField=False, selected=state["selected"],
                                     adapter=True, entityId=ENTITY, focused=state["focused"], interactable=True,
                                     readOnly=False, password=False, characterLimit=12, contentType="Standard")
            elif c["name"] == "Canvas/Search":
                body["field"] = dict(path=c["name"], exists=True, inputField=False, tmpInputField=True, selected=False, adapter=True)
            else:
                body["field"] = dict(path=c["name"], exists=False)
        elif op == "ui-text":
            request = c["uiText"]
            texts = [a["text"] for a in request["actions"] if a["operation"] == "text"]
            digest = hashlib.sha256(chr(0).join(texts).encode()).hexdigest()
            receipt = dict(schemaVersion=1, contract="grea-development-legacy-ui-text-receipt/1", backend="unity-ugui-key-event/1",
                           status="processed", errorCode="", processedEventCount=0, requestTextSha256=digest, fieldEntityId=ENTITY)
            if request["expectedEntityId"] != ENTITY:
                receipt.update(status="blocked", errorCode="ENTITY_IDENTITY_MISMATCH")
            elif not state["focused"]:
                receipt.update(status="blocked", errorCode="FIELD_NOT_FOCUSED")
            else:
                for action in request["actions"]:
                    receipt["processedEventCount"] += len(action["text"]) if action["operation"] == "text" else 1
                    if action["operation"] == "text":
                        state["value"] = (state["value"] + action["text"])[:12]
                    elif action["operation"] == "select-all":
                        state["all"] = True
                    else:
                        state["value"] = "" if state.pop("all", False) else state["value"][:-1]
            body.update(inputBackend="unity-ugui-key-event/1", targetRoute="UnityEngine.UI.InputField.ProcessEvent", uiTextReceipt=receipt)
        elif op == "ui-text-end":
            ok = c.get("entityId") == ENTITY and state["focused"]
            if ok:
                state["endEdits"].append(state["value"])
                state.update(selected=False, focused=False)
            body["endEdit"] = dict(status="ended" if ok else "blocked", errorCode="" if ok else "FIELD_NOT_FOCUSED",
                                   fieldEntityId=ENTITY, focused=state["focused"], selected=state["selected"])
        elif op == "observe":
            body["targets"] = [dict(path=p, exists=True, active=True, x=375, y=600, topHit=True, interactable=True,
                                    text=state["value"]) for p in c["targets"]]
        path = stage / "responses" / f"{n:06d}.json"
        path.with_suffix(".tmp").write_text(json.dumps(body))
        path.with_suffix(".tmp").replace(path)
        n += 1
        if op == "quit":
            (stage / "log.json").write_text(json.dumps(dict(log=log, endEdits=state["endEdits"]), ensure_ascii=False), encoding="utf-8")
            sys.exit(0)
''')

FIELD = 'Canvas/Rename/Input'


@pytest.fixture
def text_session(tmp_path, monkeypatch):
    player = executable(tmp_path / 'Player', FAKE_TEXT_PLAYER)
    monkeypatch.setattr(pp.subprocess, 'Popen', python_fixture_call(pp.subprocess.Popen, player))
    session = pp.Session(player, tmp_path, tmp_path / 'probe')
    session.start(timeout=20)
    yield session
    session.close()


def probe_log(tmp_path):
    return json.loads((tmp_path / 'probe/log.json').read_text(encoding='utf-8'))


def test_ui_text_binds_the_field_identity_and_returns_a_redacted_receipt(text_session, tmp_path):
    # Before a click focuses the field the Player blocks the events and says why.
    early = text_session.ui_text(FIELD, [{'operation': 'text', 'text': 'x'}])
    assert early['status'] == 'blocked' and early['errorCode'] == 'FIELD_NOT_FOCUSED' and early['processedEventCount'] == 0
    adapter = pp.Adapter(text_session, {'steps': []}, tmp_path / 'evidence')
    adapter.click(FIELD, pp.time.monotonic() + 10)
    assert text_session.ui_text_field(FIELD)['focused'] is True
    receipt = text_session.ui_text(FIELD, [{'operation': 'select-all'}, {'operation': 'backspace'},
                                           {'operation': 'text', 'text': '厨师 Cook'}])
    assert receipt['status'] == 'processed' and receipt['errorCode'] == ''
    assert receipt['processedEventCount'] == 2 + len('厨师 Cook')
    assert receipt['fieldEntityId'] == '00000000000000a7' and receipt['backend'] == 'unity-ugui-key-event/1'
    assert receipt['requestTextSha256'] == hashlib.sha256('厨师 Cook'.encode()).hexdigest()
    assert '厨师' not in json.dumps(receipt, ensure_ascii=False)
    ended = text_session.ui_text_end(FIELD)
    assert ended['status'] == 'ended' and ended['focused'] is False
    # Ending again is refused: the field is no longer focused.
    assert text_session.ui_text_end(FIELD)['errorCode'] == 'FIELD_NOT_FOCUSED'
    text_session.close()
    log = probe_log(tmp_path)
    assert log['endEdits'] == ['厨师 Cook']
    sent = [c for c in log['log'] if c['op'] == 'ui-text']
    # The request is the closed legacy-ui-text contract, bound to the identity the Player reported.
    assert sent[-1]['name'] == FIELD and sent[-1]['uiText']['contract'] == 'grea-development-legacy-ui-text-input/1'
    assert sent[-1]['uiText']['expectedEntityId'] == '00000000000000a7'


def test_ui_text_refuses_unsupported_fields_and_requests_before_sending(text_session, tmp_path):
    from grea.kernel.errors import DevelopmentError
    with pytest.raises(DevelopmentError, match='TMP_InputField'):
        text_session.ui_text('Canvas/Search', [{'operation': 'text', 'text': 'x'}])
    with pytest.raises(DevelopmentError, match='No node'):
        text_session.ui_text('Canvas/Missing', [{'operation': 'text', 'text': 'x'}])
    for actions in ([{'operation': 'text', 'text': 'line\nbreak'}], [{'operation': 'enter'}], []):
        with pytest.raises(DevelopmentError):
            text_session.ui_text(FIELD, actions)
    # A different identity reaches the Player, which checks it against the field.
    other = text_session.ui_text(FIELD, [{'operation': 'backspace'}], entity_id='00000000000000b1')
    assert other['status'] == 'blocked' and other['errorCode'] == 'ENTITY_IDENTITY_MISMATCH'
    text_session.close()
    assert [c['op'] for c in probe_log(tmp_path)['log']].count('ui-text') == 1


def test_scenario_ugui_edit_runs_through_the_play_probe_adapter(text_session, tmp_path):
    from grea.development.qa_scenario import run_scenario
    doc = dict(schemaVersion=1, id='rename', steps=[
        dict(id='focus', action='click', target=FIELD, timeoutSeconds=10),
        dict(id='type', action='ugui-edit', target=FIELD, timeoutSeconds=10, actions=[{'operation': 'text', 'text': 'Chef'}]),
        dict(id='shown', action='assert', condition='text:' + FIELD, equals='Chef', timeoutSeconds=10)])
    result = run_scenario(doc, pp.Adapter(text_session, doc, tmp_path / 'scenario'), tmp_path / 'scenario')
    assert result['status'] == 'passed', result
    row = next(r for r in result['steps'] if r['id'] == 'type')
    assert row['input']['processedEventCount'] == 4 and 'Chef' not in json.dumps(row['input'])


def test_probe_sources_bind_the_text_helper_by_name_only():
    probe = (pp.TARGETS / 'GreaDevelopmentPlayProbe.cs').read_text(encoding='utf-8')
    helper = (pp.TARGETS / 'GreaDevelopmentLegacyUiText.cs').read_text(encoding='utf-8')
    for op in ('ui-text-field', 'ui-text', 'ui-text-end'):
        assert f'case "{op}":' in probe
    # A probe built without the helper still compiles; its text commands then fail.
    assert 'using GreaDevelopment.LegacyUiText' not in probe and 'GreaDevelopmentLegacyUiText.' not in probe
    assert '[Preserve]\n        public static string ProcessTarget(GameObject target, string expectedEntityId, string[] operations, string[] texts)' in helper
    assert '[Preserve]\n        public static string TargetIdentity(GameObject target)' in helper
    # No Editor-only state in the text code, so a Player-side probe can be derived from the same file.
    text = probe[probe.index('// ---- Text input'):probe.index('// ---- Hierarchy')]
    assert 'SessionState' not in text and 'EditorApplication' not in text
    assert set(pp.RUNTIME_SOURCES) <= {p.name for p in pp.TARGETS.iterdir()}
    assert 'Runtime/GreaDevelopmentLegacyUiText.cs' in pp.helper_files()


def test_capture_sequence_request_and_receipt(tmp_path):
    session = pp.Session('editor', tmp_path, tmp_path / 'stage')
    sent = []

    def send(op, timeout, **body):
        sent.append((op, body))
        frames = [dict(index=i, frame=100 + i, time=round(i / 60, 6), unscaledDeltaTime=round(1 / 60, 6), file=f'frame-{i:05d}.png')
                  for i in range(body['frames'])]
        return dict(status='ok', sequence=dict(name=body['name'], fps=body['fps'], requestedFrames=body['frames'], frames=frames))

    session.send = send
    result = session.capture_sequence('open-shop', 4, fps=60, crop=[0, 0, 375, 667], click='Canvas/Shop', start='Canvas/ShopWindow')
    assert sent == [('capture-sequence', dict(name='open-shop', frames=4, fps=60, crop=[0.0, 0.0, 375.0, 667.0],
                                               targets=['Canvas/Shop'], start='Canvas/ShopWindow'))]
    assert result['folder'] == str(tmp_path / 'stage' / 'open-shop')
    assert result['intervals']['min'] == pytest.approx(1 / 60, abs=1e-5) and result['intervals']['max'] == pytest.approx(1 / 60, abs=1e-5)
    assert result['intervals']['frameGaps'] == 0
    for bad in (dict(name='../x', frames=4), dict(name='a', frames=0), dict(name='a', frames=4, fps=500),
                dict(name='a', frames=4, crop=[5, 0, 1, 1])):
        with pytest.raises(Exception):
            session.capture_sequence(**bad)


def test_probe_sources_declare_visual_fields_and_fixed_step_sequences():
    probe = (pp.TARGETS / 'GreaDevelopmentPlayProbe.cs').read_text(encoding='utf-8')
    for field in ('r', 'sz', 'ga', 'img', 'txt', 'tex', 'shOk', 'rs', 'fit', 'pw', 'ph'):
        assert '\\"' + field + '\\":' in probe, field
    assert 'case "capture-sequence":' in probe and 'Time.captureDeltaTime = 1f / fps;' in probe
    assert 'Time.captureDeltaTime = s.previous;' in probe
    # TextMeshPro is read by reflection: the probe keeps compiling without the package.
    assert 'using TMPro' not in probe and 'TMP_Text' not in probe
    # No Editor-only state in the tree and sequence code, so a Player-side probe can be derived from the same file.
    code = probe[probe.index('// ---- Frame sequences'):probe.index('static string SourceBindings')]
    assert 'SessionState' not in code and 'EditorApplication' not in code
    assert 'public int Pending => queue.Count;' in (pp.TARGETS / 'GreaDevelopmentPlayInput.cs').read_text(encoding='utf-8')


def test_capture_sequence_node_states_request(tmp_path):
    session = pp.Session('editor', tmp_path, tmp_path / 'stage')
    sent = []

    def send(op, timeout, **body):
        sent.append(body)
        frames = [dict(index=i, frame=i, time=i / 30, unscaledDeltaTime=0.05, file=None) for i in range(body['frames'])]
        return dict(status='ok', sequence=dict(name=body['name'], fps=body['fps'], frames=frames, track=body.get('track')))

    session.send = send
    result = session.capture_sequence('pop', 3, fps=30, track=['Canvas/Win', '=Canvas/Hud'], members=['Mover.Speed'],
                                      images=False, time_scale=1, pace=True, unscaled_clock='dotween')
    assert sent[0] == dict(name='pop', frames=3, fps=30, track=['Canvas/Win', '=Canvas/Hud'], members=['Mover.Speed'],
                           noImages=True, timeScale=1.0, pace=True, unscaledClock='dotween')
    assert result['track'] == ['Canvas/Win', '=Canvas/Hud'] and result['intervals']['unscaledMax'] == 0.05
    session.capture_sequence('hook', 2, track=['A'], invoke='Game.QA.Hooks.OpenWindow', invoke_args=['Daily'])
    assert sent[-1]['invoke'] == 'Game.QA.Hooks.OpenWindow' and sent[-1]['invokeArgs'] == ['Daily']
    for bad in (dict(images=False), dict(track=['']), dict(track=['A'], members=['nodot']), dict(track=['A'], time_scale=0),
                dict(track=['A'], unscaled_clock='spine'), dict(invoke='Open', track=['A']), dict(invoke='A.B', click='C')):
        with pytest.raises(Exception):
            session.capture_sequence('x', 2, **bad)


def test_probe_sources_record_node_states_per_frame():
    probe = (pp.TARGETS / 'GreaDevelopmentPlayProbe.cs').read_text(encoding='utf-8')
    for field in ('lp', 'ap', 'sc', 's', 'rz', 'a', 'ea', 'on', 'vis', 'spr', 'col', 'fill', 'anim', 'ctrl', 'tw', 'm',
                  'tweens', 'real', 'timeScale'):
        assert '\\"' + field + '\\":' in probe, field
    for name in ('state-', 'noImages', 'unscaledClock', 'maxSmoothUnscaledTime', 'TotalPlayingTweens', 'PlayingTweens',
                 'invokeArgs', 'invokeCompleted'):
        assert name in probe, name
