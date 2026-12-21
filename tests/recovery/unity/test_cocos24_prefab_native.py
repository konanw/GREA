"""Exercise the production Cocos 2.4 save and playback binding in a minimal Editor project."""
import os
from pathlib import Path
import subprocess
import sys

import pytest

from ..source_declaration import declaration


TARGETS = Path(__file__).resolve().parents[3] / 'src/grea/recovery/targets'
EDITOR = '/Applications/Unity/Hub/Editor/6000.7.1f1/Unity.app/Contents/MacOS/Unity'


def write_probe_project(project):
    editor = project / 'Assets/Editor'
    editor.mkdir(parents=True)
    (project / 'Packages').mkdir()
    (project / 'Packages/manifest.json').write_text('{"dependencies":{"com.unity.modules.animation":"1.0.0"}}')
    (project / 'ProjectSettings').mkdir()
    (project / 'ProjectSettings/ProjectVersion.txt').write_text('m_EditorVersion: 6000.7.1f1\n')
    importer = (TARGETS / 'UnityImporter.cs').read_text()
    members = '\n'.join(declaration(importer, signature) for signature in (
        'static GameObject SaveWithPrefabRootAnchor(', 'static void SetPrefabRootAnchor(',
        '[Serializable] public class MotionKey ', '[Serializable] public class MotionTrack ',
        '[Serializable] public class MotionSpec ', '[Serializable] public class MotionProbe ',
        'static bool IsCreator24Ui(', 'static bool IsGeneratedSpineSubmesh(',
    ))
    hierarchy = (TARGETS / 'Creator24NodeHierarchy.cs').read_text()
    members += declaration(hierarchy, 'static partial void RestoreSourceParentSpace(').replace('partial void', 'void')
    playback = (TARGETS / 'CreatorAnimationPlayback.cs').read_text()
    declarations = '\n'.join(declaration(playback, signature) for signature in (
        '[Serializable] public sealed class NodeActivationTrack', '[Serializable] public sealed class ClipSlot',
    ))
    (project / 'Assets/CreatorAnimationPlayback.cs').write_text('''using System;
using UnityEngine;
namespace Grea { public class CreatorAnimationPlayback : MonoBehaviour {
public ClipSlot[] slots; public ClipSlot defaultSlot; public bool playOnLoad;
''' + declarations + '} public class NativeEulerAnimation : MonoBehaviour {} }')
    # Stand-ins with the names of the optional spine-unity types.
    for name in ('SkeletonGraphic', 'SkeletonSubmeshGraphic'):
        (project / f'Assets/{name}.cs').write_text(f'public class {name} : UnityEngine.MonoBehaviour {{}}')
    (editor / 'CreatorAnimationImporter.cs').write_text((TARGETS / 'CreatorAnimationImporter.cs').read_text())
    (editor / 'PrefabExportProbe.cs').write_text('''using System;
using System.Collections.Generic;
using UnityEditor;
using UnityEngine;
using Grea;
public static partial class GreaRecoveryImporter {
[Serializable] public class ComponentSpec {
    public string type="cc.Animation", sourceId, node, defaultClip, animationTemplateComponentId;
    public string[] clips;
    public bool enabled, playOnLoad;
}
public class NodeSpec { public string[] components; }
public class Plan { public MotionSpec[] animations; public ComponentSpec FindComponent(string id) => null; }
static partial void IdentifyOptionalGeneratedSpineChild(Transform child, ref bool generated);
static partial void BindAnimationPlayback(Plan plan, Dictionary<string,GameObject> nodes, Dictionary<string,NodeSpec> specs, string[] ids);
static AnimationClip CreateMotionClip(MotionSpec motion, Func<MotionTrack,Transform> target) => throw new InvalidOperationException();
''' + members + '\n' + PROBE + '\n}')


