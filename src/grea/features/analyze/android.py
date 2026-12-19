"""Read Android package facts: the binary manifest, resource locales, signing certificates and DEX class names.

Only the fields an analysis reports are decoded. Every reader returns what it could read and raises ValueError on
malformed input; it never executes or modifies anything.
"""

import hashlib
import struct

ANDROID_NS = "http://schemas.android.com/apk/res/android"
# Attribute resource ids, used when an obfuscated manifest drops the attribute names.
ATTRIBUTE_IDS = {0x01010003: "name", 0x01010001: "label", 0x01010002: "icon", 0x0101021B: "versionCode",
                 0x0101021C: "versionName", 0x0101020C: "minSdkVersion", 0x01010270: "targetSdkVersion",
                 0x0101001E: "screenOrientation", 0x01010024: "value", 0x01010025: "resource"}
ORIENTATIONS = {0: "landscape", 1: "portrait", 2: "user", 3: "behind", 4: "sensor", 5: "nosensor", 6: "sensorLandscape", 7: "sensorPortrait",
                8: "reverseLandscape", 9: "reversePortrait", 10: "fullSensor", 11: "userLandscape", 12: "userPortrait",
                13: "fullUser", 14: "locked", -1: "unspecified", 0xFFFFFFFF: "unspecified"}
COMPONENTS = ("activity", "activity-alias", "service", "receiver", "provider")


def _string_pool(data, at):
    _, header, size = struct.unpack_from("<HHI", data, at)
    count, _, flags, strings, _ = struct.unpack_from("<IIIII", data, at + 8)
    utf8 = bool(flags & 0x100)
    offsets = struct.unpack_from(f"<{count}I", data, at + header)
    base, values = at + strings, []
    for offset in offsets:
        p = base + offset
        if utf8:
            p += 2 if data[p] & 0x80 else 1  # length in characters
            length = data[p]
            if length & 0x80:
                length = ((length & 0x7F) << 8) | data[p + 1]
                p += 1
            values.append(data[p + 1:p + 1 + length].decode("utf-8", errors="replace"))
        else:
            length = struct.unpack_from("<H", data, p)[0]
            if length & 0x8000:
                length = ((length & 0x7FFF) << 16) | struct.unpack_from("<H", data, p + 2)[0]
                p += 2
            values.append(data[p + 2:p + 2 + 2 * length].decode("utf-16-le", errors="replace"))
    return values, size


def _typed(kind, value, strings):
    if kind == 0x03:
        return strings[value] if value < len(strings) else None
    if kind == 0x12:
        return value != 0
    if kind in (0x10, 0x11):
        return value - (1 << 32) if value & 0x80000000 else value
    if kind == 0x01:
        return f"@0x{value:08x}"
    return value


def manifest(data):
    """Elements of a binary AndroidManifest.xml as (depth, tag, {attribute: value})."""
    if len(data) < 8 or struct.unpack_from("<H", data, 0)[0] != 0x0003:
        raise ValueError("not a binary Android XML document")
    at, strings, resource_ids, elements, depth = 8, [], [], [], 0
    end = min(len(data), struct.unpack_from("<I", data, 4)[0])
    while at + 8 <= end:
        kind, header, size = struct.unpack_from("<HHI", data, at)
        if size < 8:
            raise ValueError("invalid chunk size")
        if kind == 0x0001:
            strings, _ = _string_pool(data, at)
        elif kind == 0x0180:
            resource_ids = list(struct.unpack_from(f"<{(size - header) // 4}I", data, at + header))
        elif kind == 0x0102:
            ns, name, attribute_start, attribute_size, count = struct.unpack_from("<IIHHH", data, at + 16)
            attributes, p = {}, at + 16 + attribute_start
            for _ in range(count):
                _, attr_name, raw, _, _, kind_byte, value = struct.unpack_from("<IIIHBBI", data, p)
                key = strings[attr_name] if attr_name < len(strings) else ""
                if not key and attr_name < len(resource_ids):
                    key = ATTRIBUTE_IDS.get(resource_ids[attr_name], "")
                if key:
                    attributes[key] = (strings[raw] if raw != 0xFFFFFFFF and raw < len(strings)
                                       else _typed(kind_byte, value, strings))
                p += attribute_size
            elements.append((depth, strings[name] if name < len(strings) else "", attributes))
            depth += 1
        elif kind == 0x0103:
            depth -= 1
        at += size
    return elements


