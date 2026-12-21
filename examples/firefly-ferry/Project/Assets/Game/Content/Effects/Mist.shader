// A mist on the river: it can flash white when it is struck (TEXCOORD1.x) and come apart from its edges (TEXCOORD1.y).
Shader "Ferry/Mist"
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
            struct Point { float4 place : POSITION; fixed4 color : COLOR; float2 uv : TEXCOORD0; float2 state : TEXCOORD1; };
            struct Seen { float4 place : SV_POSITION; fixed4 color : COLOR; float2 uv : TEXCOORD0; float2 state : TEXCOORD1; };
            sampler2D _MainTex; float4 _MainTex_TexelSize;
            Seen vert(Point one) { Seen to; to.place = UnityObjectToClipPos(one.place); to.color = one.color; to.uv = one.uv; to.state = one.state; return to; }
            float dice(float2 at) { return frac(sin(dot(at, float2(12.99, 78.23))) * 437.58); }
            float cloud(float2 at)
            {
                float2 cell = floor(at), part = frac(at); part = part * part * (3 - 2 * part);
                return lerp(lerp(dice(cell), dice(cell + float2(1, 0)), part.x), lerp(dice(cell + float2(0, 1)), dice(cell + float2(1, 1)), part.x), part.y);
            }
            fixed4 frag(Seen one) : SV_Target
            {
                fixed4 picture = tex2D(_MainTex, one.uv) * one.color;
                float2 at = one.uv * _MainTex_TexelSize.zw / 26;
                float left = cloud(at) * .65 + cloud(at * 2.3) * .35 - one.state.y * 1.25 + .12;
                fixed kept = one.state.y > 0 ? smoothstep(0, .1, left) : 1, edge = one.state.y > 0 ? kept * (1 - smoothstep(.1, .28, left)) : 0;
                picture.rgb = lerp(picture.rgb, fixed3(1, 1, 1), saturate(one.state.x)) + edge * fixed3(.55, .85, 1);
                picture.a *= kept;
                return fixed4(picture.rgb * picture.a, picture.a);
            }
            ENDCG
        }
    }
}
