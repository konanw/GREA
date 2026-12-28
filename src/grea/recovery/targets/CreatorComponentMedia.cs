using System;
using System.Collections;
using System.Linq;
using UnityEngine;
using System.Collections.Generic;
using System.Runtime.CompilerServices;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;
using V = @@NAMESPACE@@.@@ADAPTER@@;
using Values = @@NAMESPACE@@.@@ADAPTER@@Array;

namespace Grea
{
    public static partial class CreatorComponentState
    {
        static Component Media(string type,GameObject go,Component imported)
        {
            switch(type) {
                case "cc.RigidBody":case "cc.RigidBody2D":return Ensure<Rigidbody2D>(go);
                case "cc.PhysicsBoxCollider":case "cc.BoxCollider2D":return Ensure<BoxCollider2D>(go);
                case "cc.PhysicsCircleCollider":case "cc.CircleCollider2D":return Ensure<CircleCollider2D>(go);
                case "cc.BoxCollider":return LegacySensor<BoxCollider2D>(go,imported);
                case "cc.CircleCollider":return LegacySensor<CircleCollider2D>(go,imported);
                case "cc.PolygonCollider":return LegacySensor<PolygonCollider2D>(go,imported);
                case "cc.PhysicsPolygonCollider":case "cc.PolygonCollider2D":return Ensure<PolygonCollider2D>(go);
                case "cc.AudioSource":return Ensure<AudioSource>(go);
                case "cc.ParticleSystem":case "cc.ParticleSystem2D":return Ensure<ParticleSystem>(go);
                case "cc.MotionStreak":return Ensure<TrailRenderer>(go);
                case "cc.MeshRenderer":Ensure<MeshFilter>(go);return Ensure<MeshRenderer>(go);
                case "sp.Skeleton":return Ensure<CreatorSpinePlayback>(go);
                default:return null;
            }
        }

        // Scripts also play a sound through a component they construct themselves and never add to a node.
        static AudioSource Sound(State s)
        {
            if (s.Native) return s.As<AudioSource>();
            var go=new GameObject("Source sound",typeof(AudioSource));
            go.hideFlags=HideFlags.DontSave;
            UnityEngine.Object.DontDestroyOnLoad(go);
            var sound=go.GetComponent<AudioSource>();
            sound.playOnAwake=false;
            s.ImportNative=sound;
            foreach (var field in fields["cc.AudioSource"])
                if (field.Write!=null && s.Values.TryGetValue(field.Key,out var value)) field.Write(s,value);
            return sound;
        }