PROBE = r'''
static void Require(bool good, string message) {
    if (!good) throw new InvalidOperationException(message);
}

static RectTransform Rect(string name, Transform parent = null) {
    var rect = new GameObject(name, typeof(RectTransform)).GetComponent<RectTransform>();
    rect.SetParent(parent, false);
    return rect;
}

static GameObject Save(GameObject source, string path) {
    var saved = PrefabUtility.SaveAsPrefabAsset(source, path, out bool success);
    Require(success && saved, "native Prefab save failed");
    return saved;
}

static MotionSpec Motion(string owner, string asset) {
    var path = "Assets/" + asset + ".anim";
    AssetDatabase.CreateAsset(new AnimationClip {name=asset}, path);
    return new MotionSpec {id="clip@"+owner, path=path, name=asset, convertible=true,
        tracks=Array.Empty<MotionTrack>(), speed=2, speedKnown=true, duration=.75f};
}

public static void Probe() {
    var corner = Rect("Construction"); corner.pivot=Vector2.zero; corner.sizeDelta=new Vector2(740,1320);
    var template = Rect("Template", corner);
    var offset = new Vector3(12,-31,7);
    template.anchorMin=template.anchorMax=Vector2.zero;
    template.pivot=new Vector2(.15f,.8f);template.sizeDelta=new Vector2(40,80);
    template.anchoredPosition3D=offset;
    var child = Rect("Child",template); child.anchorMin=child.anchorMax=template.pivot;
    var motion = Motion("template", "Inherited");
    var direct = Motion("pinned", "Direct");
    var spec = new ComponentSpec {sourceId="template", node="node", clips=new[]{"clip"}, defaultClip="clip",enabled=true};
    var nodes = new Dictionary<string,GameObject> { {"node",template.gameObject} };
    BindAnimations(new[]{spec},nodes,new[]{motion,direct},null);
    var saved = SaveWithPrefabRootAnchor("cocos-2.4.15-bundle",template,()=>Save(template.gameObject,"Assets/Template.prefab"));
    var savedRect = (RectTransform)saved.transform;
    Require(template.anchorMin==Vector2.zero && template.localPosition==offset,"construction context restored");
    Require(savedRect.anchorMin==new Vector2(.5f,.5f) && savedRect.anchorMax==savedRect.anchorMin &&
        savedRect.anchoredPosition3D==offset && savedRect.pivot==template.pivot && savedRect.sizeDelta==template.sizeDelta &&
        ((RectTransform)savedRect.GetChild(0)).anchorMin==template.pivot,"standalone save uses center and preserves authored data");

    var mount = Rect("Mount");mount.pivot=new Vector2(.2f,.8f);mount.sizeDelta=new Vector2(380,900);
    var instance = (GameObject)PrefabUtility.InstantiatePrefab(saved);
    var rect = (RectTransform)instance.transform;
    rect.SetParent(mount,false);
    RestoreSourceParentSpace(rect,offset);
    Require(rect.anchorMin==mount.pivot && rect.anchorMax==mount.pivot && rect.anchoredPosition3D==offset && rect.localPosition==offset,
        "non-centered mount preserves Cocos position");
    PrefabUtility.RecordPrefabInstancePropertyModifications(rect);
    nodes["node"]=instance;
    spec.sourceId="instance";
    spec.animationTemplateComponentId="template";
    BindAnimations(new[]{spec},nodes,new[]{motion,direct},null);
    var outer = Save(mount.gameObject,"Assets/Owner.prefab");
    var effective = outer.transform.GetChild(0).GetComponent<CreatorAnimationPlayback>();
    var inherited = AssetDatabase.LoadAssetAtPath<AnimationClip>(motion.path);
    Require(effective.slots[0].clip==inherited && effective.defaultSlot.clip==inherited && effective.slots[0].speed==2,
        "saved instance retains template clip and playback metadata");
    Require(((RectTransform)effective.transform).anchorMin==mount.pivot && effective.transform.localPosition==offset,
        "saved instance retains explicit mount placement");

    spec.sourceId="pinned";
    BindAnimations(new[]{spec},nodes,new[]{motion,direct},null);
    Require(instance.GetComponent<CreatorAnimationPlayback>().slots[0].clip == AssetDatabase.LoadAssetAtPath<AnimationClip>(direct.path),
        "instance-specific motion takes precedence");
    spec.clips=new[]{"unresolved"}; spec.defaultClip=null;
    BindAnimations(new[]{spec},nodes,new[]{motion,direct},null);
    Require(instance.GetComponent<CreatorAnimationPlayback>().slots[0].clip==null &&
        instance.GetComponent<CreatorAnimationPlayback>().defaultSlot==null,"unresolved and explicit empty slots retain their semantics");

    var variant = SaveWithPrefabRootAnchor("cocos-2.4.15-bundle",rect,()=>Save(instance,"Assets/Variant.prefab"));
    Require(PrefabUtility.GetPrefabAssetType(variant)==PrefabAssetType.Variant &&
        ((RectTransform)variant.transform).anchorMin==new Vector2(.5f,.5f) && rect.anchorMin==mount.pivot,
        "variant anchor and restoration");
    var skeleton = Rect("Skeleton"); skeleton.gameObject.AddComponent<SkeletonGraphic>();
    var page = Rect("Renderer0", skeleton); page.gameObject.AddComponent<SkeletonSubmeshGraphic>();
    var plain = Rect("Renderer1", skeleton);
    Require(IsGeneratedSpineSubmesh(page) && !IsGeneratedSpineSubmesh(plain) && !IsGeneratedSpineSubmesh(skeleton),
        "the drawn pages of a skeleton are not source nodes");
    Debug.Log("Cocos 2.4 prefab export probe passed");
}
'''


@pytest.mark.skipif(os.environ.get('GREA_RUN_UNITY_NATIVE_TESTS') != '1' or sys.platform != 'darwin',
                    reason='set GREA_RUN_UNITY_NATIVE_TESTS=1 on macOS with Unity installed')
def test_prefab_root_save_and_sync_animation_native(tmp_path):
    project = tmp_path / 'project'
    write_probe_project(project)
    log = tmp_path / 'editor.log'
    completed = subprocess.run([os.environ.get('GREA_UNITY_EDITOR', EDITOR), '-batchmode', '-nographics',
                                '-quit', '-projectPath', str(project), '-executeMethod', 'GreaRecoveryImporter.Probe',
                                '-logFile', str(log)], capture_output=True, text=True, timeout=180)
    evidence = log.read_text() if log.is_file() else completed.stderr
    assert completed.returncode == 0, evidence[-12000:]
    assert 'Cocos 2.4 prefab export probe passed' in evidence
