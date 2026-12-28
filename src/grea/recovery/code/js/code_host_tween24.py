"""Creator 2.4 position-curve methods added to the Tween prototype."""

PATHS = ('cc.Tween.prototype.bezierTo', 'cc.Tween.prototype.bezierBy', 'cc.Tween.prototype.flipX', 'cc.Tween.prototype.flipY',
         'cc.Tween.prototype.blink')

TEMPLATE = r'''
    private static double CubicTween(double start, double first, double second, double end, double time) {
        double back = 1 - time;
        return back * back * back * start + 3 * back * back * time * first
             + 3 * back * time * time * second + time * time * time * end;
    }

    private static double TweenCoordinate(object point, string axis) =>
        CLASSNAME.ToNumber(CLASSNAME.ReadProperty(point, axis));

    private void InstallTween24Curves(CLASSNAMEObject prototype) {
        foreach (string axis in new[] { "X", "Y" })
            AddAct(prototype, "flip" + axis, a => target => CLASSNAME.WriteProperty(target, "scale" + axis,
                -CLASSNAME.ToNumber(CLASSNAME.ReadProperty(target, "scale" + axis))));
        prototype.Add("blink", Fn(3, (receiver, args) => {
            double slice = 1 / CLASSNAME.ToNumber(Arg(args, 1));
            object options = Arg(args, 2);
            if (!CLASSNAME.Truth(options)) options = new CLASSNAMEObject();
            CLASSNAME.WriteProperty(options, "progress", Fn(4, (r, values) => {
                double ratio = CLASSNAME.ToNumber(Arg(values, 3));
                return ratio >= 1 ? Arg(values, 0) : ratio % slice > slice / 2 ? 255 : 0;
            }));
            var properties = new CLASSNAMEObject();
            properties.Add("opacity", 1);
            TweenOf(receiver).Steps.Add(CreateTweenStep(new[] {Arg(args, 0), properties, options}, false));
            return receiver;
        }));
        foreach (bool relative in new[] { false, true }) {
            prototype.Add(relative ? "bezierBy" : "bezierTo", Fn(5, (receiver, args) => {
                object first = Arg(args, 1), second = Arg(args, 2);
                double x1 = TweenCoordinate(first, "x"), y1 = TweenCoordinate(first, "y");
                double x2 = TweenCoordinate(second, "x"), y2 = TweenCoordinate(second, "y");
                object options = Arg(args, 4);
                if (!CLASSNAME.Truth(options)) options = new CLASSNAMEObject();
                CLASSNAME.WriteProperty(options, "progress", Fn(4, (r, values) => {
                    object start = Arg(values, 0), end = Arg(values, 1), current = Arg(values, 2);
                    double t = CLASSNAME.ToNumber(Arg(values, 3));
                    double x = TweenCoordinate(start, "x"), y = TweenCoordinate(start, "y");
                    double dx = relative ? x : 0, dy = relative ? y : 0;
                    CLASSNAME.WriteProperty(current, "x", CubicTween(x, x1 + dx, x2 + dx, TweenCoordinate(end, "x"), t));
                    CLASSNAME.WriteProperty(current, "y", CubicTween(y, y1 + dy, y2 + dy, TweenCoordinate(end, "y"), t));
                    return current;
                }));
                var properties = new CLASSNAMEObject();
                properties.Add("position", Arg(args, 3));
                TweenOf(receiver).Steps.Add(CreateTweenStep(new[] {Arg(args, 0), properties, options}, relative));
                return receiver;
            }));
        }
    }
'''
