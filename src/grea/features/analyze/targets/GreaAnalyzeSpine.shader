// Draws a skeleton mesh with premultiplied vertex colours (normal and additive slots in one pass).
// Copied into a disposable project copy by `grea analyze animation-previews`.
Shader "Hidden/GreaAnalyzeSpine"
{
    Properties
    {
        _MainTex ("Texture", 2D) = "black" {}
        _Straight ("Straight alpha texture", Float) = 1
    }
    SubShader
    {
        Tags { "Queue"="Transparent" "RenderType"="Transparent" }
        Cull Off ZWrite Off Lighting Off
        Blend One OneMinusSrcAlpha
        Pass
        {
            CGPROGRAM
            #pragma vertex vert
            #pragma fragment frag
            #include "UnityCG.cginc"
            sampler2D _MainTex;
            float _Straight;
            struct appdata { float4 vertex : POSITION; float2 uv : TEXCOORD0; fixed4 color : COLOR; };
            struct v2f { float4 pos : SV_POSITION; float2 uv : TEXCOORD0; fixed4 color : COLOR; };
            v2f vert (appdata v) { v2f o; o.pos = UnityObjectToClipPos(v.vertex); o.uv = v.uv; o.color = v.color; return o; }
            fixed4 frag (v2f i) : SV_Target
            {
                fixed4 c = tex2D(_MainTex, i.uv);
                c.rgb *= lerp(1, c.a, _Straight);
                return c * i.color;
            }
            ENDCG
        }
    }
}
