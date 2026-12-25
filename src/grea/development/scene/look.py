"""Materials, effects and the picture settings of a platform: what is drawn on top of the shapes."""
from pathlib import Path
import re

from .files import BEHAVIOUR, ENTRY, FIELD, LINK, MATERIAL, YAML, Unreadable, unquote

# Materials and shaders that come with Unity and let the background through, by file ID.
CLEAR_MATERIALS = {10301, 10754, 10770}
CLEAR_SHADERS = {200, 201, 202, 203, 204, 205, 206, 207, 208, 209, 210, 211, 30, 31, 32, 33, 34, 35, 10720, 10721, 10723, 10750, 10751, 10753, 10755, 10760, 10770, 10782, 10783}
QUEUE = re.compile(r"^  m_CustomRenderQueue: (-?\d+)", re.M)
SHADER = re.compile(rf"^  m_Shader: {LINK}", re.M)
MOTHER = re.compile(rf"^  m_Parent: {LINK}", re.M)
TEXTURE = re.compile(rf"^        m_Texture: {LINK}", re.M)
SURFACE = re.compile(r"^    - _Surface: ([\d.]+)", re.M)
TAGGED = re.compile(r"^    RenderType: (\w+)", re.M)
SHADER_QUEUE = re.compile(r'"Queue"\s*=\s*"(\w+)\s*(?:([+-])\s*(\d+))?"', re.I)
BLENDS = re.compile(r"^\s*Blend\s+(?!Off|One\s+Zero)", re.M | re.I)
PASS, MODE = re.compile(r"^\s*Pass\b", re.M), re.compile(r'"LightMode"\s*=\s*"(\w*)"', re.I)
# Passes the pipelines of Unity draw. A shader that has none of them only keeps a part of a mesh from being drawn.
DRAWN = {"always", "forwardbase", "deferred", "prepassbase", "prepassfinal", "vertex", "vertexlm", "srpdefaultunlit", "universalforward", "universalforwardonly",
         "universalgbuffer", "universal2d", "lightweightforward", "forward", "forwardonly", "gbuffer"}
THROWS = re.compile(r'"LightMode"\s*=\s*"ShadowCaster"|^\s*UsePass\s+"[^"]*ShadowCaster|^\s*Fallback\s+(?!Off)"', re.M | re.I)
GRAPH_SURFACE = re.compile(r'"m_SurfaceType":\s*(\d)')
QUEUES = {"background": 1000, "geometry": 2000, "alphatest": 2450, "geometrylast": 2500, "transparent": 3000, "overlay": 4000}
CLEAR_FROM = 2501
EFFECT_ON = re.compile(r"^  active: 1$", re.M)
CHANGED = re.compile(r"^    m_OverrideState: 1$", re.M)
FEATURES = re.compile(r"^  m_RendererFeatures:\n((?:  - .*\n)*)", re.M)
RENDERERS = re.compile(r"^  m_RendererDataList:\n((?:  - .*\n)*)", re.M)
PIPELINE = re.compile(rf"^  m_CustomRenderPipeline: {LINK}", re.M)
QUALITY_PLATFORM = {"Android": "Android", "iOS": "iPhone", "WebGL": "WebGL", "MiniGame": "WebGL", "Standalone": "Standalone"}


def _draws(text):
    modes = [name.lower() for name in MODE.findall(text)]
    return "UsePass" in text or "#pragma surface" in text or len(PASS.findall(text)) != len(modes) or not modes or any(name in DRAWN for name in modes)


