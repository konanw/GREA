"""The file IDs Unity gives to the parts of an imported model, worked out from their names.

Scenes and Prefabs point at a mesh inside an FBX file by such an ID. Unity 2019 and later take the xxHash64 of a text that
names the kind and the place of the part. Checked against the meshes, objects and overrides that the sample scenes of
Unity's own render pipeline packages refer to."""

MASK = (1 << 64) - 1
P1, P2, P3, P4, P5 = 0x9E3779B185EBCA87, 0xC2B2AE3D27D4EB4F, 0x165667B19E3779F9, 0x85EBCA77C2B2AE63, 0x27D4EB2F165667C5


def _turn(value, bits):
    return (value << bits | value >> 64 - bits) & MASK


def _round(value, part):
    return _turn(value + part * P2 & MASK, 31) * P1 & MASK


def xxhash64(data):
    size, at = len(data), 0
    if size >= 32:
        lanes = [P1 + P2 & MASK, P2, 0, -P1 & MASK]
        while at <= size - 32:
            for index in range(4):
                lanes[index] = _round(lanes[index], int.from_bytes(data[at:at + 8], "little"))
                at += 8
        value = sum(_turn(lane, bits) for lane, bits in zip(lanes, (1, 7, 12, 18))) & MASK
        for lane in lanes:
            value = (value ^ _round(0, lane)) * P1 + P4 & MASK
    else:
        value = P5
    value = value + size & MASK
    while at <= size - 8:
        value = _turn(value ^ _round(0, int.from_bytes(data[at:at + 8], "little")), 27) * P1 + P4 & MASK
        at += 8
    if at <= size - 4:
        value = _turn(value ^ int.from_bytes(data[at:at + 4], "little") * P1 & MASK, 23) * P2 + P3 & MASK
        at += 4
    for byte in data[at:]:
        value = _turn(value ^ byte * P5 & MASK, 11) * P1 & MASK
    value = (value ^ value >> 33) * P2 & MASK
    value = (value ^ value >> 29) * P3 & MASK
    return value ^ value >> 32


def _signed(text):
    value = xxhash64(text.encode("utf-8"))
    return value - (1 << 64) if value >> 63 else value


def mesh_id(name):
    """ID of a mesh; Unity names it after the object that carries it."""
    return _signed(f"Type:Mesh->{name}0")


def object_id(path=()):
    """ID of a GameObject, given by the names from below the root down to it; the root itself has none."""
    return _signed("Type:GameObject->//RootNode/root" + "".join(f"/{name}" for name in path) + "0")


def component_id(kind, path=()):
    """ID of a component such as Transform or MeshRenderer on that object."""
    return _signed(f"Type:{kind}->//RootNode/root" + "".join(f"/{name}" for name in path) + f"/{kind}0")
