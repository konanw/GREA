using System;
using System.Collections.Generic;
using TMPro;
using UnityEngine;
using UnityEngine.TextCore.LowLevel;
using UnityEngine.UI;

namespace Grea
{
    // Keep the source Text as the layout and scripting component. Its presentation
    // uses the same face in a distance atlas so the stroke follows the glyph contour.
    [ExecuteAlways, DisallowMultipleComponent]
    public sealed class CreatorOutlineText : BaseMeshEffect
    {
        const string FaceName = "Outlined text";
        const int PointSize = 72;
        const int AtlasPadding = 26;
        const int AtlasSize = 2048;
        static readonly Dictionary<Font,TMP_FontAsset> faces = new Dictionary<Font,TMP_FontAsset>();
        static readonly Dictionary<string,TMP_FontAsset> systemFaces = new Dictionary<string,TMP_FontAsset>();
        static readonly Dictionary<TMP_FontAsset,Font> sources = new Dictionary<TMP_FontAsset,Font>();
        static readonly HashSet<uint> missingGlyphs = new HashSet<uint>();
        static string[] systemPaths;

        [SerializeField] Color32 ink;
        [SerializeField] float radius;
        Text source;
        TextMeshProUGUI face;
        NativeStaticTextOutline stroke;
        Font lastFont;
        string lastText;

        internal void Configure(float width,Color32 color)
        {
            radius = width;
            ink = color;
            enabled = true;
            if (face) Sync();
        }

        // The stroke is drawn with the first texture of a font asset. A full one is continued by a further asset of the same
        // font, which the text uses as a fallback, instead of by a second texture the stroke would not see.
        static TMP_FontAsset CreatePage(Font font)
        {
            var page = TMP_FontAsset.CreateFontAsset(font,PointSize,AtlasPadding,GlyphRenderMode.SDFAA,AtlasSize,AtlasSize);
            if (page) { Prepare(page); page.name = font.name; }
            return page;
        }

        // TMP's bold widens a glyph by a part of the atlas padding, and means the usual padding of a tenth of the size.
        static void Prepare(TMP_FontAsset page)
        {
            page.isMultiAtlasTexturesEnabled = false;
            var bold = page.boldStyle * (page.faceInfo.pointSize * .1f + 1f) / (page.atlasPadding + 1f);
            page.boldStyle = Mathf.Min(page.boldStyle,bold);
            if (page.material && page.material.HasProperty(ShaderUtilities.ID_WeightBold))
                page.material.SetFloat(ShaderUtilities.ID_WeightBold,page.boldStyle);
        }

        // Many installed faces carry a few Han characters only; the ones made for Chinese come first.
        static readonly string[] hanFaces = {"PingFang","Hiragino Sans GB","STHeiti","msyh","NotoSansCJK","NotoSansSC","SourceHanSans","DroidSansFallback"};
        static string[] InstalledFaces()
        {
            var paths = Font.GetPathsToOSFonts();
            int Rank(string path)
            {
                int at = Array.FindIndex(hanFaces,name => path.IndexOf(name,StringComparison.OrdinalIgnoreCase) >= 0);
                return at < 0 ? hanFaces.Length : at;
            }
            return System.Linq.Enumerable.ToArray(System.Linq.Enumerable.OrderBy(paths,Rank));
        }

        static TMP_FontAsset NextPage(TMP_FontAsset font,uint code,string character)
        {
            if (!sources.TryGetValue(font,out var source) || FontEngine.LoadFontFace(source,PointSize) != FontEngineError.Success ||
                !FontEngine.TryGetGlyphIndex(code,out uint index) || index == 0) return null;
            var page = CreatePage(source);
            return page && page.HasCharacters(character,out _,false,true) ? page : null;
        }

        static TMP_FontAsset CreateFace(Font font)
        {
            if (faces.TryGetValue(font,out var cached)) return cached;
            TMP_FontAsset created = null;
            if (FontEngine.LoadFontFace(font,PointSize) == FontEngineError.Success)
                created = CreatePage(font);
            else {
                // Unity's dynamic OS Font can render without an embedded font file.
                foreach (string family in font.fontNames) {
                    created = TMP_FontAsset.CreateFontAsset(family,"Regular",PointSize);
                    if (created) break;
                }
            }
            if (created) {
                created.name = font.name;
                created.fallbackFontAssetTable = new List<TMP_FontAsset>();
            }
            faces[font] = created;
            if (created) sources[created] = font;
            return created;
        }