        static void InstallMedia()
        {
            bool modern=Modern;
            Family(modern?"cc.RigidBody2D":"cc.RigidBody");
            Property("type",()=>2,(s,v)=>s.As<Rigidbody2D>().bodyType=I(v)==0?RigidbodyType2D.Static:I(v)==2?RigidbodyType2D.Dynamic:RigidbodyType2D.Kinematic);
            Property("linearDamping",()=>0,(s,v)=>s.As<Rigidbody2D>().linearDamping=F(v),s=>(double)s.As<Rigidbody2D>().linearDamping);
            Property("angularDamping",()=>0,(s,v)=>s.As<Rigidbody2D>().angularDamping=F(v));
            Property("gravityScale",()=>1,(s,v)=>s.As<Rigidbody2D>().gravityScale=F(v));
            Property("fixedRotation",()=>false,(s,v)=>s.As<Rigidbody2D>().freezeRotation=V.Truth(v));
            Property("bullet",()=>false,(s,v)=>s.As<Rigidbody2D>().collisionDetectionMode=V.Truth(v)?CollisionDetectionMode2D.Continuous:CollisionDetectionMode2D.Discrete);
            Property("enabledContactListener",()=>false);
            Property("linearVelocity",()=>Vector(0,0),(s,v)=>s.As<Rigidbody2D>().linearVelocity=new Vector2(Axis(v,"x"),Axis(v,"y")),
                s=>{var p=s.As<Rigidbody2D>().linearVelocity;return Vector(p.x,p.y);});
            Property("angularVelocity",()=>0,(s,v)=>s.As<Rigidbody2D>().angularVelocity=F(v),s=>(double)s.As<Rigidbody2D>().angularVelocity);
            Method("applyForceToCenter",2,(s,a)=>{s.As<Rigidbody2D>().AddForce(new Vector2(Axis(a[0],"x"),Axis(a[0],"y")));return Undefined;});
            Method("applyLinearImpulse",3,(s,a)=>{s.As<Rigidbody2D>().AddForceAtPosition(new Vector2(Axis(a[0],"x"),Axis(a[0],"y")),
                new Vector2(Axis(a[1],"x"),Axis(a[1],"y")),ForceMode2D.Impulse);return Undefined;});
            Method("getMass",0,(s,a)=>(double)s.As<Rigidbody2D>().mass);
            foreach(var name in modern?new[]{"cc.BoxCollider2D","cc.PolygonCollider2D","cc.CircleCollider2D"}:
                new[]{"cc.PhysicsBoxCollider","cc.PhysicsPolygonCollider","cc.PhysicsCircleCollider","cc.PolygonCollider","cc.BoxCollider","cc.CircleCollider"}) {
                Family(name);
                bool triggerOnly = !modern && !name.StartsWith("cc.Physics", StringComparison.Ordinal);
                Property("offset",()=>Vector(0,0),(s,v)=>s.As<Collider2D>().offset=new Vector2(Axis(v,"x"),Axis(v,"y")));
                if(triggerOnly) Property("tag",()=>0);
                else {
                    Property("density",()=>1,(s,v)=>SetDensity(s,F(v)));
                    Property("sensor",()=>false,(s,v)=>s.As<Collider2D>().isTrigger=V.Truth(v));
                    Property("friction",()=>.2,(s,v)=>MaterialFor(s).friction=F(v));
                    Property("restitution",()=>0,(s,v)=>MaterialFor(s).bounciness=F(v));
                    Method("apply",0,(s,a)=>{Physics2D.SyncTransforms();return Undefined;});
                }
                if(name.Contains("Box"))Property("size",()=>Size(100,100),(s,v)=>s.As<BoxCollider2D>().size=new Vector2(Axis(v,"width"),Axis(v,"height")));
                else if(name.Contains("Circle"))Property("radius",()=>50,(s,v)=>s.As<CircleCollider2D>().radius=F(v));
                else Property("points",()=>new Values(new object[]{Vector(-50,-50),Vector(50,-50),Vector(50,50),Vector(-50,50)}),(s,v)=>{
                    if(v is IList list && list.Count>=3)s.As<PolygonCollider2D>().SetPath(0,list.Cast<object>().Select(p=>new Vector2(Axis(p,"x"),Axis(p,"y"))).ToArray());});
            }
            Family("cc.AudioSource");
            Property("clip",()=>null,(s,v)=>s.As<AudioSource>().clip=CreatorAssetPackages.Native(v) as AudioClip);
            Property("volume",()=>1,(s,v)=>s.As<AudioSource>().volume=F(v),s=>(double)s.As<AudioSource>().volume);
            Property("loop",()=>false,(s,v)=>s.As<AudioSource>().loop=V.Truth(v));
            Property("playOnLoad",()=>true,(s,v)=>s.As<AudioSource>().playOnAwake=V.Truth(v));
            Property("currentTime",()=>0,(s,v)=>{if(s.As<AudioSource>().clip)s.As<AudioSource>().time=F(v);},s=>(double)s.As<AudioSource>().time);
            Property("isPlaying",()=>false,null,s=>s.As<AudioSource>().isPlaying);
            Method("play",0,(s,a)=>{Sound(s).Play();return Undefined;});
            Method("pause",0,(s,a)=>{Sound(s).Pause();return Undefined;});
            Method("resume",0,(s,a)=>{Sound(s).UnPause();return Undefined;});
            Method("stop",0,(s,a)=>{Sound(s).Stop();return Undefined;});
            Method("playOneShot",2,(s,a)=>{var clip=CreatorAssetPackages.Native(Arg(a)) as AudioClip;if(clip)Sound(s).PlayOneShot(clip,a.Length>1?F(a[1]):1);return Undefined;});
            if(!modern) {
                Property("mute",()=>false,(s,v)=>s.As<AudioSource>().mute=V.Truth(v));
                Method("rewind",0,(s,a)=>{Sound(s).time=0;return Undefined;});
                Method("getCurrentTime",0,(s,a)=>(double)Sound(s).time);
                Method("setCurrentTime",1,(s,a)=>{var sound=Sound(s);if(sound.clip)sound.time=Mathf.Clamp(F(Arg(a)),0,Mathf.Max(0,sound.clip.length-.01f));return Undefined;});
                Method("getDuration",0,(s,a)=>{var sound=Sound(s);return sound.clip?(double)sound.clip.length:0;});
            }
            Family(modern?"cc.ParticleSystem2D":"cc.ParticleSystem");
            Property("duration",()=>-1,(s,v)=>{var p=s.As<ParticleSystem>();bool running=p.isPlaying;p.Stop(false,ParticleSystemStopBehavior.StopEmittingAndClear);
                var m=p.main;m.loop=F(v)<0;if(F(v)>0)m.duration=F(v);if(running)p.Play(false);});
            Property("totalParticles",()=>150,(s,v)=>{var m=s.As<ParticleSystem>().main;m.maxParticles=Math.Max(1,I(v));});
            Property("life",()=>1,(s,v)=>{var m=s.As<ParticleSystem>().main;m.startLifetime=F(v);});
            Property("speed",()=>180,(s,v)=>{var m=s.As<ParticleSystem>().main;m.startSpeed=F(v);});
            Property("startSize",()=>50,(s,v)=>{var m=s.As<ParticleSystem>().main;m.startSize=F(v);});
            Property("emissionRate",()=>10,(s,v)=>{var em=s.As<ParticleSystem>().emission;em.rateOverTime=F(v);});
            Property("playOnLoad",()=>true,(s,v)=>{var m=s.As<ParticleSystem>().main;m.playOnAwake=V.Truth(v);});
            Property("particleCount",()=>0,null,s=>s.As<ParticleSystem>().particleCount);
            Method("resetSystem",0,(s,a)=>{var p=s.As<ParticleSystem>();p.Clear(false);p.Play(false);return Undefined;});
            Method("stopSystem",0,(s,a)=>{s.As<ParticleSystem>().Stop(false,ParticleSystemStopBehavior.StopEmitting);return Undefined;});
            Family("cc.MotionStreak");
            Property("fadeTime",()=>1,(s,v)=>s.As<TrailRenderer>().time=F(v));
            Property("minSeg",()=>1,(s,v)=>s.As<TrailRenderer>().minVertexDistance=F(v));
            Property("stroke",()=>64,(s,v)=>{var t=s.As<TrailRenderer>();t.startWidth=t.endWidth=F(v);});
            Property("color",()=>RGBA(Color.white),(s,v)=>{var t=s.As<TrailRenderer>();t.startColor=t.endColor=ColorOf(v);});
            Method("reset",0,(s,a)=>{s.As<TrailRenderer>().Clear();return Undefined;});
            Family("cc.MeshRenderer");
            Property("mesh",()=>null,(s,v)=>s.Owner.GetComponent<MeshFilter>().sharedMesh=CreatorAssetPackages.Native(v) as Mesh);
            Property("receiveShadows",()=>false,(s,v)=>s.As<MeshRenderer>().receiveShadows=V.Truth(v));
            Method("getMaterial",1,(s,a)=>{int i=I(Arg(a));var m=s.As<MeshRenderer>().sharedMaterials;return i>=0 && i<m.Length && m[i]?SourceComponentViews.Reference(m[i]):null;});
            Method("setMaterial",2,(s,a)=>{int i=I(Arg(a));var m=s.As<MeshRenderer>().sharedMaterials;
                if(i>=0){if(i>=m.Length)Array.Resize(ref m,i+1);m[i]=SourceComponentViews.NativeAssetOf<Material>(Arg(a,1));s.As<MeshRenderer>().sharedMaterials=m;}return Undefined;});
            Family("sp.Skeleton");
            if (!importing) InstallSpineData();
            Property("defaultCacheMode",()=>0,(s,v)=>s.As<CreatorSpinePlayback>().SetCacheMode(I(v)),
                     s=>s.As<CreatorSpinePlayback>().CacheMode,modern ? "defaultCacheMode" : "_cacheMode");
            if (modern && !importing)
                SourceEngineNodes.Property(prototype,"_cacheMode",r=>V.Index(r,"defaultCacheMode"),
                    (r,v)=>V.WriteProperty(r,"defaultCacheMode",v));
            Method("setAnimationCacheMode",1,(s,a)=>{s.As<CreatorSpinePlayback>().SetCacheMode(I(Arg(a)));return Undefined;});
            Method("isAnimationCached",0,(s,a)=>s.As<CreatorSpinePlayback>().CacheMode!=0);
            Method("invalidAnimationCache",0,(s,a)=>{s.As<CreatorSpinePlayback>().InvalidateCache();return Undefined;});
            if (modern) Method("updateSocketCaches",0,(s,a)=>{
                var sys=Index(V.GlobalValue("cc"),"sys");
                if (V.Truth(Index(sys,"isNative"))) throw V.HostNotBound("sp.Skeleton native socket caches");
                return Undefined;
            });
            if (!modern) {
                Method("updateAnimationCache",1,(s,a)=>{
                    object name=Arg(a);
                    s.As<CreatorSpinePlayback>().WarmCache(V.Truth(name)?V.ToStringValue(name):null);
                    return Undefined;
                });
                Method("__preload",0,(s,a)=>{s.As<CreatorSpinePlayback>().Prepare();return Undefined;});
                Property("paused",()=>false);
                // The serialized material, there from the start: scripts ask for it before the component is enabled.
                Property("authoredMaterial",()=>null,(s,v)=>{
                    V.WriteProperty(s.Entry.Value,"_materials",new Values{v});
                    CreatorSpineMaterial.Bind(s.As<CreatorSpinePlayback>(),v);
                });
                Method("_updateMaterial",0,(s,a)=>{
                    if (s.Native is CreatorSpinePlayback playback && s.Entry!=null)
                        CreatorSpineMaterial.Bind(playback,Index(Index(s.Entry.Value,"_materials"),"0"));
                    return Undefined;
                });
                Method("update",1,(s,a)=>{
                    if (!V.Truth(FieldValue(s,"paused"))) s.As<CreatorSpinePlayback>().Advance(F(Arg(a)));
                    return Undefined;
                });
            }
            Property("skeletonData",()=>null,(s,v)=>s.As<CreatorSpinePlayback>().SetData(CreatorAssetPackages.Native(v)));
            Property("defaultSkin",()=>"",(s,v)=>s.As<CreatorSpinePlayback>().SetSkin(V.ToStringValue(v)));
            Property("loop",()=>true);
            Property("premultipliedAlpha",()=>true,(s,v)=>s.As<CreatorSpinePlayback>().SetPma(V.Truth(v)));
            Property("timeScale",()=>1,(s,v)=>s.As<CreatorSpinePlayback>().SetTimeScale(F(v)));
            Property("animation",()=>"",(s,v)=>{
                string name=V.Truth(v)?V.ToStringValue(v):"";
                var spine=s.As<CreatorSpinePlayback>();
                if(name.Length>0)spine.Play(0,name,V.Truth(FieldValue(s,"loop")),false,0);
                else if(spine.CacheMode==0 && spine.Playing.Length>0){spine.Clear(0);spine.ResetSetupPose(true,true);}
            },s=>s.As<CreatorSpinePlayback>().Playing);
            Method("setSkin",1,(s,a)=>{s.As<CreatorSpinePlayback>().SetSkin(V.ToStringValue(a[0]));return Undefined;});
            Method("setToSetupPose",0,(s,a)=>{s.As<CreatorSpinePlayback>()?.ResetSetupPose(true,true);return Undefined;});
            Method("setBonesToSetupPose",0,(s,a)=>{s.As<CreatorSpinePlayback>()?.ResetSetupPose(true,false);return Undefined;});
            Method("setSlotsToSetupPose",0,(s,a)=>{s.As<CreatorSpinePlayback>()?.ResetSetupPose(false,true);return Undefined;});
            Method("findAnimation",1,(s,a)=>SpineAnimationView(s.As<CreatorSpinePlayback>().FindAnimation(V.ToStringValue(Arg(a)))));
            Method("setMix",3,(s,a)=>{s.As<CreatorSpinePlayback>().SetMix(V.ToStringValue(Arg(a)),V.ToStringValue(Arg(a,1)),F(Arg(a,2)));return Undefined;});
            Method("setAnimation",3,(s,a)=>TrackView(s.As<CreatorSpinePlayback>().Play(I(a[0]),V.ToStringValue(a[1]),
                modern && ReferenceEquals(Arg(a,2),Undefined) || V.Truth(Arg(a,2)),false,0)));
            Method("addAnimation",4,(s,a)=>TrackView(s.As<CreatorSpinePlayback>().Play(I(a[0]),V.ToStringValue(a[1]),V.Truth(Arg(a,2)),true,a.Length>3?F(a[3]):0)));
            Method("getCurrent",1,(s,a)=>TrackView(s.As<CreatorSpinePlayback>().Current(I(a[0]))));
            Method("clearTrack",1,(s,a)=>{s.As<CreatorSpinePlayback>().Clear(I(a[0]));return Undefined;});
            foreach (string signal in new[]{"Start","Interrupt","End","Dispose","Complete","Event"}) {
                string key=signal;
                Method("set"+signal+"Listener",1,(s,a)=>{s.Values["on"+key]=Arg(a);return Undefined;});
                Method("setTrack"+signal+"Listener",2,(s,a)=>{
                    if(Arg(a) is Record track)track.DefineHidden("__on"+key,Arg(a,1));return Undefined;});
            }
            Method("clearTracks",0,(s,a)=>{s.As<CreatorSpinePlayback>().Clear();return Undefined;});
        }

