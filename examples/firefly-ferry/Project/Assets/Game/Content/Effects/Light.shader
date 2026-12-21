// Every spark of the battle: one picture sheet, one blend. The colour comes multiplied by its strength already and alpha says how much of the ground it
// covers, so light (alpha 0) and mist (alpha 1) are drawn in one go, in their order. The brightest parts of a picture turn white, as light does.
Shader "Ferry/Light"
{
    Properties { [PerRendererData] _MainTex ("Picture", 2D) = "white" {} }
    SubShader
    {
        Tags { "Queue" = "Transparent" "RenderType" = "Transparent" "PreviewType" = "Plane" "CanUseSpriteAtlas" = "True" }
        Cull Off Lighting Off ZWrite Off ZTest [unity_GUIZTestMode] Blend One OneMinusSrcAlpha
        Pass
        {
            CGPROGRAM
            #pragma vertex vert
            #pragma fragment frag
            #include "UnityCG.cginc"
            struct Point { float4 place : POSITION; fixed4 color : COLOR; float2 uv : TEXCOORD0; };
            struct Seen { float4 place : SV_POSITION; fixed4 color : COLOR; float2 uv : TEXCOORD0; };
            sampler2D _MainTex;
            Seen vert(Point one) { Seen to; to.place = UnityObjectToClipPos(one.place); to.color = one.color; to.uv = one.uv; return to; }
            fixed4 frag(Seen one) : SV_Target
            {
                fixed4 picture = tex2D(_MainTex, one.uv);
                fixed core = picture.a * picture.a; core *= core;
                fixed most = max(one.color.r, max(one.color.g, one.color.b));
                return fixed4(lerp(one.color.rgb, most.xxx, core * .28) * picture.rgb * picture.a, picture.a * one.color.a);
            }
            ENDCG
        }
    }
}
