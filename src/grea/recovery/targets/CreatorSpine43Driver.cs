using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using System.Runtime.CompilerServices;
using Spine;
using Spine.Unity;
using UnityEngine;
using UnityEngine.UI;

namespace Grea
{
    public sealed class CreatorSpine43Driver : ICreatorSpinePlayback, ICreatorSpineClock, ICreatorSpineCache, ICreatorSpineSetupPose, ICreatorSpineTint, ICreatorSpineMaterial
    {
        static readonly FieldInfo currentInstructions = typeof(SkeletonGraphic).GetField("currentInstructions",
            BindingFlags.Instance | BindingFlags.NonPublic);
        readonly SkeletonGraphic graphic;
        // spine-unity 4.3 splits rendering (SkeletonGraphic) from animation (SkeletonAnimation).
        readonly SkeletonAnimation animation;
        string skin;
        Spine.AnimationState observed;
        int cacheMode;
        bool sourceClock;
        CreatorSpine43FrameCache cache;
        CreatorSpine43FrameCache.Frame lastFrame;
        sealed class CachedTrack : ICreatorSpineTrack
        {
            internal Spine.Animation Clip;
            internal bool Started,Finished;
            public ICreatorSpineAnimation Animation=>AnimationView(Clip);
            public int Index=>0;
            public float End=>Clip.Duration;
            public float Time {get;set;}
            public float MixDuration {get;set;}
            public bool Loop {get;set;}
        }
        CachedTrack current;
        readonly Queue<(string name,bool loop,float delay)> queue=new Queue<(string,bool,float)>();
        float queueTime;
        sealed class AnimationInfo : ICreatorSpineAnimation
        {
            readonly Spine.Animation animation;
            internal AnimationInfo(Spine.Animation value)=>animation=value;
            public string Name=>animation.Name;
            public float Duration=>animation.Duration;
        }
        sealed class Track : ICreatorSpineTrack
        {
            internal TrackEntry entry;
            public ICreatorSpineAnimation Animation=>AnimationView(entry.Animation);
            public int Index => entry.TrackIndex;
            public float Time {get=>entry.TrackTime;set=>entry.TrackTime=value;}
            public float End => entry.AnimationEnd;
            public float MixDuration {get=>entry.MixDuration;set=>entry.MixDuration=value;}
            public bool Loop {get=>entry.Loop;set=>entry.Loop=value;}
        }
        static readonly ConditionalWeakTable<Spine.Animation,AnimationInfo> animations = new ConditionalWeakTable<Spine.Animation,AnimationInfo>();
        static ICreatorSpineAnimation AnimationView(Spine.Animation animation)=>animation==null?null:animations.GetValue(animation,value=>new AnimationInfo(value));
        readonly ConditionalWeakTable<TrackEntry,Track> tracks = new ConditionalWeakTable<TrackEntry,Track>();
        ICreatorSpineTrack View(TrackEntry e)=>e==null?null:tracks.GetValue(e,key=>new Track{entry=key});
        public event Action<string,ICreatorSpineTrack,CreatorSpineSignal> Signal;
        void Observe(Spine.AnimationState state)
        {
            state.Start+=e=>Signal?.Invoke("Start",View(e),null);
            state.Interrupt+=e=>Signal?.Invoke("Interrupt",View(e),null);
            state.Complete+=e=>Signal?.Invoke("Complete",View(e),null);
            state.End+=e=>Signal?.Invoke("End",View(e),null);
            state.Dispose+=e=>{Signal?.Invoke("Dispose",View(e),null);tracks.Remove(e);};
            state.Event+=(e,ev)=>Signal?.Invoke("Event",View(e),new CreatorSpineSignal{
                Name=ev.Data.Name, Text=ev.String, Int=ev.Int, Float=ev.Float});
        }
        static SkeletonGraphic RendererOn(GameObject node, bool create)
        {
            var playback=node.GetComponent<CreatorSpinePlayback>();
            if (playback && playback.SkeletonRenderer is SkeletonGraphic bound && bound) return bound;
            var renderer=node.GetComponent<SkeletonGraphic>();
            if (!renderer && create) {
                var target=node;
                if (node.GetComponent<Graphic>()) {
                    // uGUI permits one Graphic per node. Preserve the owner's input/visual Graphic
                    // and draw the skeleton ahead of its authored children, as a root Graphic would.
                    target=new GameObject("SkeletonGraphic",typeof(RectTransform),typeof(LayoutElement));
                    var rect=(RectTransform)target.transform;
                    rect.SetParent(node.transform,false);rect.SetAsFirstSibling();
                    rect.anchorMin=Vector2.zero;rect.anchorMax=Vector2.one;
                    if (node.transform is RectTransform parent) rect.pivot=parent.pivot;
                    rect.offsetMin=rect.offsetMax=Vector2.zero;
                    target.GetComponent<LayoutElement>().ignoreLayout=true;
                }
                renderer=target.AddComponent<SkeletonGraphic>();
            }
            if (create && renderer && !renderer.GetComponent<SkeletonAnimation>()) {
                // The source runtime owns the clock: the animation advances only through Advance().
                var animated=renderer.gameObject.AddComponent<SkeletonAnimation>();
                animated.UpdateTiming=UpdateTiming.ManualUpdate;
            }
            if (create && renderer && !renderer.GetComponent<CreatorSkeletonMesh>()) renderer.gameObject.AddComponent<CreatorSkeletonMesh>();
            if (create && playback && renderer) playback.SkeletonRenderer=renderer;
            return renderer;
        }

