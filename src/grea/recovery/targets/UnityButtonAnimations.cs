// Editor-only native button animation assets. Identity paths come from the frozen plan.
using System;
using System.Collections.Generic;
using System.IO;
using System.Text.RegularExpressions;
using UnityEditor;
using UnityEngine;
using UnityEditor.Animations;

public static partial class GreaRecoveryImporter
{
    sealed class ScaleButtonTemplate { public string normal,pressed,controller,normalGuid,pressedGuid; }
    // Buttons of one project share a handful of scale settings. The first of each is written by Unity; the others
    // reuse its serialized text, because every draft, publish and delete costs an asset database refresh.
    static readonly Dictionary<(Vector3 scale,float zoom,float duration),ScaleButtonTemplate> scaleButtonTemplates=
        new Dictionary<(Vector3 scale,float zoom,float duration),ScaleButtonTemplate>();
    static readonly Regex PlainAssetName=new Regex("^[A-Za-z][A-Za-z0-9_]*$");

    // Only the main object is named after its file; states and layers keep their names.
    static string RenamedAsset(string yaml,int classId,string path) {
        int block=yaml.IndexOf("--- !u!"+classId+" &",StringComparison.Ordinal);
        int line=block<0?-1:yaml.IndexOf("\n  m_Name: ",block,StringComparison.Ordinal);
        if(line<0)throw new InvalidDataException("Serialized main object has no name: "+path);
        int start=line+"\n  m_Name: ".Length,end=yaml.IndexOf('\n',start);
        return yaml.Substring(0,start)+Path.GetFileNameWithoutExtension(path)+yaml.Substring(end);
    }

    static AnimatorController CopyScaleButtonController(ScaleButtonTemplate template,string controllerPath,string normalPath,string pressedPath) {
        string normalGuid=GeneratedAssetGuid("button-normal",normalPath),pressedGuid=GeneratedAssetGuid("button-pressed",pressedPath);
        var files=new[]{
            (path:normalPath,guid:normalGuid,text:RenamedAsset(template.normal,74,normalPath)),
            (path:pressedPath,guid:pressedGuid,text:RenamedAsset(template.pressed,74,pressedPath)),
            (path:controllerPath,guid:GeneratedAssetGuid("button-controller",controllerPath),
             text:RenamedAsset(template.controller,91,controllerPath).Replace(template.normalGuid,normalGuid).Replace(template.pressedGuid,pressedGuid))};
        var written=new List<string>();
        try {
            foreach(var file in files) {
                StageNativeGuid(file.path,file.guid);written.Add(file.path+".meta");
                File.WriteAllText(file.path,file.text);written.Add(file.path);
            }
            AssetDatabase.StartAssetEditing();
            try {foreach(var file in files)AssetDatabase.ImportAsset(file.path);}
            finally {AssetDatabase.StopAssetEditing();}
            foreach(var file in files)VerifyNativeGuid(file.path,file.guid);
            var controller=AssetDatabase.LoadAssetAtPath<AnimatorController>(controllerPath);
            if(controller==null)throw new InvalidOperationException("Button controller was not imported: "+controllerPath);
            return controller;
        } catch {
            foreach(var path in written)File.Delete(path);
            throw;
        }
    }

    internal static AnimatorController CreateScaleButtonController(string controllerPath,string normalPath,string pressedPath,Vector3 scale,float zoom,float duration)
    {
        foreach(var path in new[]{controllerPath,normalPath,pressedPath}) {
            if(!path.StartsWith("Assets/",StringComparison.Ordinal)||path.Contains("..")||path.Contains("\\")||System.Text.Encoding.UTF8.GetByteCount(Path.GetFileName(path))>64)
                throw new InvalidOperationException("Unsafe or oversized button animation path");
        }
        var key=(scale,zoom,duration);
        bool plain=true;
        foreach(var path in new[]{controllerPath,normalPath,pressedPath})plain&=PlainAssetName.IsMatch(Path.GetFileNameWithoutExtension(path));
        if(plain&&scaleButtonTemplates.TryGetValue(key,out var template))return CopyScaleButtonController(template,controllerPath,normalPath,pressedPath);
        var normal=new AnimationClip {name="Normal"};var pressed=new AnimationClip {name="Pressed"};
        foreach(var axis in new[]{"x","y","z"}) {
            var value=axis=="x"?scale.x:axis=="y"?scale.y:scale.z;
            normal.SetCurve("",typeof(Transform),"m_LocalScale."+axis,AnimationCurve.Constant(0,Mathf.Max(duration,.001f),value));
            pressed.SetCurve("",typeof(Transform),"m_LocalScale."+axis,AnimationCurve.Constant(0,Mathf.Max(duration,.001f),value*zoom));
        }
        PublishNativeAsset(normalPath,GeneratedAssetGuid("button-normal",normalPath),draft=>AssetDatabase.CreateAsset(normal,draft));
        PublishNativeAsset(pressedPath,GeneratedAssetGuid("button-pressed",pressedPath),draft=>AssetDatabase.CreateAsset(pressed,draft));
        normal=AssetDatabase.LoadAssetAtPath<AnimationClip>(normalPath);
        pressed=AssetDatabase.LoadAssetAtPath<AnimationClip>(pressedPath);
        PublishNativeAsset(controllerPath,GeneratedAssetGuid("button-controller",controllerPath),draft => {
            var controller=AnimatorController.CreateAnimatorControllerAtPath(draft);
            var machine=controller.layers[0].stateMachine;
            foreach(var trigger in new[]{"Normal","Highlighted","Pressed","Selected","Disabled"}) {
                controller.AddParameter(trigger,AnimatorControllerParameterType.Trigger);
                var state=machine.AddState(trigger);state.motion=trigger=="Pressed"?pressed:normal;
                var transition=machine.AddAnyStateTransition(state);transition.AddCondition(AnimatorConditionMode.If,0,trigger);
                transition.hasExitTime=false;transition.hasFixedDuration=true;transition.duration=duration;transition.canTransitionToSelf=false;
                if(trigger=="Normal")machine.defaultState=state;
            }
            EditorUtility.SetDirty(controller);AssetDatabase.SaveAssetIfDirty(controller);
        });
        if(!scaleButtonTemplates.ContainsKey(key))
            scaleButtonTemplates[key]=new ScaleButtonTemplate {normal=File.ReadAllText(normalPath),pressed=File.ReadAllText(pressedPath),
                controller=File.ReadAllText(controllerPath),normalGuid=AssetDatabase.AssetPathToGUID(normalPath),pressedGuid=AssetDatabase.AssetPathToGUID(pressedPath)};
        return AssetDatabase.LoadAssetAtPath<AnimatorController>(controllerPath);
    }
}
