// Effects and particles: twice the picture, the vertex color and a tint, so that a tint of one half is neutral.
Shader "Game/Effect/Tinted"
{
    Properties
    {
        _MainTex ("Texture", 2D) = "white" {}
        [HDR] _TintColor ("Tint", Color) = (0.5, 0.5, 0.5, 0.5)
        [Toggle] _FogToBlack ("Fog to black", Float) = 0
        [Enum(UnityEngine.Rendering.BlendMode)] _SrcBlend ("Source", Float) = 5
        [Enum(UnityEngine.Rendering.BlendMode)] _DstBlend ("Destination", Float) = 1
        [Enum(UnityEngine.Rendering.BlendMode)] _SrcBlendAlpha ("Source alpha", Float) = 5
        [Enum(UnityEngine.Rendering.BlendMode)] _DstBlendAlpha ("Destination alpha", Float) = 1
        [Enum(UnityEngine.Rendering.CullMode)] _Cull ("Cull", Float) = 0
        [Enum(UnityEngine.Rendering.CompareFunction)] _ZTest ("Depth test", Float) = 4
        [Toggle] _ZWrite ("Depth write", Float) = 0
    }
    SubShader
    {
        Tags { "Queue" = "Transparent" "RenderType" = "Transparent" "PreviewType" = "Plane" }
        Pass
        {
            Blend [_SrcBlend] [_DstBlend], [_SrcBlendAlpha] [_DstBlendAlpha]
            Cull [_Cull]
            ZTest [_ZTest]
            ZWrite [_ZWrite]

            CGPROGRAM
            #pragma vertex vert
            #pragma fragment frag
            #pragma multi_compile_fog
            #include "UnityCG.cginc"

            sampler2D _MainTex;
            float4 _MainTex_ST;
            half4 _TintColor;
            half _FogToBlack;

            struct Input { float4 vertex : POSITION; float2 uv : TEXCOORD0; half4 color : COLOR; };
            struct Varyings { float4 position : SV_POSITION; float2 uv : TEXCOORD0; half4 color : COLOR; UNITY_FOG_COORDS(1) };

            Varyings vert(Input v)
            {
                Varyings o;
                o.position = UnityObjectToClipPos(v.vertex);
                o.uv = TRANSFORM_TEX(v.uv, _MainTex);
                o.color = v.color;
                UNITY_TRANSFER_FOG(o, o.position);
                return o;
            }

            half4 frag(Varyings i) : SV_Target
            {
                half4 color = saturate(2 * tex2D(_MainTex, i.uv) * _TintColor * i.color);
                UNITY_APPLY_FOG_COLOR(i.fogCoord, color, lerp(unity_FogColor, half4(0, 0, 0, 0), _FogToBlack));
                return color;
            }
            ENDCG
        }
    }
}
