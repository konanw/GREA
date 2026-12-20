// Interface pictures in shades of gray. Takes part in masks and clipping like the built-in interface shader.
Shader "Game/UI/Grayscale"
{
    Properties
    {
        [PerRendererData] _MainTex ("Picture", 2D) = "white" {}
        _Color ("Tint", Color) = (1,1,1,1)
        _StencilComp ("Stencil Comparison", Float) = 8
        _Stencil ("Stencil ID", Float) = 0
        _StencilOp ("Stencil Operation", Float) = 0
        _StencilWriteMask ("Stencil Write Mask", Float) = 255
        _StencilReadMask ("Stencil Read Mask", Float) = 255
        _ColorMask ("Color Mask", Float) = 15
        [Toggle(UNITY_UI_ALPHACLIP)] _UseUIAlphaClip ("Use Alpha Clip", Float) = 0
    }
    SubShader
    {
        Tags { "Queue"="Transparent" "IgnoreProjector"="True" "RenderType"="Transparent" "PreviewType"="Plane" "CanUseSpriteAtlas"="True" }
        Stencil
        {
            Ref [_Stencil]
            Comp [_StencilComp]
            Pass [_StencilOp]
            ReadMask [_StencilReadMask]
            WriteMask [_StencilWriteMask]
        }
        Cull Off
        Lighting Off
        ZWrite Off
        ZTest [unity_GUIZTestMode]
        Blend One OneMinusSrcAlpha
        ColorMask [_ColorMask]
        Pass
        {
            CGPROGRAM
            #pragma vertex Place
            #pragma fragment Paint
            #pragma multi_compile_local _ UNITY_UI_CLIP_RECT
            #pragma multi_compile_local _ UNITY_UI_ALPHACLIP
            #include "UnityCG.cginc"
            #include "UnityUI.cginc"

            struct Corner { float4 position : POSITION; fixed4 color : COLOR; float2 uv : TEXCOORD0; UNITY_VERTEX_INPUT_INSTANCE_ID };
            struct Point { float4 clip : SV_POSITION; fixed4 color : COLOR; float2 uv : TEXCOORD0; float4 place : TEXCOORD1; UNITY_VERTEX_OUTPUT_STEREO };

            sampler2D _MainTex;
            float4 _MainTex_ST, _ClipRect;
            fixed4 _Color, _TextureSampleAdd;

            Point Place(Corner corner)
            {
                Point result;
                UNITY_SETUP_INSTANCE_ID(corner);
                UNITY_INITIALIZE_VERTEX_OUTPUT_STEREO(result);
                result.place = corner.position;
                result.clip = UnityObjectToClipPos(corner.position);
                result.uv = TRANSFORM_TEX(corner.uv, _MainTex);
                result.color = corner.color * _Color;
                return result;
            }

            fixed4 Paint(Point spot) : SV_Target
            {
                fixed4 color = (tex2D(_MainTex, spot.uv) + _TextureSampleAdd) * spot.color;
                #ifdef UNITY_UI_CLIP_RECT
                color.a *= UnityGet2DClipping(spot.place.xy, _ClipRect);
                #endif
                #ifdef UNITY_UI_ALPHACLIP
                clip(color.a - 0.001);
                #endif
                return fixed4(dot(color.rgb, fixed3(0.299, 0.587, 0.114)).xxx * color.a, color.a);
            }
            ENDCG
        }
    }
}
