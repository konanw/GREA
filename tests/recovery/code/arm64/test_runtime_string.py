"""Only the immutable registered core-library singleton may be read."""

import struct

import pytest

from grea.recovery.code.arm64.layout import Gap

from .test_global_memory import EPILOGUE, LOAD_SLOT, PROLOGUE, Fixture, lift


class StringFixture(Fixture):
    def __init__(self):
        super().__init__(1)
        self.names[0] = ("System", "String")
        self.assembly[0] = "mscorlib"
        self.types[0]["byvalTypeIndex"] = 0
        self.fields[0]["name"] = "Empty"
        self.attrs = 0x0E0036
        struct.pack_into("<I", self.elf.data, 0x3328, 8)

    def descriptor(self, index):
        return (0, self.attrs if index else 0x0E0000)

    def kind(self, index):
        return "string" if index in (0, 1) else index


def test_read_registered_empty_string():
    code = [*PROLOGUE, *LOAD_SLOT, "ldr x8, [x0, #0xb8]", "ldr x0, [x8]", *EPILOGUE]
    lower, body = lift(StringFixture(), code, "string")
    assert body == ["return global::System.String.Empty;"]
    assert "framework-string-empty" in lower.features


@pytest.mark.parametrize("obstruction", ["assembly", "field", "mutable", "offset", "width", "write"])
def test_reject_other_string_storage(obstruction):
    layout = StringFixture()
    if obstruction == "assembly":
        layout.assembly[0] = "Other"
    elif obstruction == "field":
        layout.fields[0]["name"] = "Different"
    elif obstruction == "mutable":
        layout.attrs &= ~0x20
    access = {"offset": "ldr x0, [x8, #8]", "width": "ldr w0, [x8]",
              "write": "str xzr, [x8]"}.get(obstruction, "ldr x0, [x8]")
    with pytest.raises(Gap, match="framework"):
        lift(layout, [*PROLOGUE, *LOAD_SLOT, "ldr x8, [x0, #0xb8]", access, *EPILOGUE], "string")
