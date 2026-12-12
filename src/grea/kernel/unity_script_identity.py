"""Unity script identities of MonoBehaviours compiled into a managed plugin DLL.

A component whose script lives in a DLL is referenced as `{fileID: F, guid: <DLL .meta GUID>, type: 3}`, where
F is the first four bytes (little-endian, signed) of MD4("s\\0\\0\\0" + namespace + name). MD4 is computed here
because hashlib only offers it when the OpenSSL legacy provider is loaded.
"""
import struct


def _md4(data):
    def rol(x, n):
        x &= 0xffffffff
        return ((x << n) | (x >> (32 - n))) & 0xffffffff
    message = bytearray(data)
    length = (8 * len(message)) & 0xffffffffffffffff
    message.append(0x80)
    while len(message) % 64 != 56:
        message.append(0)
    message += struct.pack('<Q', length)
    a, b, c, d = 0x67452301, 0xefcdab89, 0x98badcfe, 0x10325476
    f = lambda x, y, z: (x & y) | (~x & z)
    g = lambda x, y, z: (x & y) | (x & z) | (y & z)
    h = lambda x, y, z: x ^ y ^ z
    for block in range(0, len(message), 64):
        x = struct.unpack('<16I', message[block:block+64])
        aa, bb, cc, dd = a, b, c, d
        for k in range(16):
            s = (3, 7, 11, 19)[k % 4]
            a, b, c, d = d, rol(a + f(b, c, d) + x[k], s), b, c
        for k in range(16):
            s = (3, 5, 9, 13)[k % 4]
            i = (0, 4, 8, 12, 1, 5, 9, 13, 2, 6, 10, 14, 3, 7, 11, 15)[k]
            a, b, c, d = d, rol(a + g(b, c, d) + x[i] + 0x5a827999, s), b, c
        for k in range(16):
            s = (3, 9, 11, 15)[k % 4]
            i = (0, 8, 4, 12, 2, 10, 6, 14, 1, 9, 5, 13, 3, 11, 7, 15)[k]
            a, b, c, d = d, rol(a + h(b, c, d) + x[i] + 0x6ed9eba1, s), b, c
        a, b, c, d = (a + aa) & 0xffffffff, (b + bb) & 0xffffffff, (c + cc) & 0xffffffff, (d + dd) & 0xffffffff
    return struct.pack('<4I', a, b, c, d)


def plugin_script_file_id(namespace, name):
    """Local file identifier of a MonoScript compiled into a managed plugin assembly."""
    return struct.unpack('<i', _md4(('s\0\0\0' + (namespace or '') + name).encode('utf-8'))[:4])[0]
