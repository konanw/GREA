using System;
using System.Collections;
using System.Threading.Tasks;
using Grea.Game.Contracts;
using Grea.Game.UGUI;
using NUnit.Framework;
using UnityEngine;
using UnityEngine.TestTools;
using UnityEngine.UI;

namespace Grea.Game.Tests
{
    public sealed class UguiWindowTests
    {
        sealed class Host : UguiWindowHost
        {
            public WindowNavigator Navigator;
            public Host(RectTransform container) : base(container) { }
            public override string NameOf(int id) => "Window" + id;
            public override Task<IWindowView> LoadView(WindowDefinition definition)
            {
                var root = new GameObject("View" + definition.Id, typeof(RectTransform), typeof(Image));
                var view = root.AddComponent<UguiWindowView>();
                view.Navigator = Navigator;
                view.WindowId = definition.Id;
                return Task.FromResult<IWindowView>(view);
            }
        }

        GameObject canvas;

        [TearDown]
        public void TearDown()
        {
            if (canvas) UnityEngine.Object.Destroy(canvas);
        }

        static IEnumerator Wait(Task task)
        {
            for (int frame = 0; !task.IsCompleted && frame < 300; frame++) yield return null;
            Assert.IsTrue(task.IsCompleted, "the window step finished");
            if (task.IsFaulted) throw task.Exception.GetBaseException();
            // Fades run in unscaled time (1/6 s by default), and batch-mode frames can be far shorter than that.
            yield return new WaitForSecondsRealtime(.4f);
        }

        [UnityTest]
        public IEnumerator Single_windows_stack_in_the_container_and_the_modal_sits_under_the_top_one()
        {
            canvas = new GameObject("Canvas", typeof(Canvas), typeof(GraphicRaycaster));
            canvas.GetComponent<Canvas>().renderMode = RenderMode.ScreenSpaceOverlay;
            var container = new GameObject("Windows", typeof(RectTransform));
            container.transform.SetParent(canvas.transform, false);
            var host = new Host((RectTransform)container.transform);
            var nav = new WindowNavigator(host);
            host.Navigator = nav;
            foreach (int id in new[] { 1, 2 })
                nav.RegistView(id, null, .5, null, true, WindowViewType.Single, false, null, WindowOptions.Default);

            yield return Wait(nav.AddView(1));
            Assert.IsTrue(nav.IsOpen(1));
            var first = (UguiWindowView)nav.GetView(1);
            Assert.AreSame(container.transform, first.transform.parent);
            var modal = ((UguiWindowNode)nav.ModalBlocker).GameObject;
            Assert.IsTrue(modal.activeSelf, "the shared modal shows under an open window");
            Assert.Less(modal.transform.GetSiblingIndex(), first.transform.GetSiblingIndex());
            Assert.AreEqual(.5f, modal.GetComponent<CanvasGroup>().alpha, .01f, "modal 0.5 of the opacity range");

            yield return Wait(nav.AddView(2));
            var second = (UguiWindowView)nav.GetView(2);
            Assert.IsFalse(first.gameObject.activeSelf, "the window below is paused out of the container");
            Assert.IsNull(first.transform.parent);
            Assert.Less(modal.transform.GetSiblingIndex(), second.transform.GetSiblingIndex());

            // A tap on the modal closes the top window, which restores the one below.
            modal.GetComponent<Button>().onClick.Invoke();
            for (int frame = 0; frame < 60 && nav.IsOpen(2); frame++) yield return null;
            for (int frame = 0; frame < 60 && !nav.IsOpen(1); frame++) yield return null;
            Assert.IsFalse(nav.IsOpen(2));
            Assert.IsTrue(nav.IsOpen(1));
            Assert.IsTrue(first.gameObject.activeSelf);
            Assert.AreSame(container.transform, first.transform.parent);

            yield return Wait(nav.HideView(1));
            Assert.IsFalse(nav.IsActive(1));
            Assert.IsFalse(modal.activeSelf, "no window, no modal");
        }
    }
}
