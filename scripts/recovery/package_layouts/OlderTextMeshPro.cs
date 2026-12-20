// Serialized fields of public TextMesh Pro classes as com.unity.textmeshpro 3.0 declared them.
// Only names, types and order matter: a Player records a hash of them for every class.
using System;
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.TextCore;
using SF = UnityEngine.SerializeField;

namespace TMPro
{
    public class TMP_SpriteAsset : ScriptableObject { }
    public class TMP_StyleSheet : ScriptableObject { }
    public class TMP_ColorGradient : ScriptableObject { }
    [Serializable] public struct VertexGradient { public Color topLeft, topRight, bottomLeft, bottomRight; }

    public class TMP_Text : UnityEngine.UI.MaskableGraphic
    {
        [SF] protected string m_text;
        [SF] bool m_isRightToLeft;
        [SF] TMP_FontAsset m_fontAsset;
        [SF] Material m_sharedMaterial;
        [SF] Material[] m_fontSharedMaterials;
        [SF] Material m_fontMaterial;
        [SF] Material[] m_fontMaterials;
        [SF] Color32 m_fontColor32;
        [SF] Color m_fontColor;
        [SF] bool m_enableVertexGradient;
        [SF] int m_colorMode;
        [SF] VertexGradient m_fontColorGradient;
        [SF] TMP_ColorGradient m_fontColorGradientPreset;
        [SF] TMP_SpriteAsset m_spriteAsset;
        [SF] bool m_tintAllSprites;
        [SF] TMP_StyleSheet m_StyleSheet;
        [SF] int m_TextStyleHashCode;
        [SF] bool m_overrideHtmlColors;
        [SF] Color32 m_faceColor;
        [SF] float m_fontSize, m_fontSizeBase;
        [SF] int m_fontWeight;
        [SF] bool m_enableAutoSizing;
        [SF] float m_fontSizeMin, m_fontSizeMax;
        [SF] int m_fontStyle, m_HorizontalAlignment, m_VerticalAlignment, m_textAlignment;
        [SF] float m_characterSpacing, m_wordSpacing, m_lineSpacing, m_lineSpacingMax, m_paragraphSpacing, m_charWidthMaxAdj;
        [SF] bool m_enableWordWrapping;
        [SF] float m_wordWrappingRatios;
        [SF] int m_overflowMode;
        [SF] TMP_Text m_linkedTextComponent, parentLinkedComponent;
        [SF] bool m_enableKerning, m_enableExtraPadding, checkPaddingRequired, m_isRichText, m_parseCtrlCharacters;
        [SF] bool m_isOrthographic, m_isCullingEnabled;
        [SF] int m_horizontalMapping, m_verticalMapping;
        [SF] float m_uvLineOffset;
        [SF] int m_geometrySortingOrder;
        [SF] bool m_IsTextObjectScaleStatic, m_VertexBufferAutoSizeReduction, m_useMaxVisibleDescender;
        [SF] int m_pageToDisplay;
        [SF] Vector4 m_margin;
        [SF] bool m_isUsingLegacyAnimationComponent, m_isVolumetricText;
    }

    public class TextMeshProUGUI : TMP_Text
    {
        [SF] bool m_hasFontAssetChanged;
        [SF] Material m_baseMaterial;
        [SF] Vector4 m_maskOffset;
    }

    public class TMP_Settings : ScriptableObject
    {
        [SF] bool m_enableWordWrapping, m_enableKerning, m_enableExtraPadding, m_enableTintAllSprites;
        [SF] bool m_enableParseEscapeCharacters, m_EnableRaycastTarget, m_GetFontFeaturesAtRuntime;
        [SF] int m_missingGlyphCharacter;
        [SF] bool m_warningsDisabled;
        [SF] TMP_FontAsset m_defaultFontAsset;
        [SF] string m_defaultFontAssetPath;
        [SF] float m_defaultFontSize, m_defaultAutoSizeMinRatio, m_defaultAutoSizeMaxRatio;
        [SF] Vector2 m_defaultTextMeshProTextContainerSize, m_defaultTextMeshProUITextContainerSize;
        [SF] bool m_autoSizeTextContainer, m_IsTextObjectScaleStatic;
        [SF] List<TMP_FontAsset> m_fallbackFontAssets;
        [SF] bool m_matchMaterialPreset;
        [SF] TMP_SpriteAsset m_defaultSpriteAsset;
        [SF] string m_defaultSpriteAssetPath;
        [SF] bool m_enableEmojiSupport;
        [SF] uint m_MissingCharacterSpriteUnicode;
        [SF] string m_defaultColorGradientPresetsPath;
        [SF] TMP_StyleSheet m_defaultStyleSheet;
        [SF] string m_StyleSheetsResourcePath;
        [SF] TextAsset m_leadingCharacters, m_followingCharacters;
        [SF] bool m_UseModernHangulLineBreakingRules;
    }