        CreatorSpine43Driver(GameObject node)
        {
            graphic=RendererOn(node,true);
            animation=graphic.GetComponent<SkeletonAnimation>();
            graphic.raycastTarget=false;
            graphic.OnMeshAndMaterialsUpdated += PublishRendererResources;
        }

        public void SetTint(Color32 color) { if(graphic) graphic.color=color; }

        static void PublishRendererResources(ISkeletonRenderer rendered)
        {
            var owner = rendered as SkeletonGraphic;
            if (!owner) return;
            if (!Creator24SortRoot.HasActiveQueues || !owner.allowMultipleCanvasRenderers ||
                !(currentInstructions?.GetValue(owner) is SkeletonRendererInstruction instructions)) return;

            // The pinned SDK assigns each atlas page directly to its CanvasRenderer.
            // Its companion RawImage still reports the default white texture and UI material.
            var submeshes = instructions.submeshInstructions;
            int count = Math.Min(submeshes.Count, owner.canvasRenderers.Count);
            for (int i = 0; i < count; i++)
            {
                var renderer = owner.canvasRenderers[i];
                if (!renderer) continue;
                var texture = submeshes.Items[i].material?.mainTexture;
                var material = owner.material;
                if (texture)
                {
                    if (owner.CustomMaterialOverride.TryGetValue(texture, out var materialOverride)) material = materialOverride;
                    if (owner.CustomTextureOverride.TryGetValue(texture, out var textureOverride)) texture = textureOverride;
                }
                Creator24SortRoot.SetRendererResources(renderer, texture, material);
            }
        }
        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterAssembliesLoaded)]
        static void Register()
        {
            CreatorSpinePlayback.Create = node=>new CreatorSpine43Driver(node);
            CreatorSpinePlayback.RendererData = node => RendererOn(node,false)?.skeletonDataAsset;
            CreatorSpinePlayback.AssignRendererData = (node,value) => {
                var renderer=RendererOn(node,false);
                if (!renderer || renderer.skeletonDataAsset==value) return;
                renderer.Clear();
                renderer.skeletonDataAsset=value as SkeletonDataAsset;
            };
            CreatorSpinePlayback.ReadAnimations = (source,quiet)=>{
                var asset = source as SkeletonDataAsset;
                return asset ? asset.GetSkeletonData(quiet)?.Animations.Select(AnimationView) : null;
            };
        }
#if UNITY_EDITOR
        [UnityEditor.InitializeOnLoadMethod]
        static void RegisterEditor()=>Register();
