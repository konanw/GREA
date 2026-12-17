using System;
using Grea;
using Spine;

static class CreatorSpine43FrameCacheProbe
{
    static void Check(bool value, string message)
    {
        if (!value) throw new InvalidOperationException(message);
    }

    static void Main()
    {
        var data = new SkeletonData();
        var root = new BoneData(0, "root", null);
        data.Bones.Add(root);
        data.Slots.Add(new SlotData(0, "front", root));
        data.Slots.Add(new SlotData(1, "back", root));
        var rotate = new RotateTimeline(2, 0, 0);
        rotate.SetFrame(0, 0, 0);
        rotate.SetFrame(1, 1, 90);
        var color = new RGBATimeline(2, 0, 0);
        color.SetFrame(0, 0, 1, 1, 1, 1);
        color.SetFrame(1, 1, 1, 0, 0, 0);
        var order = new DrawOrderTimeline(1);
        order.SetFrame(0, .5f, new[] {1, 0});
        var animation = new Animation("turn");
        animation.SetTimelines(new ExposedList<Timeline> {rotate, color, order}, new ExposedList<int> {0});
        animation.Duration = 1;
        var left = new Skeleton(data);
        var right = new Skeleton(data);
        var cache = CreatorSpine43FrameCache.Shared(data);
        var clip = cache.Get(left, animation);
        var half = clip.At(29);
        Check(clip.Length == 60 && ReferenceEquals(half, cache.Get(right, animation).At(29)), "shared 60 Hz frame");
        half.Apply(left);
        Check(Math.Abs(left.RootBone.Pose.Rotation - 45) < .001 && Math.Abs(left.Slots.Items[0].Pose.GetColor().a - .5) < .001, "bone and slot timelines");
        Check(left.DrawOrder.Pose.Items[0] == left.Slots.Items[1] && right.DrawOrder.Pose.Items[0] == right.Slots.Items[0], "independent draw order");
        Check(right.RootBone.Pose.Rotation == 0 && right.Slots.Items[0].Pose.GetColor().a == 1, "independent render pose");
        right.SetSkin(new Skin("alternate"));
        Check(cache.Get(right, animation) != clip, "different skin");
        var local = new CreatorSpine43FrameCache().Get(left, animation);
        var ownFrame = local.At(29);
        cache.Invalidate();
        Check(clip.At(29) != half && local.At(29) == ownFrame, "shared invalidation preserves private frames");
        clip.At(int.MaxValue).Apply(right);
        Check(Math.Abs(right.RootBone.Pose.Rotation - 90) < .001 && right.Slots.Items[0].Pose.GetColor().a == 0, "final pose");
    }
}
