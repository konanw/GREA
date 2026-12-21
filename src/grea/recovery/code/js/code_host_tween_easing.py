"""Creator's published easing curves over a normalized tween interval."""

FAMILIES = ('quad', 'cubic', 'quart', 'quint', 'sine', 'expo', 'circ', 'elastic', 'back', 'bounce')
NAMES = ('constant', 'linear', 'smooth', 'fade') + tuple(
    family + suffix for family in FAMILIES for suffix in ('In', 'Out', 'InOut', 'OutIn')
    if (family, suffix) != ('elastic', 'OutIn'))
PATHS = ('cc.easing', *('cc.easing.' + name for name in NAMES))

TEMPLATE = r'''
    private CLASSNAMEObject tweenEasing;
    private bool modernTweenOptions;

    private void InstallTweenEasing(CLASSNAMEObject cc) {
        tweenEasing = new CLASSNAMEObject();
        foreach (string name in new[] { EASING_NAMES })
            tweenEasing.DefineHidden(name, TweenCurve(name));
        cc.Add("easing", tweenEasing);
    }

    public void UseModernTweenOptions() {
        modernTweenOptions = true;
        CLASSNAME.DeleteProperty(tweenPrototype, "bezierTo");
        CLASSNAME.DeleteProperty(tweenPrototype, "bezierBy");
        foreach (string name in new[] { "flipX", "flipY", "blink" }) CLASSNAME.DeleteProperty(tweenPrototype, name);
        tweenEasing.DefineHidden("elasticOutIn", TweenCurve("elasticOutIn"));
    }

    private static CLASSNAMEFunction TweenCurve(string name) => Fn(1, (r,a) =>
        EaseTween(name, CLASSNAME.ToNumber(Arg(a,0))));

    private object ResolveTweenEasing(object value) {
        if (value is string name) {
            object curve = tweenEasing.ReadKey(name);
            if (!CLASSNAME.IsCallable(curve))
                CLASSNAME.Report("warn", new object[]{ "Unknown tween easing " + name });
            value = curve;
        }
        return CLASSNAME.IsCallable(value) ? value : null;
    }

    private static double EaseTween(string name, double t) {
        switch (name) {
            case "constant": return 0;
            case "linear": return t;
            case "smooth":
                t = System.Math.Max(0, System.Math.Min(1, t));
                return t * t * (3 - 2 * t);
            case "fade":
                t = System.Math.Max(0, System.Math.Min(1, t));
                return t * t * t * (t * (6 * t - 15) + 10);
        }
        int index = name.IndexOfAny(new[] { 'I', 'O' });
        string family = name.Substring(0, index);
        string suffix = name.Substring(index);
        const double overshoot = 1.70158;
        switch (suffix) {
            case "In": return EaseTweenIn(family, t, overshoot);
            case "Out": return 1 - EaseTweenIn(family, 1 - t, overshoot);
            case "InOut":
                return t < 0.5
                    ? EaseTweenIn(family, t * 2, overshoot * 1.525) / 2
                    : 1 - EaseTweenIn(family, (1 - t) * 2, overshoot * 1.525) / 2;
            default:
                return t < 0.5
                    ? (1 - EaseTweenIn(family, 1 - t * 2, overshoot)) / 2
                    : 0.5 + EaseTweenIn(family, t * 2 - 1, overshoot) / 2;
        }
    }

    private static double EaseTweenIn(string family, double t, double overshoot) {
        switch (family) {
            case "quad": return t * t;
            case "cubic": return t * t * t;
            case "quart": return t * t * t * t;
            case "quint": return t * t * t * t * t;
            case "sine": return 1 - System.Math.Cos(t * System.Math.PI / 2);
            case "expo": return t == 0 ? 0 : System.Math.Pow(1024, t - 1);
            case "circ": return 1 - System.Math.Sqrt(1 - t * t);
            case "elastic":
                return t == 0 || t == 1 ? t : System.Math.Pow(1024, t - 1) * System.Math.Cos((t - 1) * System.Math.PI * 5);
            case "back": return t * t * ((overshoot + 1) * t - overshoot);
            default: return 1 - TweenBounceOut(1 - t);
        }
    }

    private static double TweenBounceOut(double t) {
        const double width = 2.75;
        double offset = 0;
        if (t >= 2.5 / width) { t -= 2.625 / width; offset = 0.984375; }
        else if (t >= 2 / width) { t -= 2.25 / width; offset = 0.9375; }
        else if (t >= 1 / width) { t -= 1.5 / width; offset = 0.75; }
        return 7.5625 * t * t + offset;
    }
'''
