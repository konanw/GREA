using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Runtime.CompilerServices;
using UnityEngine;
using UnityEngine.Animations;
using UnityEngine.Playables;
using V = @@NAMESPACE@@.@@ADAPTER@@;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;
using Values = @@NAMESPACE@@.@@ADAPTER@@Array;
using Profile = @@NAMESPACE@@.@@PROFILE@@;

namespace Grea
{
    [DisallowMultipleComponent]
    public sealed class CreatorAnimationPlayback : MonoBehaviour
    {
        [Serializable] public sealed class NodeActivationTrack
        {
            public string path;
            public float[] times;
            public bool[] values;

            internal void Sample(Transform root, float time)
            {
                var target = String.IsNullOrEmpty(path) ? root : root.Find(path);
                if (!target) return;
                int key = Array.BinarySearch(times, time);
                bool enabled = values[key >= 0 ? key : Math.Max(0, ~key - 1)];
                if (target.gameObject.activeSelf != enabled) target.gameObject.SetActive(enabled);
            }
        }

        [Serializable] public sealed class ClipSlot
        {
            public string sourceId;
            public string name;
            public AnimationClip clip;
            public float duration;
            public float speed;
            public bool speedKnown;
            public NodeActivationTrack[] activationTracks;
            public string[] eulerPaths;
        }
        public ClipSlot[] slots = Array.Empty<ClipSlot>();
        public ClipSlot defaultSlot;
        public bool playOnLoad;
        public Record Source { get; private set; }
        static object api;
        static Dictionary<string,object> sourceCurves;
        static bool creator38;
        static readonly ConditionalWeakTable<AnimationClip,Record> views = new ConditionalWeakTable<AnimationClip,Record>();
        sealed class NativeClip
        {
            internal AnimationClip clip;
            internal NodeActivationTrack[] activationTracks;
            internal string[] eulerPaths;
        }
        static readonly ConditionalWeakTable<Record,NativeClip> natives = new ConditionalWeakTable<Record,NativeClip>();
        Animator animator;
        PlayableGraph graph;
        AnimationMixerPlayable mixer;
        readonly List<AnimationClip> inputs = new List<AnimationClip>();
        readonly List<AnimationClipPlayable> channels = new List<AnimationClipPlayable>();

        static Record Prototype(string member) => (Record)V.Index((object)V.Index((object)V.GlobalValue("cc"),member),"prototype");
        static object Call(string name, params object[] args) => V.InvokeMember(api,name,args);
        public static void Open(string family)
        {
            creator38 = family == "38";
            NativeEulerAnimation.SetSourceEuler=SourceEngineNodes.ApplyAnimatedEuler;
            sourceCurves = null;
            foreach (string key in new[]{"Animation","AnimationState","AnimationClip"}) V.DeclareHostPath("cc."+key);
            var host=new Record();
            host.Add("events",V.HostFunction(1,(r,a)=>{Profile.BindNodeEvents((Record)a[0]);return V.Undefined;}));
            host.Add("pose",V.HostFunction(2,(r,a)=>{
                var owner=SourceEngineNodes.NativeNode(a[0]).GetComponent<CreatorAnimationPlayback>();
                if (owner) owner.Sample((IList)a[1]);
                return V.Undefined;
            }));
            api=V.CallFunction((object)V.RequireModule("grea/creator-animation",null),V.Undefined,
                (object)V.GlobalValue("cc"),host,(object)V.RequireModule("grea/creator"+family+"/animation",null));
            if (creator38) Install38Components();
        }
        static void Install38Components()
        {
            var node=Prototype("Node");object type=V.Index((object)V.GlobalValue("cc"),"Animation");
            foreach (string method in new[]{"getComponent","addComponent"}) {
                object prior=V.Index(node,method);
                node.Add(method,V.HostFunction(1,(r,a)=>{
                    object requested=a.Length>0?a[0]:null;
                    if (!ReferenceEquals(requested,type) && !Equals(requested,"cc.Animation") && !Equals(requested,"Animation"))
                        return V.IsCallable(prior)?V.CallFunction(prior,r,a):method=="getComponent"?null:throw V.HostNotBound("cc.Node.prototype.addComponent");
                    var go=SourceEngineNodes.NativeNode(r);
                    var player=go.GetComponent<CreatorAnimationPlayback>();
                    if(!player && method=="addComponent") player=go.AddComponent<CreatorAnimationPlayback>();
                    return player?player.Attach(null):null;
                }));
            }
        }
        public static Record ClipView(AnimationClip clip,string uuid,float duration=0,string name=null,
                                      NodeActivationTrack[] activationTracks=null,string sourceId=null,float speed=1,string[] eulerPaths=null)
        {
            var result=views.GetValue(clip, key=>{
                var view=new Record(Prototype("AnimationClip"));
                view.Add("_uuid",uuid);view.Add("name",String.IsNullOrEmpty(name)?key.name:name);view.Add("duration",(double)(duration>0?duration:key.length));
                view.Add("sample",(double)key.frameRate);view.Add("speed",(double)speed);view.Add("wrapMode",key.isLooping?2:1);
                natives.Add(view,new NativeClip{clip=key});return view;
            });
            if (activationTracks?.Length > 0 && natives.TryGetValue(result,out var native))
                native.activationTracks=activationTracks;
            if (eulerPaths?.Length > 0 && natives.TryGetValue(result,out var animated))
                animated.eulerPaths=eulerPaths;
            if (!creator38 && sourceId!=null && !result.ContainsKey("curveData"))
                SourceEngineNodes.Property(result,"curveData",r=>SourceCurveData(sourceId));
            return result;
        }

