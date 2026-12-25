// Counts how many see-through things are drawn over each other. The first pass only fills the depth of solid things, the
// second adds one step of an 8-bit channel for every layer. _GreaCull is set for each thing by GreaSceneLayers.cs.
Shader "Hidden/Grea/SceneLayers"
{
    CGINCLUDE
    #include "UnityCG.cginc"
    float4 vert(float4 vertex : POSITION) : SV_POSITION { return UnityObjectToClipPos(vertex); }
    fixed4 none() : SV_Target { return 0; }
    fixed4 one() : SV_Target { return 1.0 / 255.0; }
    ENDCG
    SubShader
    {
        Cull [_GreaCull]
        ZTest LEqual
        Pass
        {
            ZWrite On
            ColorMask 0
            CGPROGRAM
            #pragma vertex vert
            #pragma fragment none
            ENDCG
        }
        Pass
        {
            ZWrite Off
            Blend One One
            CGPROGRAM
            #pragma vertex vert
            #pragma fragment one
            ENDCG
        }
    }
}