#endif
        public void Configure(UnityEngine.Object source,string selectedSkin,bool pma,float scale)
        {
            var data=source as SkeletonDataAsset;
            if(!data) {
                ResetCachedPlayback();
                graphic.skeletonDataAsset=null; graphic.Clear(); observed=null;
                return;
            }
            // Multiple canvas renderers use RawImage children. A uGUI rebuild can
            // replace their skeletal mesh with a default white quad.
            bool singlePage = data is CreatorSpine43DataAsset && data.atlasAssets.Length == 1 &&
                data.atlasAssets[0] && data.atlasAssets[0].MaterialCount == 1;
            graphic.allowMultipleCanvasRenderers = !singlePage || graphic.enableSeparatorSlots;
            if(graphic.skeletonDataAsset!=data || graphic.Skeleton==null) {
                ResetCachedPlayback();
                graphic.skeletonDataAsset=data;
                var atlas=data.atlasAssets.Length>0?data.atlasAssets[0] as SpineAtlasAsset:null;
                if(atlas && atlas.materials.Length>0)graphic.material=atlas.materials[0];
                graphic.Initialize(true);
                skin=null;
            }
            var state=animation.AnimationState;
            if(state!=null && state!=observed) {
                // Each Creator Skeleton owns its mixing configuration even when it shares an asset.
                var mixes=new AnimationStateData(graphic.Skeleton.Data) {DefaultMix=state.Data.DefaultMix};
                for(int i=0;i<data.fromAnimation.Length;i++) {
                    if(data.fromAnimation[i].Length>0 && data.toAnimation[i].Length>0)
                        mixes.SetMix(data.fromAnimation[i],data.toAnimation[i],data.duration[i]);
                }
                state.Data=mixes;
                Observe(state);
                observed=state;
            }
            animation.timeScale=scale;
            if (effect) {
                if (graphic.material != effect) graphic.material = effect;
            } else if (data is CreatorSpine43DataAsset recovered && recovered.straightAlphaMaterial) {
                var material = pma ? data.atlasAssets[0].PrimaryMaterial : recovered.straightAlphaMaterial;
                if (graphic.material != material) graphic.material = material;
            }
            var settings=graphic.MeshSettings;settings.pmaVertexColors=pma;graphic.MeshSettings=settings;
            if(!string.IsNullOrEmpty(selectedSkin) && selectedSkin!=skin && graphic.Skeleton?.Data.FindSkin(selectedSkin)!=null) {
                graphic.Skeleton.SetSkin(selectedSkin);graphic.Skeleton.SetupPoseSlots();skin=selectedSkin;
            }
            ApplyVisible();
        }
        // A material of the game's own effect replaces the one of the atlas; null returns to that one at the next Configure.
        Material effect;
        public void SetMaterial(Material material)
        {
            effect = material;
            if (material) graphic.material = material;
        }
        public ICreatorSpineAnimation FindAnimation(string name)=>AnimationView(graphic.Skeleton?.Data.FindAnimation(name));
        public void SetMix(string from,string to,float duration)=>animation.AnimationState?.Data.SetMix(from,to,duration);
        public ICreatorSpineTrack Current(int track)=>cacheMode==0?View(animation.AnimationState?.GetTrack(track)):null;
        public ICreatorSpineTrack Play(int track,string name,bool loop,bool queue,float delay)
        {
            var state=animation.AnimationState;
            if(state==null)return null;
            if (cacheMode!=0 && queue) {this.queue.Enqueue((name,loop,delay));return null;}
            var clip=graphic.Skeleton.Data.FindAnimation(name);
            if(clip==null)return null;
            if(cacheMode!=0) {
                current=new CachedTrack{Clip=clip,Loop=loop};queueTime=0;ApplyVisible();
                DrawCached(0);
                return null;
            }
            return View(queue?state.AddAnimation(track,name,loop,delay):state.SetAnimation(track,name,loop));
        }
        public void Clear(int track){
            if(cacheMode!=0)return;
            if(track<0)animation.AnimationState?.ClearTracks();else animation.AnimationState?.ClearTrack(track);
        }
        public void ResetSetupPose(bool bones,bool slots)
        {
            var skeleton = graphic.Skeleton;
            if (skeleton==null) return;
            if (bones && slots) skeleton.SetupPose();
            else if (bones) skeleton.SetupPoseBones();
            else if (slots) skeleton.SetupPoseSlots();
            if (bones) skeleton.UpdateWorldTransform(Spine.Physics.Update);
            lastFrame = null;
            if (graphic.isActiveAndEnabled) graphic.UpdateMesh();
        }
        // Cached playback shows recorded frames only, so a skeleton nothing was played on yet stays invisible.
        bool enabled=true;
        public void Enable(bool value){enabled=value;ApplyVisible();}
        void ApplyVisible()
        {
            bool visible=enabled && (cacheMode==0 || current!=null);
            if(graphic.enabled!=visible)graphic.enabled=visible;
            // spine-unity fills the renderers of a disabled graphic as well, now or when the animation component starts.
            if(graphic.canvasRenderer.cull==visible) {
                graphic.canvasRenderer.cull=!visible;
                foreach(var renderer in graphic.canvasRenderers)if(renderer)renderer.cull=!visible;
            }
        }
        // 4.3: freezing also stops mesh generation, so the clock is taken over through the update timing instead.
        public void SetSourceClock(bool enabled){sourceClock=enabled;ApplyClock();}
        void ApplyClock()=>animation.UpdateTiming=sourceClock || cacheMode!=0?UpdateTiming.ManualUpdate:UpdateTiming.InUpdate;
        void ResetCachedPlayback(){current=null; cache=null; lastFrame=null; queue.Clear();queueTime=0;}
        public void SetCacheMode(int mode)
        {
            if(mode==cacheMode)return;
            animation.AnimationState?.ClearTracks();
            graphic.Skeleton?.SetupPose();
            ResetCachedPlayback(); cacheMode=mode; ApplyClock(); ApplyVisible();
        }
        CreatorSpine43FrameCache Cache=>cache ?? (cache=cacheMode==1?
            CreatorSpine43FrameCache.Shared(graphic.Skeleton.Data):new CreatorSpine43FrameCache());
        public void InvalidateCache()=>cache?.Invalidate();
        public string Playing=>current?.Clip.Name;
        public void WarmCache(string name)
        {
            var skel=graphic.Skeleton;
            if(skel==null)return;
            if(string.IsNullOrEmpty(name)){Cache.WarmAll();return;}
            var clip=skel.Data.FindAnimation(name);
            if(clip!=null)Cache.Get(skel,clip).Warm();
        }
        void DrawCached(int index)
        {
            var skel=graphic.Skeleton;
            var frame=Cache.Get(skel,current.Clip).At(index);
            if(frame!=lastFrame){frame.Apply(skel); lastFrame=frame;}
            graphic.UpdateMesh();
        }
        void AdvanceCached(float delta)
        {
            var track=current;
            if(track==null || track.Finished) {
                if(queue.Count>0 && (queueTime+=delta)>queue.Peek().delay) {
                    var next=queue.Dequeue(); queueTime=0; Play(0,next.name,next.loop,false,0);
                } else if(track!=null) DrawCached(int.MaxValue);
                return;
            }
            if(!track.Started) {
                track.Started=true; Signal?.Invoke("Start",track,null);
                if(current!=track)return;
            }
            track.Time+=delta;
            int index=Mathf.FloorToInt(track.Time*CreatorSpine43FrameCache.FramesPerSecond);
            if(index>=Cache.Get(graphic.Skeleton,track.Clip).Length) {
                track.Finished=!track.Loop;
                if(track.Loop){track.Time=0;index=0;}
                DrawCached(index);
                Signal?.Invoke("Complete",track,null); Signal?.Invoke("End",track,null);
            } else DrawCached(index);
        }
        public void Advance(float seconds)
        {
            if (!enabled || !graphic.gameObject.activeInHierarchy || !graphic.IsValid) return;
            if(cacheMode!=0){AdvanceCached(seconds*animation.timeScale);return;}
            animation.Update(seconds);
            graphic.UpdateMesh();
        }
    }
}
