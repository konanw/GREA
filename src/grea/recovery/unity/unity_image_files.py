"""Write the textures of Unity bundles as PNG files, each of them once.

Textures are decoded one at a time and let go. Before a native decoder sees one, its length is checked against its size
and format. A texture that cannot be written is remembered with the reason, so it is neither tried nor reported twice.
"""
from pathlib import Path

from grea.kernel import unity_texture_data
from grea.recovery.unity.unity_export_names import Names

DIRECTORY = "images"


class TextureError(ValueError):
    """The texture cannot be exported; the message says why."""


def decode(texture):
    """The picture of one ``Texture2D``, upright; raises TextureError before a native decoder sees damaged data."""
    from UnityPy.export.Texture2DConverter import parse_image_data

    width, height, number = texture.m_Width, texture.m_Height, int(texture.m_TextureFormat)
    data = texture.get_image_data()
    reason = unity_texture_data.problem(data, width, height, number)
    if reason:
        raise TextureError(reason)
    owner = texture.object_reader
    image = parse_image_data(data, width, height, number, owner.version, owner.platform, texture.m_PlatformBlob)
    return image if image.mode in ("L", "RGB", "RGBA") else image.convert("RGBA")


def save(image, target):
    """Write a PNG; half a file is not left behind."""
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        image.save(target, format="PNG")
    except BaseException:
        target.unlink(missing_ok=True)
        raise


class ImageFiles:
    def __init__(self, output):
        self._output = Path(output)
        self._names, self._results = Names(), {}
        self.written, self.failed = [], []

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
        image = decode(texture)
        relative = self._names.path(DIRECTORY, texture.m_Name, ".png", "texture")
        save(image, self._output / relative)
        self.written.append(dict(file=relative, name=texture.m_Name, source=source, width=texture.m_Width,
                                 height=texture.m_Height, format=int(texture.m_TextureFormat)))
        return relative
