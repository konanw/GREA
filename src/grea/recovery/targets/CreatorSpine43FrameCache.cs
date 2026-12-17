using System;
using System.Collections.Generic;
using System.Runtime.CompilerServices;
using Spine;
using UnityEngine;

namespace Grea
{
    // Cache evaluated Spine 4.3 timeline samples. Each renderer keeps its own skeleton,
    // tint, draw order, playback clock and native mesh. A frame records the unconstrained
    // poses an animation sets (bones, slots, draw order, constraint mixes); constraints are
    // solved again on the target when the frame is applied.
    internal sealed class CreatorSpine43FrameCache
    {
        internal const int FramesPerSecond = 60;
        static readonly ConditionalWeakTable<SkeletonData,CreatorSpine43FrameCache> shared =
            new ConditionalWeakTable<SkeletonData,CreatorSpine43FrameCache>();
        internal static CreatorSpine43FrameCache Shared(SkeletonData data) =>
            shared.GetValue(data,_=>new CreatorSpine43FrameCache());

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
                sampler.SetupPose();
                float time=Mathf.Min((index+1f)/FramesPerSecond,animation.Duration);
                // Full alpha from the setup pose onto the unconstrained pose, as one track applying one key.
                animation.Apply(sampler,-1,time,false,null,1,MixFrom.Setup,false,false,false);
                return frames[index]=new Frame(sampler);
            }
            internal void Invalidate()=>Array.Clear(frames,0,frames.Length);
            internal void Warm(){Invalidate(); for(int i=0;i<frames.Length;i++) At(i);}
        }

        internal sealed class Frame
        {
            readonly Vector4[] translation, rotation, constraints;
            readonly Color[] light, dark;
            readonly bool[] hasDark;
            readonly int[] order, sequence, flags;
            readonly Attachment[] attachments;
            readonly float[][] deforms;

            internal Frame(Skeleton source)
            {
                int bones=source.Bones.Count,slots=source.Slots.Count;
                translation=new Vector4[bones]; rotation=new Vector4[bones];
                for(int i=0;i<bones;i++) {
                    var b=source.Bones.Items[i].Pose;
                    translation[i]=new Vector4(b.X,b.Y,b.ScaleX,b.ScaleY);
                    rotation[i]=new Vector4(b.Rotation,b.ShearX,b.ShearY,0);
                }
                light=new Color[slots]; dark=new Color[slots]; hasDark=new bool[slots]; attachments=new Attachment[slots];
                sequence=new int[slots]; deforms=new float[slots][];
                for(int i=0;i<slots;i++) {
                    var s=source.Slots.Items[i].Pose;
                    light[i]=s.GetColor();
                    var d=s.GetDarkColor(); hasDark[i]=d.HasValue; dark[i]=d ?? default;
                    attachments[i]=s.Attachment; sequence[i]=s.SequenceIndex;
                    if(s.Deform.Count>0) deforms[i]=s.Deform.ToArray();
                }
                var drawOrder=source.DrawOrder.Pose;
                order=new int[drawOrder.Count];
                for(int i=0;i<order.Length;i++) order[i]=drawOrder.Items[i].Data.Index;
                var all=source.Constraints;
                constraints=new Vector4[all.Count]; flags=new int[all.Count];
                for(int i=0;i<all.Count;i++) {
                    switch(all.Items[i]) {
                    case IkConstraint ik:
                        var p=ik.Pose; constraints[i]=new Vector4(p.Mix,p.Softness,p.BendDirection,0);
                        flags[i]=(p.Compress?1:0)|(p.Stretch?2:0); break;
                    case TransformConstraint t:
                        var q=t.Pose; constraints[i]=new Vector4(q.MixRotate,q.MixX,q.MixScaleX,q.MixShearY);
                        flags[i]=BitConverter.SingleToInt32Bits(q.MixY); break;
                    case PathConstraint path:
                        var r=path.Pose; constraints[i]=new Vector4(r.Position,r.Spacing,r.MixRotate,r.MixX);
                        flags[i]=BitConverter.SingleToInt32Bits(r.MixY); break;
                    }
                }
                transformScaleY=new float[all.Count];
                for(int i=0;i<all.Count;i++)
                    if(all.Items[i] is TransformConstraint t) transformScaleY[i]=t.Pose.MixScaleY;
            }
            readonly float[] transformScaleY;

            internal void Apply(Skeleton target)
            {
                for(int i=0;i<translation.Length;i++) {
                    var b=target.Bones.Items[i].Pose; var t=translation[i]; var r=rotation[i];
                    b.X=t.x; b.Y=t.y; b.ScaleX=t.z; b.ScaleY=t.w;
                    b.Rotation=r.x; b.ShearX=r.y; b.ShearY=r.z;
                }
                for(int i=0;i<light.Length;i++) {
                    var s=target.Slots.Items[i].Pose;
                    s.SetColor(light[i]); s.SetDarkColor(hasDark[i]?dark[i]:(Color?)null);
                    // Setting the attachment may clear the deform; restore it afterwards.
                    s.Attachment=attachments[i]; s.SequenceIndex=sequence[i];
                    var deform=deforms[i];
                    s.Deform.Clear(false);
                    if (deform!=null) s.Deform.AddRange(deform);
                }
                var drawOrder=target.DrawOrder.Pose;
                for(int i=0;i<order.Length;i++) drawOrder.Items[i]=target.Slots.Items[order[i]];
                var all=target.Constraints;
                for(int i=0;i<constraints.Length && i<all.Count;i++) {
                    var v=constraints[i];
                    switch(all.Items[i]) {
                    case IkConstraint ik:
                        var p=ik.Pose; p.Mix=v.x; p.Softness=v.y; p.BendDirection=(int)v.z;
                        p.Compress=(flags[i]&1)!=0; p.Stretch=(flags[i]&2)!=0; break;
                    case TransformConstraint t:
                        var q=t.Pose; q.MixRotate=v.x; q.MixX=v.y; q.MixScaleX=v.z; q.MixShearY=v.w;
                        q.MixY=BitConverter.Int32BitsToSingle(flags[i]); q.MixScaleY=transformScaleY[i]; break;
                    case PathConstraint path:
                        var r=path.Pose; r.Position=v.x; r.Spacing=v.y; r.MixRotate=v.z; r.MixX=v.w;
                        r.MixY=BitConverter.Int32BitsToSingle(flags[i]); break;
                    }
                }
                target.UpdateWorldTransform(Spine.Physics.Update);
            }
        }
    }
}
