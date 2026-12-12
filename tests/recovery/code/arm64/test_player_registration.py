import struct
from types import SimpleNamespace

import pytest

from grea.recovery.code.arm64.layout import Field, Gap, ValueVector
from grea.recovery.code.arm64.player_registration import PlayerRegistration


def test_thread_static_offsets_resolve_only_mutable_words():
    registration = PlayerRegistration.__new__(PlayerRegistration)
    declarations = [
        (0x00000000, 0x10, "uint"),
        (0x80000004, 0x10, "int"),
        (0x80000008, 0x30, "int"),
        (0xFFFFFFFF, 0x50, "int"),
        (0x8000000C, 0x10, "long"),
        (0x80000014, 0x10, None),
        (0x80000018, 0x10, "uint"),
        (0x80000018, 0x10, "int"),
    ]

    def kind(index):
        if (value := declarations[index][2]) is None:
            raise Gap("unrecognized descriptor")
        return value

    registration.kind = kind
    registration.layout = SimpleNamespace(
        types=[dict(genericContainerIndex=-1, fieldStart=0, fieldCount=len(declarations))],
        fields=[dict(index=i, typeIndex=i, name=f"member{i}") for i in range(len(declarations))],
        descriptor=lambda i: (i, declarations[i][1]),
        offset_ptrs=16,
    )
    registration.elf = SimpleNamespace(
        pointer=lambda address: 32 if address == 16 else 0,
        offset=lambda address, size: address - 32,
        data=struct.pack(f"<{len(declarations)}I", *(offset for offset, _, _ in declarations)),
    )

    assert registration.thread_static_fields(0) == {4: Field(1, 0, "member1", "int", 4), 24: None}


@pytest.mark.parametrize("size", [8, 12])
def test_value_array_uses_the_complete_registered_element_layout(size):
    registration = PlayerRegistration.__new__(PlayerRegistration)
    registration.type_pointers = {48: 1}
    registration.elf = SimpleNamespace(
        pointer={16: 32, 32: 48, 128: 0x200}.__getitem__,
        data=struct.pack("<Ii", 16 + size, size),
        offset=lambda address, length: 0,
    )
    registration.layout = SimpleNamespace(
        type_ptrs=16, size_ptrs=128, bits=[0xC01], assembly=["Example"],
        types=[dict(genericContainerIndex=-1, flags=8)],
        descriptor=lambda index: (0, 0x1D0000 if index == 0 else 0x110000), kind=lambda index: 0,
        is_ref=lambda kind: False,
        field_map=lambda owner: {0: Field(0, owner, "first", "int", 0), 4: Field(1, owner, "second", "int", 4)},
        elf=registration.elf,
    )

    if size == 8:
        assert registration.kind(0) == ValueVector(0)
    else:
        with pytest.raises(Gap, match="incomplete generic value field layout"):
            registration.kind(0)
