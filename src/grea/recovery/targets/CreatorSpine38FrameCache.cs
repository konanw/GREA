using System;
using System.Collections.Generic;
using System.Runtime.CompilerServices;
using Spine;
using UnityEngine;

namespace Grea
{
    // Cache evaluated Spine 3.8 timeline samples. Each renderer keeps its own skeleton,
    // tint, draw order, playback clock and native mesh.
    internal sealed class CreatorSpine38FrameCache
    {
        internal const int FramesPerSecond = 60;
        static readonly ConditionalWeakTable<SkeletonData,CreatorSpine38FrameCache> shared =
            new ConditionalWeakTable<SkeletonData,CreatorSpine38FrameCache>();
        internal static CreatorSpine38FrameCache Shared(SkeletonData data) =>
            shared.GetValue(data,_=>new CreatorSpine38FrameCache());

        readonly Dictionary<(Skin,Spine.Animation),Clip> clips = new Dictionary<(Skin,Spine.Animation),Clip>();
        internal Clip Get(Skeleton skeleton,Spine.Animation animation)
        {
            var key=(skeleton.Skin,animation);
            if (!clips.TryGetValue(key,out var clip))
                clips[key]=clip=new Clip(skeleton.Data,skeleton.Skin,animation);
            return clip;
        }
        internal void Invalidate(){foreach(var clip in clips.Values) clip.Invalidate();}
        internal void WarmAll(){foreach(var clip in clips.Values) clip.Warm();}

        internal sealed class Clip
        {
            readonly Skeleton sampler;
            readonly Spine.Animation animation;
            readonly Frame[] frames;
            internal int Length=>frames.Length;
            internal Clip(SkeletonData data,Skin skin,Spine.Animation animation)
            {
                sampler=new Skeleton(data);
                if (skin!=null) sampler.SetSkin(skin);
                this.animation=animation;
                frames=new Frame[Mathf.Clamp(Mathf.CeilToInt(animation.Duration*FramesPerSecond),1,30*FramesPerSecond)];
            }
            internal Frame At(int index)
            {
                index=Mathf.Clamp(index,0,frames.Length-1);
                if (frames[index]!=null) return frames[index];
                sampler.SetToSetupPose();
                float time=Mathf.Min((index+1f)/FramesPerSecond,animation.Duration);
                animation.Apply(sampler,-1,time,false,null,1,MixBlend.Setup,MixDirection.In);
                return frames[index]=new Frame(sampler);
            }
            internal void Invalidate()=>Array.Clear(frames,0,frames.Length);
            internal void Warm(){Invalidate(); for(int i=0;i<frames.Length;i++) At(i);}
        }

        internal sealed class Frame
        {
            readonly Vector4[] translation, rotation, light, dark, ik, transform, path;
            readonly int[] order, ikFlags;
            readonly Attachment[] attachments;
            readonly float[][] deforms;

            internal Frame(Skeleton source)
            {
                int bones=source.Bones.Count,slots=source.Slots.Count;
                translation=new Vector4[bones]; rotation=new Vector4[bones];
                for(int i=0;i<bones;i++) {
                    var b=source.Bones.Items[i];
                    translation[i]=new Vector4(b.X,b.Y,b.ScaleX,b.ScaleY);
                    rotation[i]=new Vector4(b.Rotation,b.ShearX,b.ShearY,0);
                }
                light=new Vector4[slots]; dark=new Vector4[slots]; attachments=new Attachment[slots];
                order=new int[slots]; deforms=new float[slots][];
                for(int i=0;i<slots;i++) {
                    var s=source.Slots.Items[i];
                    light[i]=new Vector4(s.R,s.G,s.B,s.A); dark[i]=new Vector4(s.R2,s.G2,s.B2,0);
                    attachments[i]=s.Attachment; order[i]=source.DrawOrder.Items[i].Data.Index;
                    if(s.Deform.Count>0) deforms[i]=s.Deform.ToArray();
                }
                ik=new Vector4[source.IkConstraints.Count]; ikFlags=new int[ik.Length];
                for(int i=0;i<ik.Length;i++) {
                    var c=source.IkConstraints.Items[i];
                    ik[i]=new Vector4(c.Mix,c.Softness,c.BendDirection,0);
                    ikFlags[i]=(c.Compress?1:0)|(c.Stretch?2:0);
                }
                transform=new Vector4[source.TransformConstraints.Count];
                for(int i=0;i<transform.Length;i++) {
                    var c=source.TransformConstraints.Items[i];
                    transform[i]=new Vector4(c.RotateMix,c.TranslateMix,c.ScaleMix,c.ShearMix);
                }
                path=new Vector4[source.PathConstraints.Count];
                for(int i=0;i<path.Length;i++) {
                    var c=source.PathConstraints.Items[i];
                    path[i]=new Vector4(c.Position,c.Spacing,c.RotateMix,c.TranslateMix);
                }
            }

            internal void Apply(Skeleton target)
            {
                for(int i=0;i<translation.Length;i++) {
                    var b=target.Bones.Items[i]; var t=translation[i]; var r=rotation[i];
                    b.X=t.x; b.Y=t.y; b.ScaleX=t.z; b.ScaleY=t.w;
                    b.Rotation=r.x; b.ShearX=r.y; b.ShearY=r.z;
                }
                for(int i=0;i<order.Length;i++) {
                    var s=target.Slots.Items[i]; var l=light[i]; var d=dark[i];
                    s.R=l.x; s.G=l.y; s.B=l.z; s.A=l.w; s.R2=d.x; s.G2=d.y; s.B2=d.z;
                    s.Attachment=attachments[i]; target.DrawOrder.Items[i]=target.Slots.Items[order[i]];
                    var deform=deforms[i];
                    s.Deform.Resize(deform?.Length??0);
                    if (deform!=null) Array.Copy(deform,s.Deform.Items,deform.Length);
                }
                for(int i=0;i<ik.Length;i++) {
                    var c=target.IkConstraints.Items[i]; var v=ik[i];
                    c.Mix=v.x; c.Softness=v.y; c.BendDirection=(int)v.z;
                    c.Compress=(ikFlags[i]&1)!=0; c.Stretch=(ikFlags[i]&2)!=0;
                }
                for(int i=0;i<transform.Length;i++) {
                    var c=target.TransformConstraints.Items[i]; var v=transform[i];
                    c.RotateMix=v.x; c.TranslateMix=v.y; c.ScaleMix=v.z; c.ShearMix=v.w;
                }
                for(int i=0;i<path.Length;i++) {
                    var c=target.PathConstraints.Items[i]; var v=path[i];
                    c.Position=v.x; c.Spacing=v.y; c.RotateMix=v.z; c.TranslateMix=v.w;
                }
                target.UpdateWorldTransform();
            }
        }
    }
}
