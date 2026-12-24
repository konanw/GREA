"""Small pure-Python vector / matrix / quaternion helpers for the LayaAir adapter.

numpy is not a GREA dependency, so the mesh, skeleton-animation and baked-matrix
maths are done here on plain lists. Matrices are 4x4 row-major affine transforms
stored as a flat 16-tuple (row 0 first), matching how LayaAir stores bind poses.
Quaternions are ``(x, y, z, w)`` like glTF and LayaAir.
"""

import math

_EPS = 1e-9


def quat_normalize(q):
    length = math.sqrt(sum(c * c for c in q))
    if length < _EPS:
        return (0.0, 0.0, 0.0, 1.0)
    return tuple(c / length for c in q)


def quat_to_matrix3(q):
    """Rotation 3x3 (row-major, list of 3 rows) from a quaternion (x, y, z, w)."""
    x, y, z, w = quat_normalize(q)
    xx, yy, zz = x * x, y * y, z * z
    xy, xz, yz = x * y, x * z, y * z
    wx, wy, wz = w * x, w * y, w * z
    return [
        [1 - 2 * (yy + zz), 2 * (xy - wz), 2 * (xz + wy)],
        [2 * (xy + wz), 1 - 2 * (xx + zz), 2 * (yz - wx)],
        [2 * (xz - wy), 2 * (yz + wx), 1 - 2 * (xx + yy)],
    ]


def matrix3_to_quat(r):
    """Quaternion (x, y, z, w) from a 3x3 rotation matrix (row-major), Shepperd's method."""
    m00, m01, m02 = r[0]
    m10, m11, m12 = r[1]
    m20, m21, m22 = r[2]
    trace = m00 + m11 + m22
    if trace > 0:
        s = math.sqrt(trace + 1.0) * 2
        w = 0.25 * s
        x = (m21 - m12) / s
        y = (m02 - m20) / s
        z = (m10 - m01) / s
    elif m00 > m11 and m00 > m22:
        s = math.sqrt(1.0 + m00 - m11 - m22) * 2
        w = (m21 - m12) / s
        x = 0.25 * s
        y = (m01 + m10) / s
        z = (m02 + m20) / s
    elif m11 > m22:
        s = math.sqrt(1.0 + m11 - m00 - m22) * 2
        w = (m02 - m20) / s
        x = (m01 + m10) / s
        y = 0.25 * s
        z = (m12 + m21) / s
    else:
        s = math.sqrt(1.0 + m22 - m00 - m11) * 2
        w = (m10 - m01) / s
        x = (m02 + m20) / s
        y = (m12 + m21) / s
        z = 0.25 * s
    return quat_normalize((x, y, z, w))


def euler_zxy_to_quat(degrees):
    """LayaAir local Euler (degrees, applied Z then X then Y) to a quaternion."""
    x, y, z = (math.radians(d) / 2 for d in degrees)
    sx, cx = math.sin(x), math.cos(x)
    sy, cy = math.sin(y), math.cos(y)
    sz, cz = math.sin(z), math.cos(z)
    return (
        cy * sx * cz + sy * cx * sz,
        sy * cx * cz - cy * sx * sz,
        cy * cx * sz - sy * sx * cz,
        cy * cx * cz + sy * sx * sz,
    )


def compose(translation, quaternion, scale):
    """Build a 4x4 row-major affine transform from translation, quaternion and scale.

    Columns of the upper-left 3x3 are the rotation axes scaled per axis; translation
    sits in the fourth column. This is the inverse of :func:`decompose`.
    """
    r = quat_to_matrix3(quaternion)
    sx, sy, sz = scale
    t = translation
    return (
        r[0][0] * sx, r[0][1] * sy, r[0][2] * sz, t[0],
        r[1][0] * sx, r[1][1] * sy, r[1][2] * sz, t[1],
        r[2][0] * sx, r[2][1] * sy, r[2][2] * sz, t[2],
        0.0, 0.0, 0.0, 1.0,
    )


def _det3(a):
    return (
        a[0][0] * (a[1][1] * a[2][2] - a[1][2] * a[2][1])
        - a[0][1] * (a[1][0] * a[2][2] - a[1][2] * a[2][0])
        + a[0][2] * (a[1][0] * a[2][1] - a[1][1] * a[2][0])
    )