        // Prefer the exported face and configured TMP fallbacks. Resolve genuinely
        // missing glyphs from installed faces once, without shipping OS font files.
        static void AddFallbacks(TMP_FontAsset font,string text)
        {
            if (String.IsNullOrEmpty(text) || font.HasCharacters(text,out uint[] missing,true,true)) return;
            foreach (uint code in missing) {
                if (code < 32 || code == 0x200b || missingGlyphs.Contains(code)) continue;
                var character = Char.ConvertFromUtf32((int)code);
                if (font.HasCharacters(character,out _,true,true)) continue;
                var fallback = NextPage(font,code,character);
                if (fallback) { font.fallbackFontAssetTable.Insert(0,fallback); continue; }
                foreach (var pair in systemFaces)
                    if (pair.Value && pair.Value.HasCharacters(character,out _,false,true)) { fallback = pair.Value; break; }
                if (!fallback) {
                    if (systemPaths == null) systemPaths = InstalledFaces();
                    foreach (string path in systemPaths) {
                        if (FontEngine.LoadFontFace(path,PointSize) != FontEngineError.Success ||
                            !FontEngine.TryGetGlyphIndex(code,out uint index) || index == 0) continue;
                        fallback = TMP_FontAsset.CreateFontAsset(path,0,PointSize,AtlasPadding,GlyphRenderMode.SDFAA,AtlasSize,AtlasSize);
                        if (!fallback) continue;
                        Prepare(fallback);
                        fallback.name = fallback.faceInfo.familyName;
                        systemFaces[path] = fallback;
                        break;
                    }
                }
                if (fallback) {
                    if (!font.fallbackFontAssetTable.Contains(fallback)) font.fallbackFontAssetTable.Add(fallback);
                } else missingGlyphs.Add(code);
            }
        }

        protected override void OnEnable()
        {
            source = GetComponent<Text>();
            base.OnEnable();
        }

        protected override void OnDisable()
        {
            if (face) {
                face.gameObject.SetActive(false);
                if (Application.isPlaying) Destroy(face.gameObject); else DestroyImmediate(face.gameObject);
            }
            face = null; stroke = null; lastFont = null; lastText = null;
            base.OnDisable();
        }

        void LateUpdate() => Sync();

        // A copy of a node brings a copy of the drawn text along.
        void Adopt()
        {
            foreach (Transform child in transform) {
                if (child.name != FaceName || !child.TryGetComponent<NativeStaticTextOutline>(out var drawn)) continue;
                child.gameObject.hideFlags = HideFlags.DontSave;
                stroke = drawn; face = child.GetComponent<TextMeshProUGUI>();
                source.SetVerticesDirty();
                return;
            }
        }

        void Sync()
        {
            if (!source || !source.isActiveAndEnabled || !source.font || !gameObject.scene.IsValid()) {
                if (face) face.enabled = false;
                return;
            }
            var font = CreateFace(source.font);
            if (!font) {
                if (face && face.enabled) { face.enabled = false; source.SetVerticesDirty(); }
                return;
            }
            if (!face) Adopt();
            if (!face) {
                var child = new GameObject(FaceName,typeof(RectTransform));
                child.hideFlags = HideFlags.DontSave;
                child.layer = gameObject.layer;
                var rect = (RectTransform)child.transform;
                rect.SetParent(transform,false);
                rect.anchorMin = Vector2.zero; rect.anchorMax = Vector2.one;
                rect.pivot = source.rectTransform.pivot;
                rect.offsetMin = rect.offsetMax = Vector2.zero;
                child.AddComponent<LayoutElement>().ignoreLayout = true;
                face = child.AddComponent<TextMeshProUGUI>();
                face.raycastTarget = false;
                stroke = child.AddComponent<NativeStaticTextOutline>();
                source.SetVerticesDirty();
            }
            face.enabled = true;
            if (lastFont != source.font || lastText != source.text) {
                AddFallbacks(font,source.text);
                lastFont = source.font; lastText = source.text;
            }
            face.font = font; face.text = source.text; face.fontSize = source.fontSize;
            face.fontStyle = (FontStyles)source.fontStyle;
            face.color = source.color; face.richText = source.supportRichText; face.maskable = source.maskable;
            face.horizontalAlignment = alignX[(int)source.alignment % 3];
            face.verticalAlignment = alignY[(int)source.alignment / 3];
            face.textWrappingMode = source.horizontalOverflow == HorizontalWrapMode.Wrap ? TextWrappingModes.Normal : TextWrappingModes.NoWrap;
            face.overflowMode = source.verticalOverflow == VerticalWrapMode.Overflow ? TextOverflowModes.Overflow : TextOverflowModes.Truncate;
            face.enableAutoSizing = source.resizeTextForBestFit;
            face.fontSizeMin = source.resizeTextMinSize; face.fontSizeMax = source.resizeTextMaxSize;
            // TMP line spacing is expressed in font units, scaled to the label size.
            face.lineSpacing = (source.lineSpacing - 1f) * font.faceInfo.lineHeight;
            if (!stroke.UsesPairedRendering || stroke.SourceOutlineWidth != radius || !((Color32)stroke.SourceOutlineColor).Equals(ink))
                stroke.ConfigurePaired(face,radius,ink,null);
        }

        static readonly HorizontalAlignmentOptions[] alignX = {
            HorizontalAlignmentOptions.Left, HorizontalAlignmentOptions.Center, HorizontalAlignmentOptions.Right
        };
        static readonly VerticalAlignmentOptions[] alignY = {
            VerticalAlignmentOptions.Top, VerticalAlignmentOptions.Middle, VerticalAlignmentOptions.Bottom
        };

        public override void ModifyMesh(VertexHelper mesh)
        {
            if (IsActive() && face && face.enabled) mesh.Clear();
        }
    }
}