def manifest_facts(data):
    """The manifest values an analysis reports."""
    elements = manifest(data)
    facts = dict(package=None, versionCode=None, versionName=None, minSdk=None, targetSdk=None, permissions=[],
                 components=[], metaData=[], label=None, icon=None, orientations=[], launcher=None)
    current = None
    for depth, tag, attributes in elements:
        if tag == "manifest":
            facts.update(package=attributes.get("package"), versionCode=attributes.get("versionCode"),
                         versionName=attributes.get("versionName"), split=attributes.get("split"))
        elif tag == "uses-sdk":
            facts.update(minSdk=attributes.get("minSdkVersion"), targetSdk=attributes.get("targetSdkVersion"))
        elif tag in ("uses-permission", "uses-permission-sdk-23", "permission") and attributes.get("name"):
            if tag != "permission":
                facts["permissions"].append(str(attributes["name"]))
        elif tag == "application":
            facts.update(label=attributes.get("label"), icon=attributes.get("icon"))
        elif tag in COMPONENTS and attributes.get("name"):
            current = str(attributes["name"])
            facts["components"].append(dict(kind=tag, name=current))
            if "screenOrientation" in attributes:
                value = attributes["screenOrientation"]
                facts["orientations"].append(str(ORIENTATIONS.get(value, value)))
        elif tag == "meta-data" and attributes.get("name"):
            facts["metaData"].append(str(attributes["name"]))
        elif tag == "category" and attributes.get("name") == "android.intent.category.LAUNCHER" and current:
            facts["launcher"] = current
    facts["permissions"] = sorted(set(facts["permissions"]))
    return facts


def locales(data):
    """Locales of the resource table (resources.arsc), e.g. ``zh-CN``; the default configuration is left out."""
    if len(data) < 12 or struct.unpack_from("<H", data, 0)[0] != 0x0002:
        raise ValueError("not a resource table")
    found = set()

    def walk(start, end):
        at = start
        while at + 8 <= end:
            kind, header, size = struct.unpack_from("<HHI", data, at)
            if size < 8 or at + size > len(data):
                return
            if kind == 0x0200:
                walk(at + header, at + size)
            elif kind == 0x0201:
                config = at + 20
                language, country = data[config + 8:config + 10], data[config + 10:config + 12]
                code = _locale_part(language, "a")
                if code:
                    region = _locale_part(country, "0")
                    found.add(code + ("-" + region if region else ""))
            at += size
    _, header, size = struct.unpack_from("<HHI", data, 0)
    walk(header, min(size, len(data)))
    return sorted(found)


def _locale_part(raw, base):
    if raw == b"\0\0":
        return ""
    if raw[0] & 0x80:  # packed three-letter code
        first, second = raw[1], raw[0]
        letters = [first & 0x1F, ((first & 0xE0) >> 5) | ((second & 0x03) << 3), (second & 0x7C) >> 2]
        return "".join(chr(ord(base) + value) for value in letters)
    return raw.decode("ascii", errors="replace")


# -- signatures -----------------------------------------------------------------------------------------------------


def _tlv(data, at):
    tag, length, p = data[at], data[at + 1], at + 2
    if length & 0x80:
        count = length & 0x7F
        length = int.from_bytes(data[p:p + count], "big")
        p += count
    return tag, p, p + length