        static T LegacySensor<T>(GameObject go, Component imported) where T : Collider2D
        {
            var collider = imported as T;
            if (!collider) collider = go.AddComponent<T>();
            collider.isTrigger = true;
            return collider;
        }

        static readonly ConditionalWeakTable<UnityEngine.Object,Record> spineDataViews = new ConditionalWeakTable<UnityEngine.Object,Record>();
        static void InstallSpineData()
        {
            V.DeclareHostPath("sp.SkeletonData");
            if (Modern) V.BindHostPath("cc.internal.SpineSkeletonData", (object)V.Index((object)V.GlobalValue("sp"),"SkeletonData"));
            V.BindHostPath("sp.SkeletonData.prototype.getRuntimeData", V.HostFunction(1, (receiver,args)=>{
                var asset = CreatorAssetPackages.Native(receiver);
                if (!asset) return null;
                if (spineDataViews.TryGetValue(asset, out var view)) return view;
                var animations = CreatorSpinePlayback.ReadAnimations?.Invoke(asset, V.Truth(Arg(args)));
                if (animations == null) return null;
                view = new Record {{"animations", new Values(animations.Select(SpineAnimationView))}};
                spineDataViews.Add(asset, view);
                return view;
            }));
        }

        static readonly ConditionalWeakTable<ICreatorSpineAnimation,Record> spineAnimationViews = new ConditionalWeakTable<ICreatorSpineAnimation,Record>();
        static Record SpineAnimationView(ICreatorSpineAnimation animation)
        {
            if(animation==null)return null;
            return spineAnimationViews.GetValue(animation,value=>{
                var view=new Record {{"name",value.Name}};
                SourceEngineNodes.Property(view,"duration",r=>(double)value.Duration);
                return view;
            });
        }
        static readonly ConditionalWeakTable<ICreatorSpineTrack,Record> trackViews = new ConditionalWeakTable<ICreatorSpineTrack,Record>();
        static Record TrackView(ICreatorSpineTrack track)
        {
            if(track==null)return null;
            return trackViews.GetValue(track,t=>{
                var view=new Record {{"trackIndex",t.Index},{"animation",SpineAnimationView(t.Animation)},{"animationEnd",(double)t.End}};
                SourceEngineNodes.Property(view,"trackTime",r=>(double)t.Time,(r,v)=>t.Time=F(v));
                SourceEngineNodes.Property(view,"mixDuration",r=>(double)t.MixDuration,(r,v)=>t.MixDuration=F(v));
                SourceEngineNodes.Property(view,"loop",r=>t.Loop,(r,v)=>t.Loop=V.Truth(v));
                return view;
            });
        }
        static void ObserveSpine(State state)
        {
            state.As<CreatorSpinePlayback>().Signal+=(name,track,signal)=>{
                var view=TrackView(track);
                object payload=signal==null?null:new Record{{"data",new Record{{"name",signal.Name}}},{"intValue",signal.Int},{"floatValue",(double)signal.Float},{"stringValue",signal.Text}};
                var args=signal==null?new object[]{view}:new object[]{view,payload};
                var listener=FieldValue(state,"on"+name);
                if(V.IsCallable(listener))V.CallFunction(listener,state.Entry.Value,args);
                listener=Index(view,"__on"+name);
                if(V.IsCallable(listener)) {
                    if (name=="Complete") args=new object[]{view,track.End>0?Mathf.FloorToInt(track.Time/track.End):0};
                    V.CallFunction(listener,state.Entry.Value,args);
                }
            };
        }
        static void SetDensity(State state,float density)
        {
            var collider=state.As<Collider2D>();
            var body=collider.attachedRigidbody;
            if(body && body.bodyType==RigidbodyType2D.Dynamic) {
                body.useAutoMass=true;
                collider.density=Mathf.Max(.0001f,density);
            }
        }
        static PhysicsMaterial2D MaterialFor(State s)
        {
            var c=s.As<Collider2D>();
            if(!c.sharedMaterial)c.sharedMaterial=new PhysicsMaterial2D();
            return c.sharedMaterial;
        }
    }
}