    [Serializable] public class TMP_TextElement { [SF] protected byte m_ElementType; [SF] uint m_Unicode, m_GlyphIndex; [SF] float m_Scale; }
    [Serializable] public class TMP_Character : TMP_TextElement { }
    [Serializable] public class TMP_Glyph { public int id; public float x, y, width, height, xOffset, yOffset, xAdvance, scale; }
    [Serializable] public struct GlyphValueRecord_Legacy { public float xPlacement, yPlacement, xAdvance, yAdvance; }
    [Serializable] public struct TMP_GlyphValueRecord { [SF] float m_XPlacement, m_YPlacement, m_XAdvance, m_YAdvance; }
    [Serializable] public struct TMP_GlyphAdjustmentRecord { [SF] uint m_GlyphIndex; [SF] TMP_GlyphValueRecord m_GlyphValueRecord; }
    [Serializable] public struct TMP_FontWeightPair { public TMP_FontAsset regularTypeface, italicTypeface; }

    [Serializable]
    public class KerningPair
    {
        [SF] uint m_FirstGlyph; [SF] GlyphValueRecord_Legacy m_FirstGlyphAdjustments;
        [SF] uint m_SecondGlyph; [SF] GlyphValueRecord_Legacy m_SecondGlyphAdjustments;
        public float xOffset; [SF] bool m_IgnoreSpacingAdjustments;
    }

    [Serializable] public class KerningTable { public List<KerningPair> kerningPairs; }

    [Serializable]
    public class TMP_GlyphPairAdjustmentRecord
    {
        [SF] TMP_GlyphAdjustmentRecord m_FirstAdjustmentRecord, m_SecondAdjustmentRecord; [SF] int m_FeatureLookupFlags;
    }

    [Serializable] public class TMP_FontFeatureTable { [SF] List<TMP_GlyphPairAdjustmentRecord> m_GlyphPairAdjustmentRecords; }

    // The engine's own FaceInfo of that time; its point size has since become a fraction.
    [Serializable]
    public struct FaceInfo
    {
        [SF] int m_FaceIndex; [SF] string m_FamilyName, m_StyleName; [SF] int m_PointSize; [SF] float m_Scale; [SF] int m_UnitsPerEM;
        [SF] float m_LineHeight, m_AscentLine, m_CapLine, m_MeanLine, m_Baseline, m_DescentLine, m_SuperscriptOffset, m_SuperscriptSize;
        [SF] float m_SubscriptOffset, m_SubscriptSize, m_UnderlineOffset, m_UnderlineThickness, m_StrikethroughOffset;
        [SF] float m_StrikethroughThickness, m_TabWidth;
    }

    [Serializable]
    public class FaceInfo_Legacy
    {
        public string Name; public float PointSize, Scale; public int CharacterCount;
        public float LineHeight, Baseline, Ascender, CapHeight, Descender, CenterLine, SuperscriptOffset, SubscriptOffset, SubSize;
        public float Underline, UnderlineThickness, strikethrough, strikethroughThickness, TabWidth, Padding, AtlasWidth, AtlasHeight;
    }

    [Serializable]
    public struct FontAssetCreationSettings
    {
        public string sourceFontFileName, sourceFontFileGUID;
        public int pointSizeSamplingMode, pointSize, padding, packingMode, atlasWidth, atlasHeight, characterSetSelectionMode;
        public string characterSequence, referencedFontAssetGUID, referencedTextAssetGUID;
        public int fontStyle; public float fontStyleModifier; public int renderMode; public bool includeFontFeatures;
    }

    public class TMP_Asset : ScriptableObject { public int hashCode; public Material material; public int materialHashCode; }

    public class TMP_FontAsset : TMP_Asset
    {
        [SF] string m_Version, m_SourceFontFileGUID;
        [SF] Font m_SourceFontFile;
        [SF] int m_AtlasPopulationMode;
        [SF] FaceInfo m_FaceInfo;
        [SF] List<Glyph> m_GlyphTable;
        [SF] List<TMP_Character> m_CharacterTable;
        [SF] Texture2D[] m_AtlasTextures;
        [SF] int m_AtlasTextureIndex;
        [SF] bool m_IsMultiAtlasTexturesEnabled, m_ClearDynamicDataOnBuild;
        [SF] List<GlyphRect> m_UsedGlyphRects, m_FreeGlyphRects;
        [SF] FaceInfo_Legacy m_fontInfo;
        public Texture2D atlas;
        [SF] int m_AtlasWidth, m_AtlasHeight, m_AtlasPadding, m_AtlasRenderMode;
        [SF] List<TMP_Glyph> m_glyphInfoList;
        [SF] KerningTable m_KerningTable;
        [SF] TMP_FontFeatureTable m_FontFeatureTable;
        [SF] List<TMP_FontAsset> fallbackFontAssets, m_FallbackFontAssetTable;
        [SF] FontAssetCreationSettings m_CreationSettings;
        [SF] TMP_FontWeightPair[] m_FontWeightTable, fontWeights;
        public float normalStyle, normalSpacingOffset, boldStyle, boldSpacing;
        public byte italicStyle, tabSize;
    }
}
