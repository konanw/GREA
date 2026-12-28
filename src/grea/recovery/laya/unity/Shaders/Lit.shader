// A textured surface with one sun and flat ambient light, or with baked light when the scene has it.
Shader "Game/World/Lit"
{
    Properties
    {
        _MainTex ("Texture", 2D) = "white" {}
        _Color ("Color", Color) = (1, 1, 1, 1)
        _Intensity ("Intensity", Float) = 1
        _Cutoff ("Cutoff", Range(0, 1)) = 0.5
        [Toggle] _Clip ("Clip", Float) = 0
        [Toggle] _VertexColor ("Vertex color", Float) = 0
        [Toggle] _Lighting ("Lighting", Float) = 1
        [NoScaleOffset] _BakedLight ("Baked light", 2D) = "black" {}
        [HideInInspector] _BakedLight_ST ("Baked light place", Vector) = (1, 1, 0, 0)
        [HideInInspector] _HasBakedLight ("Has baked light", Float) = 0
        [Enum(UnityEngine.Rendering.BlendMode)] _SrcBlend ("Source", Float) = 1
        [Enum(UnityEngine.Rendering.BlendMode)] _DstBlend ("Destination", Float) = 0
        [Enum(UnityEngine.Rendering.BlendMode)] _SrcBlendAlpha ("Source alpha", Float) = 1
        [Enum(UnityEngine.Rendering.BlendMode)] _DstBlendAlpha ("Destination alpha", Float) = 0
        [Enum(UnityEngine.Rendering.CullMode)] _Cull ("Cull", Float) = 2
        [Enum(UnityEngine.Rendering.CompareFunction)] _ZTest ("Depth test", Float) = 4
        [Toggle] _ZWrite ("Depth write", Float) = 1
    }
    SubShader
    {
        Tags { "RenderType" = "Opaque" }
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

            sampler2D _MainTex, _BakedLight;
            float4 _MainTex_ST, _BakedLight_ST;
            half4 _Color;
            half _Intensity, _Cutoff, _Clip, _VertexColor, _Lighting, _HasBakedLight;
            float4 _MainLightPosition; // set by the render pipeline
            half4 _MainLightColor; // the pipeline also fills unity_AmbientSky, not the older ambient color

            struct Input { float4 vertex : POSITION; float3 normal : NORMAL; float2 uv : TEXCOORD0; float2 uv1 : TEXCOORD1; half4 color : COLOR; };
            struct Varyings { float4 position : SV_POSITION; float2 uv : TEXCOORD0; float2 baked : TEXCOORD1; half3 light : TEXCOORD2; half4 color : COLOR; UNITY_FOG_COORDS(3) };

            Varyings vert(Input v)
            {
                Varyings o;
                o.position = UnityObjectToClipPos(v.vertex);
                o.uv = TRANSFORM_TEX(v.uv, _MainTex);
                o.baked = v.uv1 * _BakedLight_ST.xy + _BakedLight_ST.zw;
                o.color = lerp(half4(1, 1, 1, 1), v.color, _VertexColor);
                half3 sun = _MainLightColor.rgb * saturate(dot(UnityObjectToWorldNormal(v.normal), _MainLightPosition.xyz));
                o.light = lerp(half3(1, 1, 1), sun + unity_AmbientSky.rgb, _Lighting);
                UNITY_TRANSFER_FOG(o, o.position);
                return o;
            }

            half4 frag(Varyings i) : SV_Target
            {
                half4 color = tex2D(_MainTex, i.uv) * _Color * i.color * half4(_Intensity.xxx, 1);
                clip(lerp(1, color.a - _Cutoff, _Clip));
                half4 baked = tex2D(_BakedLight, i.baked); // the alpha channel holds a shared multiplier of up to 5
                color.rgb *= lerp(i.light, baked.rgb * baked.a * 5 + unity_AmbientSky.rgb, _HasBakedLight);
                UNITY_APPLY_FOG(i.fogCoord, color);
                return saturate(color);
            }
            ENDCG
        }
    }
}
