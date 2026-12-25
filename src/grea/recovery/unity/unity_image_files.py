"""Write the textures of Unity bundles as PNG files, each of them once.

Textures are decoded one at a time and let go. Before a native decoder sees one, its length is checked against its size
and format. A texture that cannot be written is remembered with the reason, so it is neither tried nor reported twice.
"""
import re
from pathlib import Path

from grea.kernel import unity_texture_data

DIRECTORY = "images"
_UNSAFE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_RESERVED = re.compile(r"(con|prn|aux|nul|com\d|lpt\d)(\..*)?", re.IGNORECASE)
_LONGEST = 60  # characters, which leaves room in the 255 bytes of a file name for any script and a number


class TextureError(ValueError):
    """The texture cannot be exported; the message says why."""


class ImageFiles:
    def __init__(self, output):
        self._output = Path(output)
        self._used, self._results = set(), {}
        self.written, self.failed = [], []

    def _name(self, name):
        stem = _UNSAFE.sub("_", name)[:_LONGEST].strip(" .") or "texture"
        stem = "_" + stem if _RESERVED.fullmatch(stem) else stem
        candidate, number = stem, 2
        while candidate.casefold() in self._used:
            candidate, number = f"{stem}-{number}", number + 1
        return candidate

    def write(self, reader, source):
        """The path below the output directory of one ``Texture2D``; raises TextureError when it has none."""
        key = source, reader.assets_file.name, reader.path_id
        if key not in self._results:
            name = ""
            try:
                if reader.type.name != "Texture2D":
                    raise TextureError(f"a {reader.type.name} is not exported")
                texture = reader.read()
                name = texture.m_Name
                self._results[key] = self._save(texture, source)
            except Exception as error:  # noqa: BLE001 - one bad texture is reported; everything else still exports
                reason = str(error)[:200] if isinstance(error, TextureError) else f"{type(error).__name__}: {str(error)[:160]}"
                self._results[key] = TextureError(reason)
                self.failed.append(dict(source=source, name=name, reason=reason))
        result = self._results[key]
        if isinstance(result, TextureError):
            raise result
        return result

    def _save(self, texture, source):
        from UnityPy.export.Texture2DConverter import parse_image_data

        width, height, number = texture.m_Width, texture.m_Height, int(texture.m_TextureFormat)
        data = texture.get_image_data()
        reason = unity_texture_data.problem(data, width, height, number)
        if reason:
            raise TextureError(reason)
        owner = texture.object_reader
        image = parse_image_data(data, width, height, number, owner.version, owner.platform, texture.m_PlatformBlob)
        if image.mode not in ("L", "RGB", "RGBA"):
            image = image.convert("RGBA")
        name = self._name(texture.m_Name)
        relative = f"{DIRECTORY}/{name}.png"
        target = self._output / relative
        target.parent.mkdir(exist_ok=True)
        try:
            image.save(target, format="PNG")
        except BaseException:
            target.unlink(missing_ok=True)
            raise
        self._used.add(name.casefold())
        self.written.append(dict(file=relative, name=texture.m_Name, source=source, width=width, height=height, format=number))
        return relative
