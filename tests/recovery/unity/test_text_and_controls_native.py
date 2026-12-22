"""A self-made Creator 2.4.11 mini game through the real import: a picture above Unity's limit, line breaks around numbers,
and what a Prefab saves for lists of components, an input field and a scroll view that the source switched off.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

from grea.recovery.io import write_json
from recovery.fixtures import custom, normal

from .test_import_checks_native import component, node
from .test_prefab_identity_replay_native import EDITOR

REPOSITORY = Path(__file__).resolve().parents[3]
HOME, PANEL, FRAME, PICTURE = ('00000000-0000-4000-8000-0000000000' + number for number in ('81', '82', '83', '84'))
SCRIPT = 'b1c2dD3e4FghijKLmnoPq81'
TALL = (40, 10000)
WORDS = '完成任务可以获得100金币，概率提高25%。'

PROBE = r'''
using System; using System.Collections.Generic; using System.IO; using System.Linq; using System.Reflection;
using Grea; using UnityEditor; using UnityEngine; using UnityEngine.UI;
public static class SavedPanel {
    [Serializable] class Seen { public string[] lines, narrow, marked, shrunk; public string text; public int height, shrunkSize, fieldLength;
        public float fitted, plain; public float[] picture, source, border; public bool listEnabled; public string[] references; }
    // The lines as the text component draws them.
    static string[] Lines(Text text, float width, float height = 1000) {
        text.rectTransform.sizeDelta = new Vector2(width, height);
        using (var mesh = new VertexHelper())
            typeof(Text).GetMethod("OnPopulateMesh", BindingFlags.Instance | BindingFlags.NonPublic, null, new[] {typeof(VertexHelper)}, null)
                .Invoke(text, new object[] {mesh});
        var drawn = text.cachedTextGenerator;
        var shown = (string)typeof(CreatorText).GetField("lastBroken", BindingFlags.Instance | BindingFlags.NonPublic).GetValue(text) ?? text.text;
        var starts = drawn.lines.Select(line => line.startCharIdx).Append(shown.Length).ToArray();
        return Enumerable.Range(0, starts.Length - 1).Select(i => shown.Substring(starts[i], starts[i + 1] - starts[i]).TrimEnd('\n')).ToArray();
    }
    public static void Read() {
        var seen = new Seen();
        var guid = AssetDatabase.FindAssets("Panel t:Prefab").Single();
        var panel = UnityEngine.Object.Instantiate(AssetDatabase.LoadAssetAtPath<GameObject>(AssetDatabase.GUIDToAssetPath(guid)));
        var words = panel.GetComponentsInChildren<Text>(true).Single(x => x.text.StartsWith("完成"));
        seen.text = words.text;
        words.horizontalOverflow = HorizontalWrapMode.Wrap; words.verticalOverflow = VerticalWrapMode.Overflow;
        seen.lines = Lines(words, 290);
        seen.height = CreatorTextLayout.Lines(words, 290); seen.fitted = words.preferredHeight;
        var plain = new GameObject("Plain", typeof(RectTransform)).AddComponent<Text>();
        plain.font = words.font; plain.fontSize = words.fontSize; plain.lineSpacing = words.lineSpacing;
        plain.text = string.Join("\n", seen.lines); plain.rectTransform.sizeDelta = new Vector2(1000, 1000); seen.plain = plain.preferredHeight;
        seen.narrow = Lines(words, 20);
        words.supportRichText = true; words.text = "获得<color=#ff0000>1234</color>金币";
        seen.marked = Lines(words, 100);
        words.text = "完成任务可以获得100金币"; words.resizeTextForBestFit = true; words.resizeTextMinSize = 1; words.resizeTextMaxSize = 30;
        seen.shrunk = Lines(words, 200, 60); seen.shrunkSize = words.cachedTextGenerator.fontSizeUsedForBestFit;
        words.resizeTextForBestFit = false;
        // An input field counts characters in what is drawn.
        var input = new GameObject("Input", typeof(RectTransform)).AddComponent<InputField>();
        words.transform.SetParent(input.transform, false); input.textComponent = words;
        words.rectTransform.sizeDelta = new Vector2(100, 1000);
        input.lineType = InputField.LineType.MultiLineNewline; input.text = "完成任务可以获得100金币";
        Lines(words, 100); seen.fieldLength = words.cachedTextGenerator.characterCount;
        var picture = panel.GetComponentsInChildren<Image>(true).Single(x => x.sprite && x.sprite.rect.height > 1000).sprite;
        var area = CreatorAssetIndex.SourceRect(picture);
        seen.picture = new[] {picture.rect.width, picture.rect.height}; seen.source = new[] {area.width, area.height};
        seen.border = new[] {picture.border.x, picture.border.y, picture.border.z, picture.border.w};
        seen.listEnabled = panel.GetComponentInChildren<ScrollRect>(true).enabled;
        var references = new List<string>();
        foreach (var script in panel.GetComponents<MonoBehaviour>()) {
            var field = new SerializedObject(script).GetIterator();
            while (field.NextVisible(true))
                if (field.propertyType == SerializedPropertyType.ObjectReference && field.propertyPath != "m_Script" && !(script is RecoveredSourceNode))
                    references.Add(field.propertyPath + "=" + (field.objectReferenceValue ? field.objectReferenceValue.GetType().Name + " " + field.objectReferenceValue.name : "none"));
        }
        seen.references = references.ToArray();
        File.WriteAllText(Environment.GetEnvironmentVariable("GREA_TEST_OUTPUT"), JsonUtility.ToJson(seen));
    }
}
'''


def package(root):
    bundle = root / 'assets/main'

    def imported(key, data):
        path = bundle / 'import' / key[:2] / (key + '.a.json')
        path.parent.mkdir(parents=True, exist_ok=True)
        write_json(path, data)

    imported(HOME, normal([
        {'__type__': 'cc.SceneAsset', 'scene': {'__id__': 1}},
        {'__type__': 'cc.Scene', '_name': 'Home', '_active': False, '_children': [{'__id__': 2}], '_components': []},
        dict(node('Canvas', 1, (), (3,), size=(750, 1334)), _id='canvas-home'),
        component('cc.Canvas', 2, _designResolution=dict(width=750, height=1334))]))
    imported(PANEL, normal([
        {'__type__': 'cc.Prefab', 'data': {'__id__': 1}},
        node('Panel', None, (2, 3, 4, 5), (6,), size=(400, 600)),
        node('Words', 1, (), (7,), size=(290, 120)),
        node('Tall', 1, (), (8,), size=TALL),
        node('Name', 1, (), (9,), size=(200, 40)),
        node('List', 1, (10,), (11,), size=(300, 200)),
        component(SCRIPT, 1, labels=[{'__id__': 7}], boxes=[{'__id__': 9}], box={'__id__': 9}, list={'__id__': 11}),
        component('cc.Label', 2, _string=WORDS, _fontSize=30, _lineHeight=40, _isSystemFontUsed=True, _enableWrapText=True, **{'_N$overflow': 3}),
        component('cc.Sprite', 3, _spriteFrame={'__uuid__': FRAME}, _type=1, _sizeMode=0),
        component('cc.EditBox', 4, _string='', maxLength=8),
        node('Content', 5, (), (), size=(300, 400)),
        dict(component('cc.ScrollView', 5, vertical=True, horizontal=False, **{'_N$content': {'__id__': 10}, 'content': {'__id__': 10}}), _enabled=False),
    ]))
    imported(FRAME, custom('cc.SpriteFrame', dict(name='tall', rect=[0, 0, *TALL], originalSize=list(TALL), offset=[0, 0], capInsets=[10, 1000, 10, 2000]), [PICTURE]))
    imported(PICTURE, custom('cc.Texture2D', '0,9729,9729,33071,33071,0,0,1'))
    native = bundle / 'native' / PICTURE[:2] / (PICTURE + '.b.png')
    native.parent.mkdir(parents=True)
    Image.linear_gradient('L').resize(TALL).convert('RGBA').save(native)
    write_json(bundle / 'config.json', dict(
        name='main', engineVersion='2.4.11', uuids=[HOME, PANEL, FRAME, PICTURE], types=['cc.Prefab', 'cc.SpriteFrame'], packs={},
        paths={'1': ['Panel', 0], '2': ['tall', 1]}, scenes={'db://assets/Home.fire': 0},
        versions={'import': [part for i in range(4) for part in (i, 'a')], 'native': [3, 'b']}))
    body = ('cc._RF.push(module,"%s","Panel");cc.Class({extends:cc.Component,properties:{labels:[cc.Label],boxes:[cc.EditBox],'
            'box:cc.EditBox,list:cc.ScrollView}});cc._RF.pop();' % SCRIPT)
    (root / 'game.js').write_text('define("assets/main/index.js",function(require,module,exports){' + body + '});'
        'define("src/settings.js",function(){window._CCSettings={launchScene:"db://assets/Home.fire"};});\n'
        'define("game.js",function(require){});require("game.js");')
    return root


@pytest.mark.skipif(os.environ.get('GREA_RUN_UNITY_NATIVE_TESTS') != '1' or sys.platform != 'darwin',
                    reason='set GREA_RUN_UNITY_NATIVE_TESTS=1 on macOS with Unity installed')
def test_numbers_large_pictures_and_saved_references(tmp_path):
    done = subprocess.run([sys.executable, '-m', 'grea.cli', 'workflow', 'to-project', '--source', str(package(tmp_path / 'game')),
                           '--output', str(tmp_path / 'project')], cwd=REPOSITORY, capture_output=True, text=True, timeout=900)
    assert done.stdout.startswith('{'), done.stdout[:2000] + done.stderr[-2000:]
    assert json.loads(done.stdout)['status'] == 'ok', done.stdout
    output, = (tmp_path / 'project').glob('steps/*-import/attempt-*/output')
    result = json.loads((output / 'execution-result.json').read_bytes())
    assert result['product']['complete'] is True, result['failures']
    assert {row['code']: row.get('count') for row in result['followUps']}['PICTURES_SCALED_DOWN'] == 1

    project = output / 'UnityProject'
    (project / 'Assets/Editor').mkdir(exist_ok=True)
    (project / 'Assets/Editor/SavedPanel.cs').write_text(PROBE)
    seen, log = tmp_path / 'seen.json', tmp_path / 'probe.log'
    probe = subprocess.run([os.environ.get('GREA_UNITY_EDITOR', EDITOR), '-batchmode', '-nographics', '-quit', '-projectPath', str(project),
                            '-executeMethod', 'SavedPanel.Read', '-logFile', str(log)],
                           env={**os.environ, 'GREA_TEST_OUTPUT': str(seen)}, capture_output=True, timeout=600)
    assert probe.returncode == 0 and seen.is_file(), log.read_text(errors='replace')[-6000:]
    seen = json.loads(seen.read_bytes())

    assert seen['text'] == WORDS and ''.join(seen['lines']) == WORDS
    assert len(seen['lines']) == seen['height'] > 1 and seen['fitted'] == pytest.approx(seen['plain'], abs=1)
    for lines in (seen['lines'], seen['marked'], seen['shrunk']):
        assert not any(first[-1:].isdigit() and second[:1].isdigit() for first, second in zip(lines, lines[1:], strict=False)), lines
        assert not any(line[:1] in '，。%' for line in lines), lines
    assert seen['marked'] == ['获得<color=#ff0000>', '1234</color>金', '币'] and len(seen['narrow']) > len(seen['lines'])  # A line narrower than a number still breaks it.
    assert len(seen['shrunk']) == 2 and 1 < seen['shrunkSize'] < 30
    assert seen['fieldLength'] == len('完成任务可以获得100金币') + 1  # Unity counts the end as one more.

    assert seen['picture'][1] == 8192 and seen['source'] == pytest.approx(TALL, abs=2)
    assert seen['border'] == pytest.approx([value * .8192 for value in (10, 2000, 10, 1000)], abs=1)
    assert seen['listEnabled'] is False
    assert not [row for row in seen['references'] if row.endswith('=none')] and len(seen['references']) >= 4, seen['references']
