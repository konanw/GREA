#if UNITY_EDITOR || DEVELOPMENT_BUILD
using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using TMPro;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.UI;
using UnityEngine.InputSystem;
using UnityEngine.InputSystem.LowLevel;
using UnityEngine.InputSystem.UI;
using UnityEngine.InputSystem.Utilities;

namespace GameValidation
{
    // Explicit development-player automation. Never invokes onClick, gameplay methods,
    // command clients, save writes or reward setters. Production builds omit this code.
    public sealed class PlayerScenarioRunner : MonoBehaviour
    {
        PlayerScenario scenario;
        ScenarioResult result;
        IPlayerScenarioAdapter adapter;
        string output;
        bool ownsOutput;
        Mouse mouse;
        Keyboard keyboard;
        readonly Dictionary<InputActionAsset,ReadOnlyArray<InputDevice>?> originalDevices=new Dictionary<InputActionAsset,ReadOnlyArray<InputDevice>?>();
        InputSettings.BackgroundBehavior oldBackground;
        bool oldRunInBackground;
        string fault;
        float deadline;
        StepResult current;
        int findings;
        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.BeforeSceneLoad)]
        static void StartRequested()
        {
            var args=Environment.GetCommandLineArgs();int index=Array.IndexOf(args,"-grea-ui-scenario");
            if(index<0)return;
            if(Application.isEditor||!Debug.isDebugBuild)throw new InvalidOperationException("Scenario execution requires a development Player");
            var root=new GameObject(nameof(PlayerScenarioRunner));DontDestroyOnLoad(root);
            root.AddComponent<PlayerScenarioRunner>().Initialize(index+1<args.Length?args[index+1]:null);
        }
        public void Initialize(string manifest)
        {
            try
            {
                output=Environment.GetEnvironmentVariable("GREA_UI_TEST_OUTPUT");
                if(string.IsNullOrEmpty(output)||!Path.IsPathRooted(output)||Directory.Exists(output))throw new ArgumentException("Fresh absolute GREA_UI_TEST_OUTPUT directory required");
                Directory.CreateDirectory(output);ownsOutput=true;
                result=new ScenarioResult();
                if(string.IsNullOrEmpty(manifest)||!Path.IsPathRooted(manifest)||new FileInfo(manifest).Length>1024*1024)throw new ArgumentException("Bounded absolute scenario file required");
                var bytes=File.ReadAllBytes(manifest);
                using(var hash=SHA256.Create())result.scenarioSha256=BitConverter.ToString(hash.ComputeHash(bytes)).Replace("-","").ToLowerInvariant();
                scenario=JsonUtility.FromJson<PlayerScenario>(System.Text.Encoding.UTF8.GetString(bytes));scenario.Validate();result.scenarioId=scenario.id;
                adapter=PlayerScenarioAdapter.Current??throw new InvalidOperationException("Project UI adapter is missing");adapter.ValidateEnvironment();
                oldBackground=InputSystem.settings.backgroundBehavior;oldRunInBackground=Application.runInBackground;
                // This lane uses isolated synthetic devices, not OS foreground semantics.
                // Native desktop focus/click acceptance is reported separately.
                InputSystem.settings.backgroundBehavior=InputSettings.BackgroundBehavior.IgnoreFocus;Application.runInBackground=true;
                mouse=InputSystem.AddDevice<Mouse>("ScenarioMouse");keyboard=InputSystem.AddDevice<Keyboard>("ScenarioKeyboard");
                Application.logMessageReceived+=OnLog;
                StartCoroutine(Guard(Run()));
            }
            catch(Exception e){Fail(e.ToString());Finish();}
        }
        void OnLog(string message,string stack,LogType type)
        {if(type==LogType.Exception)fault=message;}
        void BindDevices()
        {
            foreach(var module in FindObjectsByType<InputSystemUIInputModule>(FindObjectsSortMode.None))
            {
                var asset=module.actionsAsset;if(asset==null||originalDevices.ContainsKey(asset))continue;
                originalDevices.Add(asset,asset.devices);asset.devices=new InputDevice[]{mouse,keyboard};
            }
        }
        IEnumerator Guard(IEnumerator iterator)
        {
            var stack=new Stack<IEnumerator>();stack.Push(iterator);
            while(stack.Count>0)
            {
                object value=null;bool more=false;
                try
                {
                    BindDevices();
                    if(fault!=null)throw new InvalidOperationException(fault);
                    if(deadline>0&&Time.realtimeSinceStartup>deadline)throw new TimeoutException("Step deadline exceeded: "+current?.id);
                    more=stack.Peek().MoveNext();if(more)value=stack.Peek().Current;
                }
                catch(Exception e){Fail(e.ToString());break;}
                if(!more){stack.Pop();continue;}
                if(value is IEnumerator nested)stack.Push(nested);else yield return value;
            }
            if(stack.Count>0 && result.status=="failed")yield return Capture("failure.png");
            Finish();
        }
        IEnumerator Run()
        {
            findings=0;
            yield return RunSteps(scenario.steps,float.PositiveInfinity,null);
            result.status=findings==0?"passed":"failed";
            if(findings>0)result.error=$"Completed scenario with {findings} failed checks.";
        }
        IEnumerator RunSteps(ScenarioStep[] rows,float parentDeadline,string parentId)
        {
            foreach(var step in rows)
            {
                var record=new StepResult{id=step.id,status="running",parentId=parentId};
                current=record;result.steps.Add(record);Write();
                float began=Time.realtimeSinceStartup;
                float ownDeadline=Mathf.Min(parentDeadline,began+step.timeoutSeconds);deadline=ownDeadline;
                if(step.action=="if")
                {
                    // A conditional is an observation, never a retry or an
                    // exception fallback. Unknown reads still reach Guard.
                    string actual=adapter.Read(step.condition);
                    record.conditionEvaluated=true;record.branchTaken=actual==step.equals;
                    record.detail=step.condition+" expected "+step.equals+" observed "+actual;
                    if(!record.branchTaken)
                    {
                        record.status="skipped";
                        RecordSkipped(step.steps,record.id);
                    }
                    else
                    {
                        int previousFindings=findings;
                        yield return RunSteps(step.steps,ownDeadline,record.id);
                        if(findings!=previousFindings)record.status="failed";
                    }
                    current=record;deadline=ownDeadline;
                }
                else if(step.action=="check")
                {
                    string actual=adapter.Read(step.condition);
                    if(actual!=step.equals)
                    {
                        findings++;
                        current.status="failed";
                        current.detail=step.condition+" expected "+step.equals+" observed "+actual;
                        current.screenshot="finding-"+step.id+".png";
                        yield return Capture(current.screenshot);
                    }
                }
                else yield return Execute(step);
                record.seconds=Time.realtimeSinceStartup-began;
                if(record.status=="running")record.status="passed";
                record.observation=adapter.Observe();Write();
                deadline=parentDeadline;
            }
        }
        void RecordSkipped(ScenarioStep[] rows,string parentId)
        {
            foreach(var step in rows)
            {
                result.steps.Add(new StepResult{id=step.id,parentId=parentId,status="skipped",detail="Ancestor conditional was not taken; no read or input executed."});
                if(step.action=="if")RecordSkipped(step.steps,step.id);
            }
        }
        bool Condition(ScenarioStep step)=>adapter.Read(step.condition)==step.equals;
        IEnumerator Execute(ScenarioStep step)
        {
            switch(step.action)
            {
                case "wait":
                    float stableSince=-1;
                    while(true)
                    {
                        if(Condition(step))
                        {
                            if(stableSince<0)stableSince=Time.realtimeSinceStartup;
                            if(Time.realtimeSinceStartup-stableSince>=step.stableSeconds)break;
                        }
                        else stableSince=-1;
                        yield return null;
                    }
                    break;
                case "assert":if(!Condition(step))throw new InvalidOperationException(step.condition+" expected "+step.equals+" observed "+adapter.Read(step.condition));break;
                case "click":yield return Click(step.target);current.actions++;break;
                case "type":
                    yield return Click(step.target);
                    var input=adapter.Resolve(step.target).GetComponent<TMP_InputField>();
                    if(input==null||!input.isFocused)throw new InvalidOperationException("Input field did not focus via pointer");
                    if(input.text.Length!=0)throw new InvalidOperationException("Type requires an empty field; use a fresh QA profile");
                    // TMP uses IMGUI character events, not Keyboard.onTextInput. Feed its
                    // public editing path after pointer focus; never set text or invoke login.
                    foreach(char c in step.text)
                    {
                        input.ProcessEvent(new Event{type=EventType.KeyDown,character=c,keyCode=KeyCode.None});
                        input.ForceLabelUpdate();yield return null;
                    }
                    yield return null;
                    if(input.text!=step.text)throw new InvalidOperationException("Text input did not reach the expected field");
                    current.actions++;break;
                case "reveal":yield return Reveal(step);break;
                case "drag":yield return Drag(step.target,step.destination,step.dragSeconds,step.endHoldSeconds);current.actions++;break;
                case "clickUntil":
                    while(!Condition(step))
                    {
                        if(current.actions>=step.maxActions)throw new InvalidOperationException("Click limit reached before condition: "+step.condition);
                        // A project may expose a read-only business/animation input gate.
                        // Readiness waits share the same deadline and recheck completion.
                        if(!string.IsNullOrEmpty(step.readyCondition)&&adapter.Read(step.readyCondition)!="true")
                        {yield return null;continue;}
                        var target=adapter.Resolve(step.target);
                        if(target==null||!target.gameObject.activeInHierarchy){yield return null;continue;}
                        yield return Click(step.target);current.actions++;
                        // Wait for input, animation and next state; bounded by the step deadline.
                        yield return new WaitForSecondsRealtime(.18f);
                    }
                    break;
                case "capture":current.screenshot=step.id+".png";yield return Capture(current.screenshot);break;
            }
        }
        Vector2 Position(string selector)
        {
            Canvas.ForceUpdateCanvases();
            var rect=adapter.Resolve(selector);
            if(rect==null||!rect.gameObject.activeInHierarchy)throw new InvalidOperationException("Target is not active: "+selector);
            var selectable=rect.GetComponent<Selectable>();
            if(selectable!=null&&!selectable.IsInteractable())throw new InvalidOperationException("Target is not interactable: "+selector);
            var canvas=rect.GetComponentInParent<Canvas>()?.rootCanvas;
            if(canvas==null)throw new InvalidOperationException("Target has no canvas: "+selector);
            var camera=canvas.renderMode==RenderMode.ScreenSpaceOverlay?null:canvas.worldCamera;
            var visible=VisibleBounds(rect,camera);
            if(visible.width<=0||visible.height<=0)throw new InvalidOperationException("Target is outside visible viewport: "+selector);
            if(TryHitPoint(rect,visible,out var hit))return hit;
            var hits = new List<RaycastResult>();
            EventSystem.current.RaycastAll(new PointerEventData(EventSystem.current){position=visible.center},hits);
            var paths = hits.Take(5).Select(h => string.Join("/", h.gameObject.GetComponentsInParent<Transform>()
                .Take(8).Reverse().Select(t=>t.name)));
            throw new InvalidOperationException($"Target has no unobstructed hit point in its visible area: {selector}. Center {visible.center}, hits: {string.Join(" | ", paths)}");
        }
        static Rect VisibleBounds(RectTransform rect,Camera camera)
        {
            var visible=ScreenBounds(rect,camera);
            visible=Intersect(visible,new Rect(0,0,Screen.width,Screen.height));
            foreach(var mask in rect.GetComponentsInParent<RectMask2D>())
                if(mask.isActiveAndEnabled)visible=Intersect(visible,ScreenBounds(mask.rectTransform,camera));
            foreach(var mask in rect.GetComponentsInParent<Mask>())
                if(mask.isActiveAndEnabled)visible=Intersect(visible,ScreenBounds((RectTransform)mask.transform,camera));
            return visible;
        }
        static bool TryHitPoint(RectTransform rect,Rect visible,out Vector2 hit)
        {
            hit=Vector2.zero;
            if(visible.width<=0||visible.height<=0)return false;
            // Use only visible, normally raycastable target pixels. Never disable a mask or blocker.
            var hits=new List<RaycastResult>();
            foreach(float x in new[]{.5f,.25f,.75f})foreach(float y in new[]{.5f,.25f,.75f})
            {
                var position=new Vector2(visible.xMin+visible.width*x,visible.yMin+visible.height*y);
                hits.Clear();EventSystem.current.RaycastAll(new PointerEventData(EventSystem.current){position=position},hits);
                if(hits.Count>0&&(hits[0].gameObject.transform==rect||hits[0].gameObject.transform.IsChildOf(rect)))
                {
                    hit=position;
                    return true;
                }
            }
            return false;
        }
        static Rect ScreenBounds(RectTransform rect,Camera camera)
        {
            var corners=new Vector3[4];rect.GetWorldCorners(corners);
            Vector2 min=new Vector2(float.PositiveInfinity,float.PositiveInfinity),max=new Vector2(float.NegativeInfinity,float.NegativeInfinity);
            foreach(var corner in corners){var point=RectTransformUtility.WorldToScreenPoint(camera,corner);min=Vector2.Min(min,point);max=Vector2.Max(max,point);}
            return Rect.MinMaxRect(min.x,min.y,max.x,max.y);
        }
        static Rect Intersect(Rect a,Rect b)=>Rect.MinMaxRect(Mathf.Max(a.xMin,b.xMin),Mathf.Max(a.yMin,b.yMin),Mathf.Min(a.xMax,b.xMax),Mathf.Min(a.yMax,b.yMax));
        void Move(Vector2 position,bool held)=>InputSystem.QueueStateEvent(mouse,new MouseState{position=position}.WithButton(MouseButton.Left,held));
        IEnumerator Click(string target)
        {
            RectTransform chosen=null;
            // Wait for the real control's entrance animation/busy gate. Never enable it.
            while(true)
            {
                var rect=adapter.Resolve(target);
                var control=rect==null?null:rect.GetComponent<Selectable>();
                if(rect!=null&&rect.gameObject.activeInHierarchy&&(control==null||control.IsInteractable()))
                {
                    // A startup route may replace the selected control during this
                    // layout frame. Wait for the same live control before hitting it.
                    yield return null;
                    var currentTarget=adapter.Resolve(target);
                    if(currentTarget==rect&&rect.gameObject.activeInHierarchy&&(control==null||control.IsInteractable())){chosen=rect;break;}
                }
                yield return null;
            }
            // The same enabled control has now reached a layout/Graphic frame.
            var p=Position(target);Move(p,false);yield return null;yield return null;
            if(adapter.Resolve(target)!=chosen||chosen==null||!chosen.gameObject.activeInHierarchy)
                throw new InvalidOperationException("Target changed before pointer press: "+target);
            // Layout may still move the same control; hit its actual visible pixels.
            // Never turn a prior guide intent into a click on its next step's target.
            p=Position(target);
            Move(p,true);yield return null;yield return null;
            Move(p,false);yield return null;yield return null;
        }
        IEnumerator Drag(string from,string to,float seconds,float endHold)
        {
            yield return null;
            yield return DragPoints(Position(from),Position(to),seconds,endHold);
        }

        IEnumerator Reveal(ScenarioStep step)
        {
            yield return null;
            for (int gesture=0; gesture<=step.maxActions; gesture++)
            {
                Canvas.ForceUpdateCanvases();
                var target=adapter.Resolve(step.target);
                var viewport=adapter.Resolve(step.destination);
                var scroll=viewport?.GetComponentInParent<ScrollRect>();
                if(target==null||!target.gameObject.activeInHierarchy)
                { gesture--;yield return null;continue; }
                if (scroll==null || scroll.viewport!=viewport || scroll.horizontal==scroll.vertical || scroll.content==null || !target.IsChildOf(scroll.content))
                    throw new InvalidOperationException("Expected an active target within the selected single-axis ScrollRect");
                var canvas=viewport.GetComponentInParent<Canvas>().rootCanvas;
                var camera=canvas.renderMode==RenderMode.ScreenSpaceOverlay?null:canvas.worldCamera;
                var visible=VisibleBounds(viewport,camera);
                if (visible.width<8 || visible.height<16) throw new InvalidOperationException("Scroll viewport is outside the screen");
                var item=ScreenBounds(target,camera);
                bool horizontal=scroll.horizontal;
                if(!horizontal&&(item.xMax<=visible.xMin||item.xMin>=visible.xMax)||horizontal&&(item.yMax<=visible.yMin||item.yMin>=visible.yMax))
                    throw new InvalidOperationException("Target is outside the scroll axis");
                var selectable=target.GetComponent<Selectable>();
                if (selectable!=null && !selectable.IsInteractable())
                { gesture--;yield return null;continue; }
                if (TryHitPoint(target,Intersect(VisibleBounds(target,camera),visible),out _)) yield break;
                if(!scroll.isActiveAndEnabled)
                { gesture--;yield return null;continue; }
                float center=horizontal?item.center.x:item.center.y;
                float low=horizontal?visible.xMin:visible.yMin,high=horizontal?visible.xMax:visible.yMax;
                if(center>=low&&center<=high)throw new InvalidOperationException("Visible scroll target is obstructed: "+step.target);
                if (gesture==step.maxActions) break;
                float extent=horizontal?visible.width:visible.height;
                float delta=Mathf.Clamp((horizontal?visible.center.x:visible.center.y)-center,-extent*.6f,extent*.6f);
                var axis=horizontal?Vector2.right:Vector2.up;
                var start=visible.center-axis*(delta*.5f);
                var hits=new List<RaycastResult>();
                EventSystem.current.RaycastAll(new PointerEventData(EventSystem.current){position=start},hits);
                if (hits.Count==0 || ExecuteEvents.GetEventHandler<IDragHandler>(hits[0].gameObject)!=scroll.gameObject)
                    throw new InvalidOperationException("Scroll gesture is obstructed or belongs to a different drag handler");
                yield return DragPoints(start,start+axis*delta,.4f,.2f);
                current.actions++;
            }
            throw new InvalidOperationException("Scroll gesture limit reached: "+step.target);
        }

        IEnumerator DragPoints(Vector2 start,Vector2 end,float seconds,float endHold)
        {
            Move(start,false);yield return null;yield return null;
            Move(start,true);yield return null;yield return null;
            if(seconds>0)
            {
                float began=Time.realtimeSinceStartup;
                while(Time.realtimeSinceStartup-began<seconds)
                {Move(Vector2.Lerp(start,end,(Time.realtimeSinceStartup-began)/seconds),true);yield return null;}
                Move(end,true);yield return null;
            }
            else for(int i=1;i<=12;i++){Move(Vector2.Lerp(start,end,i/12f),true);yield return null;}
            float heldUntil=Time.realtimeSinceStartup+endHold;
            while(Time.realtimeSinceStartup<heldUntil){Move(end,true);yield return null;}

            Move(end,false);yield return null;yield return null;
        }
        IEnumerator Capture(string name)
        {
            yield return new WaitForEndOfFrame();ScreenCapture.CaptureScreenshot(Path.Combine(output,name));
            float until=Time.realtimeSinceStartup+5;
            while(!File.Exists(Path.Combine(output,name))&&Time.realtimeSinceStartup<until)yield return null;
        }
        void Fail(string message)
        {
            if(result==null)result=new ScenarioResult();result.status="failed";result.error=message;
            if(current!=null){current.status="failed";current.detail=message;try{current.observation=adapter?.Observe();}catch{}}
            foreach(var record in result.steps)if(record.status=="running"){record.status="failed";record.detail="Conditional child failed; "+message;}
        }
        void Write()
        {
            if(!ownsOutput)return;
            string path=Path.Combine(output,"result.json");File.WriteAllText(path+".tmp",JsonUtility.ToJson(result,true));
            if(File.Exists(path))File.Delete(path);File.Move(path+".tmp",path);
        }
        void Finish()
        {
            Application.logMessageReceived-=OnLog;
            foreach(var item in originalDevices)if(item.Key!=null)item.Key.devices=item.Value;
            if(mouse!=null){InputSystem.RemoveDevice(mouse);InputSystem.RemoveDevice(keyboard);InputSystem.settings.backgroundBehavior=oldBackground;Application.runInBackground=oldRunInBackground;}
            Write();Application.Quit(result?.status=="passed"?0:1);
        }
    }
}
#endif
