using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using Grea;
using UnityEditor;
using UnityEditor.AssetImporters;
using UnityEngine;

public static partial class GreaRecoveryImporter
{
    static partial void BindAnimationPlayback(Plan plan, Dictionary<string,GameObject> nodes, Dictionary<string,NodeSpec> specs, string[] ids)
    {
        var components=ids.SelectMany(id=>specs[id].components ?? Array.Empty<string>()).Select(plan.FindComponent);
        BindAnimations(components,nodes,plan.animations,null);
    }

    static void BindAnimations(IEnumerable<ComponentSpec> components,Dictionary<string,GameObject> nodes,MotionSpec[] motions,AssetImportContext ctx)
    {
        var clips=(motions ?? Array.Empty<MotionSpec>()).Where(m=>m.convertible).ToLookup(m=>m.id);
        var subAssets=new Dictionary<string,AnimationClip>();
        foreach (var c in components.Where(c=>c.type=="cc.Animation")) {
            var owner=nodes[c.node];
            var binding=owner.GetComponent<CreatorAnimationPlayback>();
            if(!binding)binding=owner.AddComponent<CreatorAnimationPlayback>();
            CreatorAnimationPlayback.ClipSlot Slot(string id)
            {
                var motion=clips[id+"@"+c.sourceId].FirstOrDefault();
                if(motion==null && !String.IsNullOrEmpty(c.animationTemplateComponentId))
                    motion=clips[id+"@"+c.animationTemplateComponentId].FirstOrDefault();
                AnimationClip clip=null;
                if(motion!=null){
                    Transform TemplateOrTarget(MotionTrack track)
                    {
                        var path=String.IsNullOrEmpty(track.templatePath)?track.path:track.templatePath;
                        return String.IsNullOrEmpty(path)?owner.transform:owner.transform.Find(path);
                    }
                    // Authored opacity can start at 255. The curve still needs a component to drive.
                    foreach (var track in motion.tracks)
                    {
                        var target = TemplateOrTarget(track);
                        if (!target && !String.IsNullOrEmpty(track.templatePath))
                            throw new InvalidOperationException("ANIMATION_RUNTIME_TEMPLATE_MISSING: "+track.templatePath);
                        if (target && track.nativeType == "CanvasGroup" && track.nativeProperty == "m_Alpha" && !target.GetComponent<CanvasGroup>())
                            target.gameObject.AddComponent<CanvasGroup>();
                        if (target && track.nativeType == "NativeEulerAnimation" && !target.GetComponent<NativeEulerAnimation>())
                            target.gameObject.AddComponent<NativeEulerAnimation>();
                    }
                    bool external=File.Exists(motion.path);
                    if(ctx!=null && external)ctx.DependsOnArtifact(motion.path);
                    clip=AssetDatabase.LoadAssetAtPath<AnimationClip>(motion.path);
                    if(ctx!=null && !external && !clip && !subAssets.TryGetValue(motion.id,out clip)){
                        clip=CreateMotionClip(motion,TemplateOrTarget);
                        ctx.AddObjectToAsset(motion.id,clip);subAssets.Add(motion.id,clip);
                    }
                }
                return new CreatorAnimationPlayback.ClipSlot {
                    sourceId=id, name=motion?.name, clip=clip, duration=motion?.duration ?? 0,
                    speed=motion?.speed ?? 0, speedKnown=motion?.speedKnown ?? false,
                    eulerPaths=motion?.tracks.Where(track=>track.nativeType=="NativeEulerAnimation").Select(track=>track.path).Distinct().ToArray(),
                    activationTracks=motion?.tracks.Where(track=>track.nativeType=="GameObject" &&
                        track.nativeProperty=="m_IsActive" && track.keys.Length>0)
                        .Select(track=>new CreatorAnimationPlayback.NodeActivationTrack {
                            path=track.path,
                            times=track.keys.Select(key=>key.time).ToArray(),
                            values=track.keys.Select(key=>key.value!=0).ToArray()
                        }).ToArray()
                };
            }
            binding.defaultSlot=String.IsNullOrEmpty(c.defaultClip)?null:Slot(c.defaultClip);
            binding.slots=(c.clips ?? Array.Empty<string>()).Select(Slot).ToArray();
            binding.playOnLoad=c.playOnLoad;binding.enabled=c.enabled;
        }
    }
}
