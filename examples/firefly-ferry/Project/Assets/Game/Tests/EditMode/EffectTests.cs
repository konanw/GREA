using System;
using Ferry.Presentation;
using Ferry.Services;
using NUnit.Framework;
using UnityEditor;
using UnityEngine;
using UnityEngine.TestTools.Constraints;
using Is = UnityEngine.TestTools.Constraints.Is;

namespace Ferry.Tests
{
    public sealed class EffectTests
    {
        FxLayer layer;

        [SetUp]
        public void Make()
        {
            layer = new GameObject("Layer", typeof(RectTransform), typeof(CanvasRenderer), typeof(FxLayer)).GetComponent<FxLayer>();
            layer.Begin(AssetDatabase.LoadAssetAtPath<ContentIndex>(Fixtures.Content + "ContentIndex.asset"));    // Throws when a picture is missing.
        }

        [TearDown]
        public void Remove() => UnityEngine.Object.DestroyImmediate(layer.gameObject);

        [Test]
        public void What_flies_ends_where_the_blow_is_shown([Values(0, 180, -240)] float bend)
        {
            var goal = new Vector2(180, 900);
            layer.Fly(Fx.Arrow, new Vector2(-40, 380), goal, .3f, bend, 90, 90, Color.white);
            for (int i = 0; i < 17; i++) layer.Advance(1 / 60f);
            Assert.AreEqual(1, layer.Count); Assert.Less((layer[0].At - goal).magnitude, 90);
            layer.Advance(1 / 60f); layer.Advance(1 / 60f); Assert.AreEqual(0, layer.Count);
        }

        [Test]
        public void Too_many_effects_neither_fail_nor_stay()
        {
            for (int i = 0; i < FxLayer.Most * 2; i++) layer.Add((Fx)(i % Enum.GetValues(typeof(Fx)).Length), Vector2.zero, .5f, 10, 20, Color.white, i % 3 * .1f);
            Assert.AreEqual(FxLayer.Most, layer.Count); Assert.IsTrue(layer.Crowded);
            for (int i = 0; i < 45; i++) layer.Advance(1 / 60f);
            Assert.AreEqual(0, layer.Count);
        }

        [Test]
        public void Running_effects_make_no_garbage()
        {
            for (int i = 0; i < 200; i++) layer.Add(Fx.Spark, Vector2.zero, 60, 10, 20, Color.white);
            layer.Advance(.01f);
            Assert.That(() => layer.Advance(.01f), Is.Not.AllocatingGCMemory());
        }
    }
}