def pkcs7_certificates(data):
    """DER certificates of a v1 signature block (META-INF/*.RSA, *.DSA, *.EC)."""
    tag, start, end = _tlv(data, 0)
    if tag != 0x30:
        raise ValueError("not a PKCS#7 structure")
    _, oid_start, oid_end = _tlv(data, start)  # contentType
    tag, content, _ = _tlv(data, oid_end)
    if tag != 0xA0:
        raise ValueError("PKCS#7 without content")
    tag, signed, signed_end = _tlv(data, content)
    at, certificates = signed, []
    while at < signed_end:
        tag, inner, after = _tlv(data, at)
        if tag == 0xA0:
            p = inner
            while p < after:
                _, _, cert_end = _tlv(data, p)
                certificates.append(data[p:cert_end])
                p = cert_end
            break
        at = after
    return certificates


SCHEMES = {0x7109871A: "v2", 0xF05368C0: "v3", 0x1B93AD61: "v3.1"}


def _prefixed(data, at):
    length = struct.unpack_from("<I", data, at)[0]
    if at + 4 + length > len(data):
        raise ValueError("length prefix out of range")
    return data[at + 4:at + 4 + length], at + 4 + length


def signing_block(stream):
    """{scheme: [DER certificates]} from the APK signing block, or {} when the APK has none."""
    stream.seek(0, 2)
    size = stream.tell()
    tail = min(size, 65536 + 22)
    stream.seek(size - tail)
    end = stream.read(tail)
    position = end.rfind(b"PK\x05\x06")
    if position < 0:
        return {}
    directory = struct.unpack_from("<I", end, position + 16)[0]
    if directory < 32:
        return {}
    stream.seek(directory - 24)
    footer = stream.read(24)
    if footer[8:] != b"APK Sig Block 42":
        return {}
    block_size = struct.unpack_from("<Q", footer, 0)[0]
    if block_size > directory or block_size > 64 * 1024 * 1024:
        raise ValueError("signing block size out of range")
    stream.seek(directory - block_size - 8)
    block = stream.read(block_size + 8)
    found, at = {}, 8
    while at + 12 <= len(block) - 24:
        length, identifier = struct.unpack_from("<QI", block, at)
        value = block[at + 12:at + 8 + length]
        at += 8 + length
        if identifier not in SCHEMES:
            continue
        certificates = []
        signers, _ = _prefixed(value, 0)
        p = 0
        while p < len(signers):
            signer, p = _prefixed(signers, p)
            signed, _ = _prefixed(signer, 0)
            _, q = _prefixed(signed, 0)  # digests
            certs, _ = _prefixed(signed, q)
            r = 0
            while r < len(certs):
                cert, r = _prefixed(certs, r)
                certificates.append(cert)
        found[SCHEMES[identifier]] = certificates
    return found


def fingerprint(certificate):
    return hashlib.sha256(certificate).hexdigest()


# -- DEX ------------------------------------------------------------------------------------------------------------


def _uleb(data, at):
    value = shift = 0
    while True:
        byte = data[at]
        at += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, at
        shift += 7


def dex_defined(data):
    """Number of classes a DEX file defines."""
    return struct.unpack_from("<I", data, 0x60)[0] if data.startswith(b"dex\n") and len(data) >= 0x70 else 0


def dex_classes(data):
    """Dotted names of the types a DEX file refers to (``com.example.Name``)."""
    if not data.startswith(b"dex\n"):
        raise ValueError("not a DEX file")
    string_count, string_offset, type_count, type_offset = struct.unpack_from("<IIII", data, 0x38)
    if string_offset + 4 * string_count > len(data) or type_offset + 4 * type_count > len(data):
        raise ValueError("DEX tables out of range")
    names = []
    for index in range(type_count):
        string = struct.unpack_from("<I", data, type_offset + 4 * index)[0]
        if string >= string_count:
            continue
        at = struct.unpack_from("<I", data, string_offset + 4 * string)[0]
        length, at = _uleb(data, at)
        raw = data[at:data.index(b"\0", at)]
        text = raw.decode("utf-8", errors="replace")
        if text.startswith("L") and text.endswith(";"):
            names.append(text[1:-1].replace("/", "."))
    return names
