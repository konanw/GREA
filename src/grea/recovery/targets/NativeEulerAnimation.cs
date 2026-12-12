using System;
using UnityEngine;

namespace Grea
{
    // Creator applies animated Euler angles in Y-Z-X order. The source host
    // may additionally retain the unwrapped angles for later script reads.
    [DisallowMultipleComponent]
    public sealed class NativeEulerAnimation : MonoBehaviour
    {
        public Vector3 angles;
        public static Action<GameObject,Vector3> SetSourceEuler;
        public void Prepare(Vector3 current)
        {
            angles=current;
        }

        public void ApplyNow()
        {
            if (SetSourceEuler!=null) SetSourceEuler(gameObject,angles);
            else transform.localRotation=Quaternion.AngleAxis(angles.y,Vector3.up)
                * Quaternion.AngleAxis(angles.z,Vector3.forward) * Quaternion.AngleAxis(angles.x,Vector3.right);
        }
    }
}