        // The clip's source curve data for legacy code reading `clip.curveData`, parsed once per clip from the
        // curve data asset (loaded through the content system, so it works on every platform).
        static object SourceCurveData(string sourceId)
        {
            sourceCurves ??= new Dictionary<string,object>();
            if (!sourceCurves.TryGetValue(sourceId, out var data)) {
                var clip = CreatorAnimationCurves.Find(sourceId);
                data = String.IsNullOrEmpty(clip?.source)
                    ? V.Undefined
                    : V.InvokeMember((object)V.GlobalValue("JSON"),"parse",new object[]{clip.source});
                sourceCurves[sourceId] = data;
            }
            return data;
        }
        public Record Attach(Record view)
        {
            if (Source!=null)return Source;
            var values=new Values();object defaultClip=null;
            Record Resolve(ClipSlot slot) {
                if (slot==null || String.IsNullOrEmpty(slot.sourceId))return null;
                int split=slot.sourceId.IndexOf(':');
                var clip=slot.clip;
                CreatorLoadEntry entry=null;
                if(!clip && split>=0){
                    entry=CreatorAssetIndex.Find(slot.sourceId.Substring(0,split),slot.sourceId.Substring(split+1));
                    if(entry!=null)clip=CreatorAssetIndex.Imported(entry) as AnimationClip;
                }
                float speed=slot.speedKnown?slot.speed:entry!=null && entry.clipSpeedKnown?entry.clipSpeed:1;
                var paths=slot.eulerPaths?.Length>0 ? slot.eulerPaths : entry?.eulerPaths;
                var asset=clip?ClipView(clip,slot.sourceId.Substring(split+1),slot.duration,slot.name,slot.activationTracks,slot.sourceId,speed,paths):null;
                return asset;
            }
            foreach(var slot in slots)values.Add(Resolve(slot));
            defaultClip=Resolve(defaultSlot);
            Source=view ?? new Record(Prototype("Animation"));
            Source.Add("node",SourceEngineNodes.BindNode(gameObject));
            if(view==null) {
                SourceEngineNodes.Property(Source,"enabled",r=>enabled,(r,v)=>{enabled=V.Truth(v);});
                SourceEngineNodes.Property(Source,"_enabled",r=>enabled,(r,v)=>{enabled=V.Truth(v);});
                SourceEngineNodes.Property(Source,"enabledInHierarchy",r=>isActiveAndEnabled);
            }
            Call("attach",Source,new Record{{"clips",values},{"defaultClip",defaultClip},{"playOnLoad",playOnLoad}});
            return Source;
        }
        public static void Advance(float delta) { if (api!=null) Call("tick",(double)delta); }
        void Start() { if(api!=null)Call("start",Attach(null)); }
        void OnEnable(){if(Source!=null)Call("suspend",Source,false);}
        void OnDisable(){if(Source!=null)Call("suspend",Source,true);}
        void OnDestroy(){if(Source!=null)Call("destroy",Source);if(graph.IsValid())graph.Destroy();}

        void Sample(IList poses)
        {
            var eulerTargets=new HashSet<NativeEulerAnimation>();
            if(!animator) {
                animator=GetComponent<Animator>();if(!animator)animator=gameObject.AddComponent<Animator>();
                animator.enabled=true;animator.applyRootMotion=false;animator.cullingMode=AnimatorCullingMode.AlwaysAnimate;
            }
            if(creator38 && !graph.IsValid()) {
                graph=PlayableGraph.Create("Creator Animation "+name);graph.SetTimeUpdateMode(DirectorUpdateMode.Manual);
                mixer=AnimationMixerPlayable.Create(graph,0);
                AnimationPlayableOutput.Create(graph,"Animation",animator).SetSourcePlayable(mixer);graph.Play();
            }
            for(int i=0;i<poses.Count;i++) {
                object row=poses[i],data=V.Index(row,"clip");
                NativeClip native=null;
                if (data is Record view) natives.TryGetValue(view,out native);
                AnimationClip clip=native?.clip ?? CreatorAssetPackages.Native(data) as AnimationClip;
                if(!clip)throw V.ThrowError("Error","AnimationState has no recovered Unity AnimationClip");
                foreach(var path in native?.eulerPaths ?? Array.Empty<string>()) {
                    var target=String.IsNullOrEmpty(path)?transform:transform.Find(path);
                    if(!target)continue;
                    var euler=target.GetComponent<NativeEulerAnimation>();
                    if(!euler){euler=target.gameObject.AddComponent<NativeEulerAnimation>();animator.Rebind();}
                    euler.Prepare(SourceEngineNodes.ReadAnimatedEuler(target.gameObject));
                    eulerTargets.Add(euler);
                }
                double time=V.ToNumber((object)V.Index(row,"time"));
                if(!creator38){
                    clip.SampleAnimation(gameObject,(float)time);
                    // A Unity Player may sample the transform curves without applying GameObject activation.
                    if (native?.activationTracks != null)
                        foreach (var track in native.activationTracks) track.Sample(transform,(float)time);
                    continue;
                }
                if(i==inputs.Count){inputs.Add(null);channels.Add(default);mixer.SetInputCount(i+1);}
                if(inputs[i]!=clip){
                    if(channels[i].IsValid()){graph.Disconnect(mixer,i);graph.DestroyPlayable(channels[i]);}
                    channels[i]=AnimationClipPlayable.Create(graph,clip);channels[i].SetSpeed(0);
                    graph.Connect(channels[i],0,mixer,i);inputs[i]=clip;
                }
                channels[i].SetTime(time);mixer.SetInputWeight(i,(float)V.ToNumber((object)V.Index(row,"weight")));
            }
            if(creator38){
                for(int i=poses.Count;i<inputs.Count;i++)mixer.SetInputWeight(i,0);
                graph.Evaluate(0);
            }
            foreach(var euler in eulerTargets)if(euler)euler.ApplyNow();
        }
    }
}
