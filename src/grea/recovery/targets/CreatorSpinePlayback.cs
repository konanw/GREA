using System;
using System.Collections.Generic;
using UnityEngine;

namespace Grea
{
    public interface ICreatorSpineAnimation
    {
        string Name {get;}
        float Duration {get;}
    }
    public interface ICreatorSpineTrack
    {
        ICreatorSpineAnimation Animation {get;}
        int Index {get;}
        float Time {get;set;}
        float End {get;}
        float MixDuration {get;set;}
        bool Loop {get;set;}
    }
    public sealed class CreatorSpineSignal
    {
        public string Name,Text;
        public float Float;
        public int Int;
    }
    // A compatible Spine provider installs the strongly typed driver before scene activation.
    public interface ICreatorSpinePlayback
    {
        void Configure(UnityEngine.Object data,string skin,bool pma,float timeScale);
        ICreatorSpineAnimation FindAnimation(string name);
        void SetMix(string from,string to,float duration);
        ICreatorSpineTrack Current(int track);
        ICreatorSpineTrack Play(int track,string name,bool loop,bool queue,float delay);
        void Clear(int track);
        event Action<string,ICreatorSpineTrack,CreatorSpineSignal> Signal;
        void Enable(bool value);
    }
    public interface ICreatorSpineClock
    {
        void SetSourceClock(bool enabled);
        void Advance(float seconds);
    }
    public interface ICreatorSpineCache
    {
        void SetCacheMode(int mode);
        void WarmCache(string animation);
        void InvalidateCache();
        string Playing {get;}
    }
    public interface ICreatorSpineSetupPose
    {
        void ResetSetupPose(bool bones,bool slots);
    }
    public interface ICreatorSpineTint
    {
        void SetTint(Color32 color);
    }
    public interface ICreatorSpineMaterial
    {
        void SetMaterial(Material material);
    }
    public sealed class CreatorSpinePlayback : MonoBehaviour
    {
        public static Func<GameObject,ICreatorSpinePlayback> Create;
        internal static Func<UnityEngine.Object,bool,IEnumerable<ICreatorSpineAnimation>> ReadAnimations;
        [SerializeField] UnityEngine.Object skeletonData;
        [SerializeField] string skin;
        [SerializeField] float speed=1;
        [SerializeField] bool pma=true;
        [SerializeField] int cacheMode;
        [SerializeField] Color32 tint = new Color32(255,255,255,255);
        internal static Func<GameObject,UnityEngine.Object> RendererData;
        internal static Action<GameObject,UnityEngine.Object> AssignRendererData;
        [SerializeField] bool usesRendererData;
        [SerializeField] UnityEngine.UI.Graphic skeletonRenderer;
        internal UnityEngine.UI.Graphic SkeletonRenderer {get => skeletonRenderer; set => skeletonRenderer=value;}
        public UnityEngine.Object SkeletonData => usesRendererData ? RendererData?.Invoke(gameObject) : skeletonData;
#if UNITY_EDITOR
        public bool AdoptRendererAsset(UnityEngine.Object asset)
        {
            if (RendererData == null || AssignRendererData == null || !asset) return false;
            // Candidates initially imported without the provider may have no graphic yet.
            if (RendererData(gameObject)!=asset) SetData(asset);
            if (RendererData(gameObject)!=asset) return false;
            usesRendererData=true;
            skeletonData=null;
            return true;
        }
        public bool UsesRendererData => usesRendererData;
#endif
        public int CacheMode=>cacheMode;
        ICreatorSpinePlayback driver;
        bool sourceClock;
        public event Action<string,ICreatorSpineTrack,CreatorSpineSignal> Signal;
        void Apply()
        {
            if(!SkeletonData)return;
            if(driver==null && Create!=null) {
                driver=Create(gameObject);
                driver.Signal+=(name,track,ev)=>Signal?.Invoke(name,track,ev);
                (driver as ICreatorSpineClock)?.SetSourceClock(sourceClock);
            }
            if (driver!=null && cacheMode!=0 && !(driver is ICreatorSpineCache))
                throw new InvalidOperationException("The installed Spine provider does not support cached playback");
            (driver as ICreatorSpineCache)?.SetCacheMode(cacheMode);
            if (material) (driver as ICreatorSpineMaterial)?.SetMaterial(material);
            driver?.Configure(SkeletonData,skin,pma,speed);
            ApplyTint();
        }
        public void SetData(UnityEngine.Object data){
            if (!data && SkeletonData) driver?.Configure(null,skin,pma,speed);
            if (usesRendererData) AssignRendererData?.Invoke(gameObject,data);
            else skeletonData=data;
            Apply();
        }
        public void SetCacheMode(int mode){if (mode!=cacheMode){cacheMode=mode;Apply();}}
        public void WarmCache(string name){if(cacheMode!=0)(driver as ICreatorSpineCache)?.WarmCache(name);}
        public void InvalidateCache(){if(cacheMode!=0)(driver as ICreatorSpineCache)?.InvalidateCache();}
        public void SetSkin(string name){skin=name;Apply();}
        public void SetTimeScale(float value){speed=value;Apply();}
        public void SetPma(bool value){pma=value;Apply();}
        void ApplyTint()
        {
            if (driver is ICreatorSpineTint colored) colored.SetTint(tint);
            else if (driver!=null && (tint.r!=255 || tint.g!=255 || tint.b!=255 || tint.a!=255))
                throw new InvalidOperationException("The installed Spine provider does not support renderer tint");
        }
        public void SetTint(Color32 value){tint=value;ApplyTint();}
        Material material;
        public void SetMaterial(Material value)
        {
            if (material==value) return;
            material=value;
            (driver as ICreatorSpineMaterial)?.SetMaterial(value);
            Apply();
        }
        public void Prepare()=>Apply();
        public void UseSourceClock()
        {
            sourceClock=true;
            (driver as ICreatorSpineClock)?.SetSourceClock(true);
        }
        public void Advance(float seconds)=>(driver as ICreatorSpineClock)?.Advance(seconds);
        void Update(){if (!sourceClock && cacheMode!=0) Advance(Time.deltaTime);}
        public ICreatorSpineAnimation FindAnimation(string name)=>SkeletonData?driver?.FindAnimation(name):null;
        public void SetMix(string from,string to,float duration){if(SkeletonData)driver?.SetMix(from,to,duration);}
        public ICreatorSpineTrack Current(int track)=>driver?.Current(track);
        /// The animation of the first track, whatever call started it.
        public string Playing=>(cacheMode!=0?(driver as ICreatorSpineCache)?.Playing:driver?.Current(0)?.Animation?.Name) ?? "";
        public ICreatorSpineTrack Play(int track,string animation,bool loop,bool queue,float delay)
        {
            Apply();
            if(!SkeletonData)return null;
            if(driver==null)throw new InvalidOperationException("Compatible Spine Unity runtime is required for skeletal playback");
            return driver.Play(track,animation,loop,queue,delay);
        }
        public void Clear(int track=-1)=>driver?.Clear(track);
        public void ResetSetupPose(bool bones,bool slots)
        {
            if (driver==null) return;
            if (!(driver is ICreatorSpineSetupPose pose))
                throw new InvalidOperationException("The installed Spine provider does not support setup poses");
            pose.ResetSetupPose(bones,slots);
        }
        void OnEnable(){Apply();driver?.Enable(true);}
        void OnDisable()=>driver?.Enable(false);
    }
}