class Look:
    def __init__(self, project):
        self.project, self.materials, self.shaders, self.profiles = project, {}, {}, {}

    # ---------- materials ----------

    def _shader(self, ident, guid):
        """(whether a shader is drawn among the clear things, whether it mixes with what is behind it, whether it can throw a shadow,
        whether it draws at all), as far as its source tells."""
        if guid is None or guid.startswith("0000000000000000"):
            return ident in CLEAR_SHADERS, True, True, True
        if guid not in self.shaders:
            path = self.project.path(guid)
            answer = False, True, True, True
            if path:
                text = (self.project.root / path).read_text(encoding="utf-8", errors="replace")
                if path.endswith(".shadergraph"):
                    surface = GRAPH_SURFACE.search(text)
                    answer = bool(surface and surface[1] == "1"), True, True, True
                else:
                    queue = SHADER_QUEUE.search(text)
                    move = int(queue[3]) * (1 if queue[2] == "+" else -1) if queue and queue[3] else 0
                    answer = bool(queue) and QUEUES.get(queue[1].lower(), 2000) + move >= CLEAR_FROM, bool(BLENDS.search(text)) or "Blend" not in text and "#pragma surface" in text, bool(THROWS.search(text)), _draws(text)
            self.shaders[guid] = answer
        return self.shaders[guid]

    def material(self, link, home):
        """{name, path, clear, textures} of a material. ``home`` is the file that points to it."""
        ident, guid = link
        if isinstance(ident, str):   # inside a model file
            path, name = ident.rsplit(":", 1)
            return dict(key=ident, name=Path(path).name if name == "None" else name, clear=False, textures=())
        if guid and guid.startswith("0000000000000000"):
            return dict(key=f"unity:{ident}", name="a material of Unity", clear=ident in CLEAR_MATERIALS, textures=())
        path = self.project.path(guid) if guid else home
        key = f"{path}:{ident}"
        if key not in self.materials:
            self.materials[key] = self._material(key, path, ident)
        return self.materials[key]

    def _material(self, key, path, ident, depth=0):
        name = Path(path).stem if path else "a missing material"
        row = dict(key=key, name=name, clear=False, textures=())
        if not path or Path(path).suffix.lower() in (".fbx", ".obj", ".gltf", ".glb"):
            return row
        try:
            body = next((body for kind, number, _, body in self.project.objects(path) if kind == MATERIAL and number == ident), None)
        except (Unreadable, OSError):
            body = None
        if body is None:
            self.project.problems.setdefault(path, "the material cannot be read")
            return row
        row["name"] = unquote(FIELD["m_Name"].search(body)[1]) or name
        textures = {self.project.path(guid) for _, guid in TEXTURE.findall(body) if guid} - {None}
        mother = MOTHER.search(body)
        if mother and mother[2] and depth < 10:
            above = self._material(key, self.project.path(mother[2]), int(mother[1]), depth + 1)
            textures |= set(above["textures"])
            row["clear"] = above["clear"]
        queue, shader, surface, tagged = QUEUE.search(body), SHADER.search(body), SURFACE.search(body), TAGGED.search(body)
        late, mixes, row["throws"], row["drawn"] = self._shader(int(shader[1]), shader[2] or None) if shader else (False, True, True, True)
        if queue and int(queue[1]) >= 0:
            row["clear"] = int(queue[1]) >= CLEAR_FROM
        elif surface:
            row["clear"] = float(surface[1]) == 1
        elif tagged:
            row["clear"] = tagged[1] == "Transparent"
        elif shader:
            row["clear"] = late
        row["late"], row["clear"] = row["clear"], row["clear"] and mixes   # some solid things are only drawn late, which costs nothing
        row["textures"] = tuple(sorted(textures))
        return row

    def solid(self):
        """Names of materials that are drawn among the clear things although their shader mixes nothing."""
        names = set()
        for guid, path in self.project.paths.items():
            if path.startswith("Assets/") and path.endswith(".mat"):
                row = self.material((2100000, guid), path)
                if row.get("late") and not row["clear"]:
                    names.add(row["name"])
        return sorted(names)

    # ---------- effects ----------

    def effects(self, tree, shown):
        """[(name of the object, effect)] of the volumes that are on in a scene."""
        found = []
        for row in tree.values():
            if row["kind"] == BEHAVIOUR and row.get("profile") and row["enabled"] and row["owner"] in shown and row.get("weight") != "0":
                found += [(shown[row["owner"]], name) for name in self._profile(row["profile"])]
        return found

    def _profile(self, guid):
        if guid not in self.profiles:
            path, names = self.project.path(guid), []
            try:
                rows = self.project.objects(path) if path else []
            except (Unreadable, OSError):
                rows = []
            for kind, _, _, body in rows:
                if kind == BEHAVIOUR and EFFECT_ON.search(body) and CHANGED.search(body):
                    names.append(unquote(FIELD["m_Name"].search(body)[1]))
            self.profiles[guid] = names
        return self.profiles[guid]

    # ---------- settings of the platform ----------

    def picture(self, platform):
        """What the quality level and the render pipeline of a platform switch on. ``known`` is False when they cannot be read."""
        settings = self.project.root / "ProjectSettings"
        try:
            quality, graphics = ((settings / name).read_text(encoding="utf-8", errors="replace") for name in ("QualitySettings.asset", "GraphicsSettings.asset"))
        except OSError:
            quality = graphics = ""
        levels = re.split(r"^  - serializedVersion: \d+\n", quality.split("m_PerPlatformDefaultQuality")[0], flags=re.M)[1:]
        chosen = re.search(rf"^    {QUALITY_PLATFORM[platform]}: (\d+)$", quality, re.M)
        if not levels:
            return dict(known=False, features=[], mainShadows=True, otherShadows=True)
        level = levels[min(int(chosen[1]) if chosen else 0, len(levels) - 1)]
        value = lambda name, text, instead=0: float(match[1]) if (match := re.search(rf"^\s+{name}: (-?[\d.]+)$", text, re.M)) else instead
        row = dict(known=True, quality=unquote(re.search(r"^    name: (.*)$", level, re.M)[1]), waitsForScreen=value("vSyncCount", level) > 0, features=[], pipeline=None)
        own, general = re.search(rf"^    customRenderPipeline: {LINK}", level, re.M), PIPELINE.search(graphics)
        guid = next((match[2] for match in (own, general) if match and match[2]), None)
        path = self.project.path(guid) if guid else None
        if not path:
            on = value("shadows", level) > 0
            return dict(row, mainShadows=on, otherShadows=on, shadowDistance=value("shadowDistance", level), samples=max(1, int(value("antiAliasing", level))))
        text = (self.project.root / path).read_text(encoding="utf-8", errors="replace")
        if not text.startswith(YAML) or "m_MainLightShadowsSupported" not in text:
            return dict(row, known=False, pipeline=path, mainShadows=True, otherShadows=True)
        renderers = RENDERERS.search(text)
        for _, renderer in ENTRY.findall(renderers[1]) if renderers else ():
            row["features"] += self._features(renderer)
        return dict(row, pipeline=path, mainShadows=value("m_MainLightShadowsSupported", text) == 1,
                    otherShadows=value("m_AdditionalLightShadowsSupported", text) == 1 and value("m_AdditionalLightsRenderingMode", text) == 1,
                    shadowDistance=value("m_ShadowDistance", text), samples=int(value("m_MSAA", text, 1)), highRange=value("m_SupportsHDR", text) == 1,
                    copiesDepth=value("m_RequireDepthTexture", text) == 1, copiesPicture=value("m_RequireOpaqueTexture", text) == 1, renderScale=value("m_RenderScale", text, 1))

    def _features(self, guid):
        path = self.project.path(guid)
        if not path:
            return []
        try:
            rows = {number: body for _, number, _, body in self.project.objects(path)}
        except (Unreadable, OSError):
            return []
        listed = [int(ident) for body in rows.values() for block in FEATURES.findall(body) for ident, _ in ENTRY.findall(block)]
        return [unquote(FIELD["m_Name"].search(rows[ident])[1]) for ident in listed if ident in rows and re.search(r"^  m_Active: 1$", rows[ident], re.M)]
