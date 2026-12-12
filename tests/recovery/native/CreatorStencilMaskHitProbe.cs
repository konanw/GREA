using System;
using Grea;
using UnityEngine;
using UnityEngine.UI;

// Run in the Editor assembly of an exported Unity project with -executeMethod CreatorStencilMaskHitProbe.Run.
public static class CreatorStencilMaskHitProbe
{
    public static void Run()
    {
        var root = new GameObject("Mask input probe", typeof(RectTransform), typeof(Canvas));
        try
        {
            root.GetComponent<Canvas>().renderMode = RenderMode.ScreenSpaceOverlay;
            var parent = new GameObject("Mask", typeof(RectTransform), typeof(Image), typeof(CreatorStencilMask));
            var rect = (RectTransform)parent.transform;
            rect.SetParent(root.transform, false);
            rect.pivot = new Vector2(.25f, .75f);
            rect.sizeDelta = new Vector2(120, 80);
            rect.anchoredPosition = new Vector2(20, 15);
            var mask = parent.GetComponent<CreatorStencilMask>();
            var child = new GameObject("Child", typeof(RectTransform), typeof(Image));
            child.transform.SetParent(rect, false);
            var graphic = child.GetComponent<Image>();
            Canvas.ForceUpdateCanvases();
            var checks = 0;
            void Check(Vector2 point, bool expected, string name)
            {
                var screen = RectTransformUtility.WorldToScreenPoint(null, rect.TransformPoint(point));
                if (mask.IsRaycastLocationValid(screen, null) != expected || graphic.Raycast(screen, null) != expected)
                    throw new InvalidOperationException("Mask or child disagreed at " + name);
                checks++;
            }

            var center = rect.rect.center;
            for (var shape = 0; shape < 4; shape++)
            {
                foreach (var inverted in new[] {false, true})
                {
                    mask.SetHitShape(shape, inverted);
                    Check(center, !inverted, "center");
                    Check(center + new Vector2(64, 0), inverted, "outside");
                    Check(center + new Vector2(60, 0), shape == 1 ? inverted : !inverted, "right edge");
                    Check(center + new Vector2(55, 35), shape == 1 ? inverted : !inverted, "corner");
                }
            }
            rect.localRotation = Quaternion.Euler(0, 0, 32);
            rect.localScale = new Vector3(-1.5f, .8f, 1);
            mask.SetHitShape(1, true);
            Check(center, false, "rotated and mirrored ellipse center");
            Check(center + new Vector2(55, 35), true, "rotated and mirrored ellipse corner");
            rect.localScale = new Vector3(0, 1, 1);
            Check(center, false, "singular inverted transform");
            mask.enabled = false;
            Check(center, true, "disabled mask");
            Debug.Log("Creator stencil mask and child graphic input checks passed: " + checks);
        }
        finally
        {
            UnityEngine.Object.DestroyImmediate(root);
        }
    }
}
