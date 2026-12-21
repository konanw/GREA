"""Creator TweenAction playback for recovered source values."""

import json

from . import code_host_tween24, code_host_tween_easing

PATHS = ('cc.tween', 'cc.Tween', 'cc.Tween.prototype.to', 'cc.Tween.prototype.start',
         'cc.Tween.prototype.stop', 'cc.Tween.prototype.target', 'cc.Tween.stopAllByTarget',
         'cc.Tween.prototype.delay', 'cc.Tween.prototype.call', 'cc.Tween.prototype.tag', 'cc.Tween.stopAllByTag',
         'cc.Tween.prototype.by', 'cc.Tween.prototype.set', 'cc.Tween.stopAll',
         'cc.Tween.prototype.parallel', 'cc.Tween.prototype.sequence', 'cc.Tween.prototype.then',
         'cc.Tween.prototype.show', 'cc.Tween.prototype.hide', 'cc.Tween.prototype.removeSelf', 'cc.Tween.prototype.clone',
         'cc.Tween.prototype.union', 'cc.Tween.prototype.repeat', 'cc.Tween.prototype.repeatForever',
         'cc.director.getActionManager', *code_host_tween_easing.PATHS)

TEMPLATE = r'''
    private const double TweenEpsilon = 1.192092896e-7;
    private sealed class TweenStep {
        internal object Callback;
        internal System.Action<object> Act;
        internal double Duration;
        internal TweenProperty[] Properties;
        internal TweenBranch[] Branches;
        internal double Cycles, CycleDuration;
        internal bool Relative, Assign;
        internal object Easing, Progress, OnStart, OnUpdate, OnComplete;
    }
    private sealed class TweenBranch {
        internal TweenStep[] Steps;
        internal double Offset, Duration;
        internal object Owner;
    }
    private sealed class TweenProperty {
        internal string Name;
        internal object Destination, Easing, Progress, Clone, Add, OnStart, OnComplete, OnStop;
        internal bool CustomObject;
    }
    private sealed class TweenValue {
        internal object Start, End, Current;
        internal string[] Channels;
        internal bool LegacyScalarProgress;
    }
    private sealed class TweenBuilder {
        internal readonly System.Collections.Generic.List<TweenStep> Steps = new System.Collections.Generic.List<TweenStep>();
        internal TweenRun Active;
        internal object Tag = -1;
    }
    private sealed class TweenRun {
        internal TweenBuilder Owner;
        internal TweenRun Parent;
        internal TweenRun[] Children;
        internal object Target, Action, Tag, View;
        internal bool Removed, Paused;
        internal TweenStep[] Steps;
        internal TweenValue[] Values;
        internal double Duration, Elapsed, StepStart;
        internal int Index;
        internal double Cycle;
        internal bool First = true;
        internal bool Active { get { return !Removed && (Parent == null || Parent.Active) && (Owner == null || object.ReferenceEquals(Owner.Active, this)); } }
        internal void FinishProperties() {
            var values = Values;
            Values = null;
            if (values == null) return;
            var properties = Steps[Index].Properties;
            for (int i = 0; i < properties.Length; i++)
                if (values[i] != null && properties[i].OnStop != null)
                    CLASSNAME.CallFunction(properties[i].OnStop, CLASSNAME.Undefined);
        }
        internal void Stop() {
            if (Removed) return;
            Removed = true;
            if (Owner != null && object.ReferenceEquals(Owner.Active, this)) Owner.Active = null;
            if (Children != null) foreach (var child in Children) child?.Stop();
            FinishProperties();
        }
    }
    // Creator visits targets in insertion order, then actions in the order each target received them.
    private readonly System.Collections.Generic.List<System.Collections.Generic.List<TweenRun>> tweenTargets =
        new System.Collections.Generic.List<System.Collections.Generic.List<TweenRun>>();
    private bool advancingTweens;
    private long nextTweenTargetId;
    private CLASSNAMEObject tweenPrototype;

    private static TweenBuilder TweenOf(object receiver) {
        var tween = receiver as CLASSNAMEObject;
        var state = tween == null ? null : tween.Slot as TweenBuilder;
        if (state == null) throw CLASSNAME.ThrowError("TypeError", "Incompatible Tween receiver");
        return state;
    }

    private TweenStep CreateTweenStep(object[] args, bool relative, bool assign = false) {
        double duration = assign ? 0 : CLASSNAME.ToNumber(Arg(args, 0));
        if (double.IsNaN(duration) || double.IsInfinity(duration) || duration < 0)
            throw CLASSNAME.HostNotBound("cc.Tween.prototype.to.duration");
        object options = assign ? null : Arg(args, 2);
        var fields = new System.Collections.Generic.List<TweenProperty>();
        object properties = Arg(args, assign ? 0 : 1);
        if (!CLASSNAME.IsNullish(properties)) foreach (object key in CLASSNAME.EnumerableKeys(properties)) {
            object value = CLASSNAME.ReadProperty(properties, key);
            var field = new TweenProperty { Name = CLASSNAME.ToStringValue(key), Destination = value };
            if (!assign && value is CLASSNAMEObject) {
                object inner = CLASSNAME.ReadProperty(value, "value");
                object easing = CLASSNAME.ReadProperty(value, "easing");
                object progress = TweenCallback(value, "progress");
                if (!CLASSNAME.IsUndefined(inner) && (modernTweenOptions || CLASSNAME.Truth(easing) || progress != null)) {
                    field.Destination = inner;
                    field.Easing = ResolveTweenEasing(easing);
                    field.Progress = progress;
                    if (modernTweenOptions) {
                        field.CustomObject = CLASSNAME.StrictEqual(CLASSNAME.ReadProperty(value, "legacyProgress"), false);
                        field.Clone = TweenCallback(value, "clone");
                        field.Add = TweenCallback(value, "add");
                        field.OnStart = TweenCallback(value, "onStart");
                        field.OnStop = TweenCallback(value, "onStop");
                        field.OnComplete = TweenCallback(value, "onComplete");
                    }
                }
            }
            if (!assign && modernTweenOptions && CLASSNAME.IsCallable(field.Destination))
                field.Destination = CLASSNAME.CallFunction(field.Destination, CLASSNAME.Undefined);
            if (assign || !CLASSNAME.IsNullish(field.Destination)) fields.Add(field);
        }
        return new TweenStep {
            Duration = assign ? 0 : duration == 0 ? TweenEpsilon : duration,
            Relative = relative, Assign = assign, Properties = fields.ToArray(),
            Easing = CLASSNAME.IsNullish(options) ? null : ResolveTweenEasing(CLASSNAME.ReadProperty(options, "easing")),
            Progress = TweenCallback(options, "progress"), OnUpdate = TweenCallback(options, "onUpdate"),
            OnStart = modernTweenOptions ? TweenCallback(options, "onStart") : null,
            OnComplete = modernTweenOptions ? TweenCallback(options, "onComplete") : null
        };
    }

    private static object TweenCallback(object options, string name) {
        if (CLASSNAME.IsNullish(options)) return null;
        object callback = CLASSNAME.ReadProperty(options, name);
        return CLASSNAME.IsCallable(callback) ? callback : null;
    }

    private static object CopyTweenValue(CLASSNAMEObject source) {
        var value = new CLASSNAMEObject(source.Prototype);
        foreach (object key in CLASSNAME.EnumerableKeys(source))
            value.WriteKey(CLASSNAME.ToStringValue(key), CLASSNAME.ReadProperty(source, key));
        return value;
    }

    private void CaptureTweenStart(TweenRun run) {
        var step = run.Steps[run.Index];
        run.Values = new TweenValue[step.Properties.Length];
        for (int i = 0; i < step.Properties.Length && run.Active; i++) {
            var property = step.Properties[i];
            object start = CLASSNAME.ReadProperty(run.Target, property.Name);
            if (CLASSNAME.TypeOf(start) == "number" && CLASSNAME.TypeOf(property.Destination) == "number") {
                double end = CLASSNAME.ToNumber(property.Destination);
                if (step.Relative) end += CLASSNAME.ToNumber(start);
                run.Values[i] = new TweenValue { Start = start, Current = start, End = end };
            } else if (start is CLASSNAMEObject && property.CustomObject) {
                if (property.Clone == null || (step.Relative && property.Add == null)) continue;
                object Clone(object v) => CLASSNAME.CallFunction(property.Clone, CLASSNAME.Undefined, v);
                run.Values[i] = new TweenValue {Start = Clone(start), Current = Clone(start),
                    End = step.Relative ? (object)CLASSNAME.CallFunction(property.Add, CLASSNAME.Undefined, start, property.Destination)
                                        : Clone(property.Destination)};
            } else if (start is CLASSNAMEObject before && property.Destination is CLASSNAMEObject after) {
                var from = CopyTweenValue(before);
                var to = CopyTweenValue(before);
                var channels = new System.Collections.Generic.List<string>();
                foreach (object key in CLASSNAME.EnumerableKeys(after)) {
                    object a = CLASSNAME.ReadProperty(before, key), b = CLASSNAME.ReadProperty(after, key);
                    if (CLASSNAME.TypeOf(a) != "number" || CLASSNAME.TypeOf(b) != "number") continue;
                    channels.Add(CLASSNAME.ToStringValue(key));
                    CLASSNAME.WriteProperty(to, key, CLASSNAME.ToNumber(b) + (step.Relative ? CLASSNAME.ToNumber(a) : 0));
                }
                if (channels.Count != 0)
                    run.Values[i] = new TweenValue { Start = from, Current = CopyTweenValue(before), End = to,
                        Channels = channels.ToArray(), LegacyScalarProgress = modernTweenOptions };
            }
            var state = run.Values[i];
            if (state != null && property.OnStart != null) {
                var context = new CLASSNAMEObject {{"start", state.Start}, {"end", state.End},
                    {"relative", step.Relative}, {"reversed", false}};
                CLASSNAME.CallFunction(property.OnStart, CLASSNAME.Undefined, context);
            }
        }
        if (run.Active && step.OnStart != null) CLASSNAME.CallFunction(step.OnStart, CLASSNAME.Undefined, run.Target);
    }

    private static double TweenRatio(object curve, double fraction) =>
        curve == null ? fraction : CLASSNAME.ToNumber(CLASSNAME.CallFunction(curve, CLASSNAME.Undefined, fraction));

    private static double TweenInterpolate(object start, object end, double fraction) {
        double a = CLASSNAME.ToNumber(start), b = CLASSNAME.ToNumber(end);
        return a + (b - a) * fraction;
    }

    private static object DefaultTweenProgress(TweenValue state, double ratio) {
        if (state.Channels == null) return TweenInterpolate(state.Start, state.End, ratio);
        foreach (var channel in state.Channels)
            CLASSNAME.WriteProperty(state.Current, channel, TweenInterpolate(
                CLASSNAME.ReadProperty(state.Start, channel), CLASSNAME.ReadProperty(state.End, channel), ratio));
        return state.Current;
    }

    private static void WriteTweenStep(TweenRun run, double ratio) {
        var step = run.Steps[run.Index];
        double eased = TweenRatio(step.Easing, ratio);
        for (int i = 0; i < step.Properties.Length && run.Active; i++) {
            var state = run.Values[i];
            if (state == null) continue;
            var property = step.Properties[i];
            double time = property.Easing == null ? eased : TweenRatio(property.Easing, ratio);
            object progress = property.Progress ?? step.Progress;
            if (progress != null && state.LegacyScalarProgress) {
                foreach (var channel in state.Channels)
                    CLASSNAME.WriteProperty(state.Current, channel, (object)CLASSNAME.CallFunction(progress, CLASSNAME.Undefined,
                        (object)CLASSNAME.ReadProperty(state.Start, channel), (object)CLASSNAME.ReadProperty(state.End, channel),
                        (object)CLASSNAME.ReadProperty(state.Current, channel), time));
            } else if (progress != null) state.Current = CLASSNAME.CallFunction(progress, CLASSNAME.Undefined, state.Start, state.End, state.Current, time);
            else state.Current = DefaultTweenProgress(state, time);
            CLASSNAME.WriteProperty(run.Target, property.Name, state.Current);
            if (ratio >= 1 && property.OnComplete != null) CLASSNAME.CallFunction(property.OnComplete, CLASSNAME.Undefined);
        }
        if (run.Active && step.OnUpdate != null) CLASSNAME.CallFunction(step.OnUpdate, CLASSNAME.Undefined, run.Target, ratio);
        if (run.Active && ratio >= 1 && step.OnComplete != null) CLASSNAME.CallFunction(step.OnComplete, CLASSNAME.Undefined, run.Target);
    }

    private TweenStep ComposeTweens(object[] args, bool parallel) {
        var branches = new System.Collections.Generic.List<TweenBranch>();
        double duration = 0;
        foreach (object arg in args) {
            var branch = new TweenBranch {Offset = parallel ? 0 : duration};
            if (arg is CLASSNAMEObject source && source.Slot is TweenBuilder builder) {
                branch.Steps = builder.Steps.ToArray();
                if (branch.Steps.Length == 0) continue;
                if (modernTweenOptions) branch.Owner = source;
            } else {
                if (modernTweenOptions || !CLASSNAME.IsCallable(CLASSNAME.ReadProperty(arg, "getDuration")))
                    throw CLASSNAME.ThrowError("TypeError", "A child tween or finite action is required");
                var action = arg;
                double seconds = CLASSNAME.ToNumber((object)CLASSNAME.InvokeMember(action, "getDuration", new object[0]));
                branch.Steps = new[] {new TweenStep {
                    Duration = seconds, Properties = System.Array.Empty<TweenProperty>(),
                    OnStart = Fn(1, (r, a) => CLASSNAME.InvokeMember(action, "startWithTarget", a)),
                    OnUpdate = Fn(2, (r, a) => CLASSNAME.InvokeMember(action, "update", new[] {Arg(a, 1)})),
                    OnComplete = Fn(1, (r, a) => CLASSNAME.InvokeMember(action, "stop", new object[0]))
                }};
            }
            foreach (var step in branch.Steps) branch.Duration += step.Duration;
            duration = System.Math.Max(duration, branch.Offset + branch.Duration);
            branches.Add(branch);
        }
        return new TweenStep {Duration = duration, Branches = branches.ToArray()};
    }

    private object RepeatTween(object receiver, object[] args, bool forever) {
        var steps = TweenOf(receiver).Steps;
        double cycles = forever ? double.PositiveInfinity : System.Math.Floor(CLASSNAME.ToNumber(Arg(args, 0)));
        object child = Arg(args, forever ? 0 : 1);
        TweenStep body;
        if (!CLASSNAME.IsNullish(child)) body = ComposeTweens(new[] {child}, false);
        else {
            if (steps.Count == 0) return receiver;
            body = steps[steps.Count - 1];
            steps.RemoveAt(steps.Count - 1);
        }
        if (!(cycles > 0)) return receiver;
        double seconds = System.Math.Max(TweenEpsilon, body.Duration);
        var branch = new TweenBranch {Steps = new[] {body}, Duration = body.Duration};
        steps.Add(new TweenStep {Branches = new[] {branch}, Cycles = cycles, CycleDuration = seconds,
            Duration = double.IsPositiveInfinity(cycles) ? cycles : cycles * seconds});
        return receiver;
    }

    private void AdvanceBranches(TweenRun run, TweenStep step, double position) {
        if (run.Children == null) run.Children = new TweenRun[step.Branches.Length];
        for (int i = 0; i < step.Branches.Length && run.Active; i++) {
            var branch = step.Branches[i];
            if (position < branch.Offset) continue;
            var child = run.Children[i];
            if (child == null) {
                object target = branch.Owner == null ? null : CLASSNAME.ReadProperty(branch.Owner, "_target");
                child = new TweenRun {Parent = run, Target = CLASSNAME.IsNullish(target) ? run.Target : target,
                                      Steps = branch.Steps, Duration = branch.Duration};
                run.Children[i] = child;
            }
            if (child.Active) AdvanceTweenAt(child, position >= branch.Offset + branch.Duration
                ? branch.Duration : position - branch.Offset);
        }
    }

    private void StepTween(TweenRun run, double delta) {
        if (run.First) run.First = false;
        else run.Elapsed += delta;
        AdvanceTweenAt(run, System.Math.Min(run.Duration, run.Elapsed));
    }

    private void AdvanceTweenAt(TweenRun run, double position) {
        while (run.Active && run.Index < run.Steps.Length) {
            var step = run.Steps[run.Index];
            double end = run.StepStart + step.Duration;
            if (step.Branches != null) {
                double elapsed = position >= end ? step.Duration : position - run.StepStart;
                if (step.Cycles > 0 && !double.IsPositiveInfinity(step.CycleDuration)) {
                    // Finish all elapsed cycles before sampling the next one, including their original callbacks.
                    while (run.Active && run.Cycle < step.Cycles &&
                           elapsed >= (run.Cycle + 1) * step.CycleDuration) {
                        AdvanceBranches(run, step, step.CycleDuration);
                        run.Children = null;
                        run.Cycle++;
                        // Instant callbacks alone cannot consume an infinite number of ticks in one frame.
                        if (double.IsPositiveInfinity(step.Cycles) && step.Branches[0].Duration == 0) {
                            run.StepStart = position;
                            run.Cycle = 0;
                            return;
                        }
                    }
                    if (run.Cycle < step.Cycles && run.Active)
                        AdvanceBranches(run, step, elapsed - run.Cycle * step.CycleDuration);
                } else AdvanceBranches(run, step, elapsed);
                if (position < end) break;
                run.Children = null;
                run.Cycle = 0;
                run.StepStart = end;
                run.Index++;
                continue;
            }
            if (step.Callback != null) {
                run.Index++;
                CLASSNAME.CallFunction(step.Callback, CLASSNAME.Undefined, run.Target);
                continue;
            }
            if (step.Act != null) {
                run.Index++;
                step.Act(run.Target);
                continue;
            }
            if (step.Assign) {
                foreach (var property in step.Properties)
                    CLASSNAME.WriteProperty(run.Target, property.Name, property.Destination);
                run.Index++;
                continue;
            }
            if (run.Values == null) CaptureTweenStart(run);
            if (!run.Active) break;
            double fraction = step.Duration == 0 || position >= end ? 1 : (position - run.StepStart) / step.Duration;
            WriteTweenStep(run, fraction);
            if (fraction < 1) break;
            run.FinishProperties();
            run.StepStart = end;
            run.Index++;
        }
        if (position >= run.Duration) run.Stop();
    }

    private void PruneTweens() {
        if (advancingTweens) return;
        for (int i = tweenTargets.Count - 1; i >= 0; i--) {
            var runs = tweenTargets[i];
            runs.RemoveAll(run => !run.Active);
            if (runs.Count == 0) tweenTargets.RemoveAt(i);
        }
    }

    private object StartTween(object receiver) {
        var builder = TweenOf(receiver);
        object target = CLASSNAME.ReadProperty(receiver, "_target");
        if (!CLASSNAME.Truth(target)) {
            CLASSNAME.Report("warn", new object[] { "Please set target to tween first" });
            return receiver;
        }
        if (builder.Active != null) { builder.Active.Stop(); PruneTweens(); }
        if (builder.Steps.Count == 0) throw CLASSNAME.ThrowError("TypeError", "Cannot start an empty tween");
        if (CLASSNAME.IsUndefined(CLASSNAME.ReadProperty(target, "_id")))
            CLASSNAME.WriteProperty(target, "_id", (double)++nextTweenTargetId);
        var run = new TweenRun { Owner = builder, Target = target, Tag = builder.Tag, Steps = builder.Steps.ToArray() };
        foreach (var step in run.Steps) run.Duration += step.Duration;
        if (run.Duration == 0) run.Duration = TweenEpsilon;
        builder.Active = run;
        var view = new CLASSNAMEObject();
        view.Add("getTag", Fn(0,(r,a)=>run.Tag));
        view.Add("setTag", Fn(1,(r,a)=>{run.Tag=Arg(a,0);return CLASSNAME.Undefined;}));
        view.Add("getTarget", Fn(0,(r,a)=>run.Active ? target : null));
        view.Add("getOriginalTarget", Fn(0,(r,a)=>target));
        view.Add("isDone", Fn(0,(r,a)=>!run.Active));
        run.View=view;
        AddRun(run,false);
        if (run.Steps.Length == 1 && run.Steps[0].Branches == null && run.Steps[0].Callback == null && run.Steps[0].Act == null && !run.Steps[0].Assign) {
            try { CaptureTweenStart(run); }
            catch { run.Stop(); PruneTweens(); throw; }
        }
        return receiver;
    }

    private void AddRun(TweenRun run,bool paused) {
        var group=tweenTargets.Find(runs=>object.ReferenceEquals(runs[0].Target,run.Target));
        if(group==null){group=new System.Collections.Generic.List<TweenRun>();tweenTargets.Add(group);run.Paused=paused;}
        else run.Paused=group[0].Paused;
        group.Add(run);
    }

    private System.Collections.Generic.List<TweenRun> TargetRuns(object target) {
        return tweenTargets.Find(runs=>object.ReferenceEquals(runs[0].Target,target));
    }
    private static object ActionTag(TweenRun run) {
        return run.Action == null ? run.Tag : (object)CLASSNAME.InvokeMember(run.Action,"getTag",new object[0]);
    }

    private void StopTagged(object tag,object target,bool all) {
        foreach (var group in tweenTargets) {
            if(!CLASSNAME.IsNullish(target) && !object.ReferenceEquals(group[0].Target,target))continue;
            foreach(var run in group) {
                if(!run.Active || !CLASSNAME.StrictEqual(ActionTag(run),tag)) continue;
                run.Stop();
                if(!all)break;
            }
        }
        PruneTweens();
    }

    private void InstallActionManager(CLASSNAMEObject director) {
        var manager=new CLASSNAMEObject();
        director.DefineHidden("getActionManager",Fn(0,(r,a)=>manager));
        manager.Add("update", Fn(1,(r,a)=>{AdvanceTweens(CLASSNAME.ToNumber(Arg(a,0)));return CLASSNAME.Undefined;}));
        manager.Add("addAction",Fn(3,(r,a)=>{
            object action=Arg(a,0),target=Arg(a,1);
            var run=new TweenRun{Target=target,Action=action,View=action};
            AddRun(run,CLASSNAME.Truth(Arg(a,2)));
            try{CLASSNAME.InvokeMember(action,"startWithTarget",new[]{target});}
            catch{run.Stop();PruneTweens();throw;}
            return CLASSNAME.Undefined;
        }));
        manager.Add("removeAction",Fn(1,(r,a)=>{
            foreach(var group in tweenTargets)foreach(var run in group)
                if(run.Active && object.ReferenceEquals(run.View,Arg(a,0))){run.Stop();break;}
            PruneTweens();return CLASSNAME.Undefined;
        }));
        manager.Add("removeActionByTag",Fn(2,(r,a)=>{StopTagged(Arg(a,0),Arg(a,1),false);return CLASSNAME.Undefined;}));
        manager.Add("removeAllActionsByTag",Fn(2,(r,a)=>{StopTagged(Arg(a,0),Arg(a,1),true);return CLASSNAME.Undefined;}));
        manager.Add("removeAllActionsFromTarget",Fn(1,(r,a)=>{
            var group=TargetRuns(Arg(a,0));if(group!=null)foreach(var run in group)run.Stop();
            PruneTweens();return CLASSNAME.Undefined;
        }));
        manager.Add("getActionByTag",Fn(2,(r,a)=>{
            var group=TargetRuns(Arg(a,1));
            var run=group?.Find(item=>item.Active && CLASSNAME.StrictEqual(ActionTag(item),Arg(a,0)));
            return run?.View;
        }));
        manager.Add("getNumberOfRunningActionsInTarget",Fn(1,(r,a)=>TargetRuns(Arg(a,0))?.FindAll(run=>run.Active).Count ?? 0));
        foreach(bool pause in new[]{true,false})
            manager.Add(pause?"pauseTarget":"resumeTarget",Fn(1,(r,a)=>{
                var group=TargetRuns(Arg(a,0));if(group!=null)foreach(var run in group)run.Paused=pause;
                return CLASSNAME.Undefined;
            }));
    }

    public void AdvanceTweens(double deltaSeconds) => AdvanceTweens(deltaSeconds, null);

    public void AdvanceTweens(double deltaSeconds, System.Predicate<object> isDestroyedTarget) {
        if (tweenTargets.Count == 0) return;
        if (double.IsNaN(deltaSeconds) || double.IsInfinity(deltaSeconds) || deltaSeconds < 0)
            throw new System.ArgumentOutOfRangeException(nameof(deltaSeconds));
        if (advancingTweens) throw new System.InvalidOperationException("Already advancing source tweens");
        advancingTweens = true;
        try {
            for (int i = 0; i < tweenTargets.Count; i++) {
                var group = tweenTargets[i];
                for (int j = 0; j < group.Count; j++) {
                    var run = group[j];
                    if (!run.Active) continue;
                    if (isDestroyedTarget?.Invoke(run.Target) == true) {
                        run.Stop();
                        continue;
                    }
                    if (run.Paused) continue;
                    try {
                        if(run.Action==null) StepTween(run,deltaSeconds);
                        else {
                            CLASSNAME.InvokeMember(run.Action,"step",new object[]{deltaSeconds});
                            if(run.Active && CLASSNAME.Truth((object)CLASSNAME.InvokeMember(run.Action,"isDone",new object[0]))) {
                                run.Stop();CLASSNAME.InvokeMember(run.Action,"stop",new object[0]);
                            }
                        }
                    }
                    catch { run.Stop(); throw; }
                }
            }
        }
        finally { advancingTweens = false; PruneTweens(); }
    }

    private static void AddAct(CLASSNAMEObject prototype, string name, System.Func<object[], System.Action<object>> make) =>
        prototype.Add(name, Fn(1, (r, a) => { TweenOf(r).Steps.Add(new TweenStep {Act = make(a)}); return r; }));

    private void InstallTweens(CLASSNAMEObject cc) {
        InstallTweenEasing(cc);
        var ctor = new CLASSNAMEFunction(1, (receiver, args, self) => {
            var instance = receiver as CLASSNAMEObject;
            if (instance == null) throw CLASSNAME.ThrowError("TypeError", "Tween requires an object receiver");
            instance.Slot = new TweenBuilder();
            instance.WriteKey("_target", Arg(args, 0));
            return CLASSNAME.Undefined;
        });
        cc.Add("Tween", ctor);
        cc.Add("tween", new CLASSNAMEFunction(1, (r, a, fn) => ctor.Construct(new object[] { Arg(a, 0) })));
        var prototype = (CLASSNAMEObject)ctor.ReadProperty("prototype");
        tweenPrototype = prototype;
        InstallTween24Curves(prototype);
        prototype.Add("then", Fn(1, (receiver, args) => {
            object child = Arg(args, 0);
            if (!modernTweenOptions && !(child is CLASSNAMEObject tween && tween.Slot is TweenBuilder))
                child = CLASSNAME.InvokeMember(child, "clone", System.Array.Empty<object>());
            var group = ComposeTweens(new[] {child}, false);
            if (group.Branches.Length != 0) TweenOf(receiver).Steps.Add(group);
            return receiver;
        }));
        foreach (bool parallel in new[] {false, true}) {
            prototype.Add(parallel ? "parallel" : "sequence", Fn(0, (r, a) => {
                var group = ComposeTweens(a, parallel);
                if (group.Branches.Length != 0) TweenOf(r).Steps.Add(group);
                return r;
            }));
        }
        prototype.Add("union", Fn(0, (r, a) => {
            var steps = TweenOf(r).Steps;
            var group = ComposeTweens(new[] {r}, false);
            steps.Clear();
            if (group.Branches.Length != 0) steps.Add(group);
            return r;
        }));
        prototype.Add("repeat", Fn(2, (r, a) => RepeatTween(r, a, false)));
        prototype.Add("repeatForever", Fn(1, (r, a) => RepeatTween(r, a, true)));
        prototype.Add("delay",Fn(1,(r,a)=>{
            double t=CLASSNAME.ToNumber(Arg(a,0));
            if(double.IsNaN(t)||double.IsInfinity(t)||t<0)throw CLASSNAME.ThrowError("RangeError","Invalid tween delay");
            TweenOf(r).Steps.Add(new TweenStep{Duration=t==0?TweenEpsilon:t,Properties=System.Array.Empty<TweenProperty>()});
            return r;
        }));
        prototype.Add("call",Fn(1,(r,a)=>{
            object callback=Arg(a,0);
            if(!CLASSNAME.IsCallable(callback))throw CLASSNAME.ThrowError("TypeError","Tween callback must be callable");
            TweenOf(r).Steps.Add(new TweenStep{Callback=callback});return r;
        }));
        foreach (bool shown in new[] {true, false})
            AddAct(prototype, shown ? "show" : "hide", a => target => {
                // The renderers of the whole subtree, not the node: its scripts keep running.
                object renderer = CLASSNAME.ReadProperty(cc, modernTweenOptions ? "UIRenderer" : "RenderComponent");
                var found = (System.Collections.IList)CLASSNAME.InvokeMember(target, "getComponentsInChildren", new[] {renderer});
                foreach (object component in found) CLASSNAME.WriteProperty(component, "enabled", shown);
            });
        AddAct(prototype, "removeSelf", a => {
            object cleanup = CLASSNAME.IsUndefined(Arg(a, 0)) ? true : Arg(a, 0);
            return target => CLASSNAME.InvokeMember(target, "removeFromParent", new[] {cleanup});
        });
        prototype.Add("clone", Fn(1, (r, a) => {
            var copy = (CLASSNAMEObject)ctor.Construct(new object[] {Arg(a, 0)});
            var group = ComposeTweens(new[] {r}, false);
            // The copy moves the target it was made for, not the one of the original.
            foreach (var branch in group.Branches) branch.Owner = null;
            if (group.Branches.Length != 0) TweenOf(copy).Steps.Add(group);
            return copy;
        }));
        prototype.Add("tag",Fn(1,(r,a)=>{TweenOf(r).Tag=Arg(a,0);return r;}));
        ctor.Properties.Add("stopAllByTag",Fn(2,(r,a)=>{StopTagged(Arg(a,0),Arg(a,1),true);return CLASSNAME.Undefined;}));
        prototype.Add("to", Fn(3, (r, a) => { TweenOf(r).Steps.Add(CreateTweenStep(a, false)); return r; }));
        prototype.Add("by", Fn(3, (r, a) => { TweenOf(r).Steps.Add(CreateTweenStep(a, true)); return r; }));
        prototype.Add("set", Fn(1, (r, a) => { TweenOf(r).Steps.Add(CreateTweenStep(a, false, true)); return r; }));
        prototype.Add("start", Fn(0, (r, a) => StartTween(r)));
        prototype.Add("stop", Fn(0, (r, a) => { TweenOf(r).Active?.Stop(); PruneTweens(); return r; }));
        prototype.Add("target", Fn(1, (r, a) => { CLASSNAME.WriteProperty(r, "_target", Arg(a, 0)); return r; }));
        ctor.Properties.Add("stopAll", Fn(0, (r, a) => {
            foreach (var runs in tweenTargets) foreach (var run in runs) run.Stop();
            PruneTweens();
            return CLASSNAME.Undefined;
        }));
        ctor.Properties.Add("stopAllByTarget", Fn(1, (r, a) => {
            object target = Arg(a, 0);
            var runs = tweenTargets.Find(group => object.ReferenceEquals(group[0].Target, target));
            if (runs != null) foreach (var run in runs) run.Stop();
            PruneTweens();
            return CLASSNAME.Undefined;
        }));
    }
'''

TEMPLATE += code_host_tween24.TEMPLATE
TEMPLATE += code_host_tween_easing.TEMPLATE.replace('EASING_NAMES', ', '.join(map(json.dumps, code_host_tween_easing.NAMES)))
