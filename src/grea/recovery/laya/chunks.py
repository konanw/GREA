"""The chunk layout that LayaAir meshes and animations share: a version, a string table and named blocks."""

import struct

from grea.kernel.errors import fail


class Chunks:
    """A little-endian reader over one ``.lm`` or ``.lani`` file."""

    def __init__(self, data, name=""):
        self.data, self.position, self.name = data, 0, name
        self.version = self.text()
        self.base = self.take("I")
        self.take("I")
        self.blocks = self.take("H")
        self.starts = [self.take("II")[0] for _ in range(self.blocks)]
        start, count = self.take("I"), self.take("H")
        back, self.position = self.position, start + self.base
        self.strings = [self.text() for _ in range(count)]
        self.position = back

    def take(self, code):
        try:
            value = struct.unpack_from("<" + code, self.data, self.position)
        except struct.error:
            fail("LAYA_FILE", self.name, "The file ends too early")
        self.position += struct.calcsize("<" + code)
        return value[0] if len(value) == 1 else value

    def text(self):
        size = self.take("H")
        value = bytes(self.data[self.position:self.position + size]).decode("utf-8", "replace")
        self.position += size
        return value

    def string(self):
        index = self.take("H")
        if index >= len(self.strings):
            fail("LAYA_FILE", self.name, f"There is no string {index}")
        return self.strings[index]

    def names(self):
        """The name of each block, with the reader placed behind it: a mesh may leave room between its blocks."""
        for start in self.starts:
            if start:
                self.position = start
            yield self.string()

    def part(self, offset, size):
        """Bytes of the data area, addressed from its start."""
        start = self.base + offset
        if not size:  # an empty block may point anywhere
            return memoryview(b"")
        if start + size > len(self.data):
            fail("LAYA_FILE", self.name, "A data block lies outside the file")
        return memoryview(self.data)[start:start + size]
