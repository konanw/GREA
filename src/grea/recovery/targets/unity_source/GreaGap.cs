// GREA partial recovery support: marks instructions whose original C# was not recovered.
// Every member throws, so a partial body never runs past an unrecovered point.
namespace Grea.Recovery
{
    public sealed class GreaGapException : System.NotSupportedException
    {
        public int Gap { get; }

        public GreaGapException(int gap, string reason)
            : base("GREA unrecovered instruction #" + gap + ": " + reason)
        {
            Gap = gap;
        }
    }

    public static class GreaGap
    {
        public static void Unrecovered(int gap, string reason) => throw new GreaGapException(gap, reason);

        public static int I32(int gap) => throw new GreaGapException(gap, "value");

        public static ulong I64(int gap) => throw new GreaGapException(gap, "value");

        public static float F32(int gap) => throw new GreaGapException(gap, "value");

        public static double F64(int gap) => throw new GreaGapException(gap, "value");
    }
}
