// Shared by the shaders that grea asset web-scene-read writes. The page is right-handed and calculates in linear color;
// z is turned around here on the way in and the color is given to the screen on the way out, so the code of the page
// stays as it was. Matrices are stored by column like on the page, which makes them the transposed ones of Unity.
#ifndef GREA_WEB_SCENE
#define GREA_WEB_SCENE
#include "UnityCG.cginc"

struct PageLight { float3 directDiffuse, directSpecular, indirectDiffuse, indirectSpecular; };
static float4 gl_Position, gl_FragColor, pagePixel;
static float3 pageEye, pageSpot; // pageSpot: where the point is in the world of the page
static float pageFacing, pageUp, pageTime;
static bool pageIsFront, pageIsFlat;
static float4x4 viewMatrix, projectionMatrix, modelMatrix, modelViewMatrix, instanceMatrix;
static float3x3 normalMatrix;
float _PageStill; // 1 holds everything that moves by itself, for pictures that are compared

static const float4x4 pageFlip = float4x4(1, 0, 0, 0, 0, 1, 0, 0, 0, 0, -1, 0, 0, 0, 0, 1);

void PageBegin()
{
    viewMatrix = transpose(mul(UNITY_MATRIX_V, pageFlip));
    projectionMatrix = transpose(UNITY_MATRIX_P);
    modelMatrix = transpose(mul(pageFlip, mul(unity_ObjectToWorld, pageFlip)));
    modelViewMatrix = mul(modelMatrix, viewMatrix);
    normalMatrix = mul((float3x3)mul(pageFlip, mul(unity_WorldToObject, pageFlip)), (float3x3)viewMatrix);
    instanceMatrix = float4x4(1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1);
    pageIsFlat = unity_OrthoParams.w > .5;
    pageTime = _Time.y * (1 - _PageStill);
    pageEye = _WorldSpaceCameraPos * float3(1, 1, -1);
}

float4x4 PagePlace(float4 x, float4 y, float4 z) { return transpose(float4x4(x, y, z, float4(0, 0, 0, 1))); }

/// The normal of a piece that was turned and scaled by its place.
float3 pageTurn(float3 normal)
{
    float3x3 way = (float3x3)instanceMatrix;
    return mul(normal / float3(dot(way[0], way[0]), dot(way[1], way[1]), dot(way[2], way[2])), way);
}

void PageLook(float3 spot, float4 place, float facing)
{
    pagePixel = place;
    pageSpot = spot;
    pageIsFront = facing > 0;
    pageFacing = pageIsFront ? 1 : -1;
    float4 seen = mul(UNITY_MATRIX_V, float4(spot * float3(1, 1, -1), 1));
    float high = pageIsFlat ? seen.y : seen.y / -seen.z;
    pageUp = ddy(high) > 0 ? 1 : -1; // Which way is up on the screen differs between graphics interfaces
}

float3 PageLinear(float3 color) { return lerp(pow(max((color + .055) / 1.055, 0), 2.4), color / 12.92, step(color, .04045)); }

/// A color picture arrives in linear color only when the project uses linear color.
float4 PageColor(float4 color)
{
#ifdef UNITY_COLORSPACE_GAMMA
    color.rgb = PageLinear(color.rgb);
#endif
    return color;
}

float3 pageToScreen(float3 color) { color = max(color, 0); return lerp(1.055 * pow(color, .41666667) - .055, color * 12.92, step(color, .0031308)); }

float4 PageOut(float4 color)
{
    color = saturate(color);
#ifndef UNITY_COLORSPACE_GAMMA
    color.rgb = PageLinear(color.rgb);
#endif
    return color;
}

float2x2 pageMat2(float2x2 from) { return from; }
float2x2 pageMat2(float3x3 from) { return (float2x2)from; }
float2x2 pageMat2(float4x4 from) { return (float2x2)from; }
float2x2 pageMat2(float from) { return float2x2(from, 0, 0, from); }
float3x3 pageMat3(float3x3 from) { return from; }
float3x3 pageMat3(float4x4 from) { return (float3x3)from; }
float3x3 pageMat3(float from) { return float3x3(from, 0, 0, 0, from, 0, 0, 0, from); }
float4x4 pageMat4(float4x4 from) { return from; }
float4x4 pageMat4(float3x3 from) { return float4x4(from[0], 0, from[1], 0, from[2], 0, 0, 0, 0, 1); }
float4x4 pageMat4(float from) { return float4x4(from, 0, 0, 0, 0, from, 0, 0, 0, 0, from, 0, 0, 0, 0, from); }
float pageDdy(float value) { return ddy(value) * pageUp; }
float2 pageDdy(float2 value) { return ddy(value) * pageUp; }
float3 pageDdy(float3 value) { return ddy(value) * pageUp; }
float4 pageDdy(float4 value) { return ddy(value) * pageUp; }
float pageMod(float value, float by) { return value - by * floor(value / by); }
float2 pageMod(float2 value, float by) { return value - by * floor(value / by); }
float3 pageMod(float3 value, float by) { return value - by * floor(value / by); }
float4 pageMod(float4 value, float by) { return value - by * floor(value / by); }
float2 pageMod(float2 value, float2 by) { return value - by * floor(value / by); }
float3 pageMod(float3 value, float3 by) { return value - by * floor(value / by); }
float4 pageMod(float4 value, float4 by) { return value - by * floor(value / by); }
#endif