def decompose(matrix):
    """Split a 4x4 row-major affine transform into (translation, quaternion, scale, shear).

    ``shear`` is the largest off-orthogonal residual of the recovered rotation,
    reported so callers can flag matrices that were not a clean TRS. A negative
    determinant is folded into a negative X scale.
    """
    m = matrix
    translation = (m[3], m[7], m[11])
    a = [[m[0], m[1], m[2]], [m[4], m[5], m[6]], [m[8], m[9], m[10]]]
    scale = [math.sqrt(sum(a[i][j] ** 2 for i in range(3))) for j in range(3)]
    if _det3(a) < 0:
        scale[0] = -scale[0]
    safe = [s if abs(s) > _EPS else 1.0 for s in scale]
    r = [[a[i][j] / safe[j] for j in range(3)] for i in range(3)]
    if min(abs(s) for s in scale) < 1e-6:
        r = [[1.0 if i == j else 0.0 for j in range(3)] for i in range(3)]
    # Shear residual: how far R^T R is from the identity.
    shear = 0.0
    for i in range(3):
        for j in range(3):
            dot = sum(r[k][i] * r[k][j] for k in range(3))
            shear = max(shear, abs(dot - (1.0 if i == j else 0.0)))
    return translation, matrix3_to_quat(r), tuple(scale), shear


def mat4_mul(a, b):
    """Multiply two 4x4 row-major matrices (flat 16-tuples)."""
    out = [0.0] * 16
    for i in range(4):
        for j in range(4):
            out[i * 4 + j] = sum(a[i * 4 + k] * b[k * 4 + j] for k in range(4))
    return tuple(out)


def mat4_transpose(m):
    return tuple(m[j * 4 + i] for i in range(4) for j in range(4))


def mat4_inverse(m):
    """Inverse of a 4x4 row-major matrix, or None if it is singular."""
    a = [list(m[i * 4 : i * 4 + 4]) for i in range(4)]
    inv = [[1.0 if i == j else 0.0 for j in range(4)] for i in range(4)]
    for col in range(4):
        pivot = max(range(col, 4), key=lambda r: abs(a[r][col]))
        if abs(a[pivot][col]) < 1e-12:
            return None
        a[col], a[pivot] = a[pivot], a[col]
        inv[col], inv[pivot] = inv[pivot], inv[col]
        factor = a[col][col]
        a[col] = [v / factor for v in a[col]]
        inv[col] = [v / factor for v in inv[col]]
        for row in range(4):
            if row == col:
                continue
            scale = a[row][col]
            a[row] = [a[row][k] - scale * a[col][k] for k in range(4)]
            inv[row] = [inv[row][k] - scale * inv[col][k] for k in range(4)]
    return tuple(inv[i][j] for i in range(4) for j in range(4))


def quat_align(previous, current):
    """Flip ``current`` if it points away from ``previous`` (shortest path)."""
    if sum(a * b for a, b in zip(previous, current)) < 0:
        return tuple(-c for c in current)
    return current


def hermite_sample(times, values, in_tangents, out_tangents, sample_times):
    """Sample a keyframed curve at ``sample_times`` with LayaAir's Hermite rule.

    ``values``/tangents are lists of equal-length component tuples. A non-finite
    tangent marks a stepped segment (hold the left value until the next key).
    Returns a list of component tuples, one per sample time.
    """
    if len(times) == 1:
        return [tuple(values[0]) for _ in sample_times]
    out = []
    last = len(times) - 2
    for sample in sample_times:
        index = _segment(times, sample, last)
        span = max(times[index + 1] - times[index], 1e-9)
        s = min(max((sample - times[index]) / span, 0.0), 1.0)
        s2, s3 = s * s, s * s * s
        left, right = values[index], values[index + 1]
        a, c = out_tangents[index], in_tangents[index + 1]
        row = []
        for k in range(len(left)):
            if math.isfinite(a[k]) and math.isfinite(c[k]):
                row.append(
                    (2 * s3 - 3 * s2 + 1) * left[k]
                    + (s3 - 2 * s2 + s) * a[k] * span
                    + (s3 - s2) * c[k] * span
                    + (3 * s2 - 2 * s3) * right[k]
                )
            else:
                row.append(right[k] if s >= 1 else left[k])
        out.append(tuple(row))
    return out


def _segment(times, sample, last):
    index = 0
    for i in range(len(times)):
        if times[i] <= sample + 1e-6:
            index = i
        else:
            break
    return min(max(index, 0), last)
