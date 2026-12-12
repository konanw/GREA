using V = @@NAMESPACE@@.@@ADAPTER@@;
using Values = @@NAMESPACE@@.@@ADAPTER@@Array;

namespace Grea
{
    internal static class CreatorCamera24
    {
        static readonly Values cameras = new Values();

        internal static void Install()
        {
            cameras.Clear();
            V.BindHostPath("cc.Camera.main", null);
            V.BindHostPath("cc.Camera.cameras", cameras);
            V.BindHostPath("cc.Camera.findCamera", V.HostFunction(1, (receiver,args) => {
                if (args.Length == 0 || V.IsNullish(args[0])) return null;
                foreach (object camera in cameras)
                    if (ContainsNode(camera,args[0])) return camera;
                return null;
            }));
        }

        internal static void SetEnabled(object camera,bool enabled)
        {
            if (enabled) cameras.Add(camera);
            else cameras.Remove(camera);
            RefreshMain();
        }

        internal static void RefreshMain()
        {
            object main = null;
            double lowestDepth = double.PositiveInfinity;
            foreach (object camera in cameras) {
                double depth = V.ToNumber(V.Index(camera,"depth"));
                if (depth < lowestDepth) { main = camera; lowestDepth = depth; }
            }
            V.BindHostPath("cc.Camera.main", main);
        }

        internal static bool ContainsNode(object camera,object node)
        {
            uint mask = V.UInt32(V.Index(camera,"cullingMask"));
            uint group = V.UInt32(V.Index(node,"_cullingMask"));
            return unchecked((int)(mask & group)) > 0;
        }
    }
}
