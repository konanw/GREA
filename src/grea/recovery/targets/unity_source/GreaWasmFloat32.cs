using System.Runtime.CompilerServices;
using System.Threading;

namespace Grea.Recovery.Numerics {
    // Explicit binary32 boundaries for source WASM operations on runtimes that
    // retain wider intermediates. This is not a claim of complete WASM emulation.
    internal static class GreaWasmFloat32 {
        [MethodImpl(MethodImplOptions.NoInlining)]
        internal static float Round(float value) {
            float rounded = 0f;
            Volatile.Write(ref rounded, value);
            return Volatile.Read(ref rounded);
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        internal static float Divide(float left, float right) {
            return Round(left / right);
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        internal static float Multiply(float left, float right) {
            return Round(left * right);
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        internal static float Add(float left, float right) {
            return Round(left + right);
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        internal static float Subtract(float left, float right) {
            return Round(left - right);
        }
    }
}
