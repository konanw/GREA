"""The byte layer of FairyGUI packages: big-endian values, a shared string table and blocks divided into numbered segments.

The layout follows the open-source FairyGUI runtimes (MIT licence). Every segment has to be read to its last byte: a value
that is left over, or missing, means that the format is not the one this reader knows, and is recorded instead of guessed.
"""

import struct

MAGIC = b"FGUI"
VERSIONS = range(1, 8)  # 7 is the newest the open-source runtime distinguishes.


class FormatProblem(ValueError):
    """The bytes are not a FairyGUI package of a known version."""


class Reader:
    """A cursor over one range of the package."""

    def __init__(self, package, start, end):
        self.package, self.data, self.position, self.end = package, package.data, start, end

    def _take(self, layout, size):
        if self.position + size > self.end:
            raise FormatProblem(f"Data ends at {self.end}, {size} more bytes are needed at {self.position}")
        value = struct.unpack_from(layout, self.data, self.position)[0]
        self.position += size
        return value

    def byte(self):
        return self._take(">B", 1)

    def flag(self):
        return self._take(">B", 1) == 1

    def short(self):
        return self._take(">h", 2)

    def ushort(self):
        return self._take(">H", 2)

    def int(self):
        return self._take(">i", 4)

    def float(self):
        # Saved as 32-bit floats: 0.3 comes back as 0.30000001192092896.
        return float(f"{self._take('>f', 4):.7g}")

    def color(self):
        red, green, blue, alpha = (self.byte() for _ in range(4))
        return f"#{red:02x}{green:02x}{blue:02x}{alpha:02x}"

    def text(self):
        """A reference to the string table; None and the empty string have marks of their own."""
        index = self.ushort()
        if index == 65534:
            return None
        if index == 65533:
            return ""
        if index >= len(self.package.strings):
            raise FormatProblem(f"String {index} of {len(self.package.strings)} at {self.position - 2}")
        return self.package.strings[index]

    def texts(self, count):
        return [self.text() for _ in range(count)]

    def utf8(self, size=None):
        size = self.ushort() if size is None else size
        if size < 0 or self.position + size > self.end:
            raise FormatProblem(f"A text of {size} bytes at {self.position} goes beyond the end")
        value = bytes(self.data[self.position:self.position + size]).decode("utf-8", "replace")
        self.position += size
        return value

    def skip(self, size):
        if self.position + size > self.end:
            raise FormatProblem(f"Cannot skip {size} bytes at {self.position}")
        self.position += size

    def part(self, size, what):
        """The next bytes as a range of their own."""
        if size < 0 or self.position + size > self.end:
            raise FormatProblem(f"{what} of {size} bytes at {self.position} goes beyond the end")
        start = self.position
        self.position += size
        return start, self.position

    def block(self, size, what):
        return Block(self.package, *self.part(size, what), what)

    def rows(self, count, what, wide=False):
        """Rows that each begin with their own size. Returns a reader per row; what a row leaves unread is recorded."""
        for index in range(count):
            size = self.int() if wide else self.ushort()
            row = Reader(self.package, *self.part(size, what))
            yield row
            row.done(f"{what} {index}")

    def done(self, what):
        if self.position != self.end:
            self.package.odd(f"{what}: {self.end - self.position} bytes at {self.position} were not understood")


class Block:
    """A range that starts with a table of segments. Segments are optional and may be missing in older packages."""

    def __init__(self, package, start, end, what):
        self.package, self.start, self.end, self.what = package, start, end, what
        table = Reader(package, start, end)
        count, narrow = table.byte(), table.byte() == 1
        offsets = [table.short() if narrow else table.int() for _ in range(count)]
        if any(offset and not table.position - start <= offset <= end - start for offset in offsets):
            raise FormatProblem(f"Segment table of {what} at {start} points outside")
        self.offsets = offsets

    def limit(self, index):
        """Where a segment ends: at the next one, or at the end of the block. Of segments with the same start only the last holds bytes."""
        offset = self.offsets[index]
        return min((self.start + other for number, other in enumerate(self.offsets) if other > offset or other == offset and number > index), default=self.end)

    def has(self, index):
        """Segments can be missing, or present without a single byte."""
        return index < len(self.offsets) and self.offsets[index] > 0 and self.start + self.offsets[index] < self.limit(index)

    def read(self, index, parse, default=None):
        """Parse one segment and make sure that it was read completely."""
        if not self.has(index):
            return default
        reader = Reader(self.package, self.start + self.offsets[index], self.limit(index))
        value = parse(reader)
        reader.done(f"{self.what}, segment {index}")
        return value
