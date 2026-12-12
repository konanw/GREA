using System;
using System.Collections.Generic;
using UnityEngine;
using Profile = @@NAMESPACE@@.@@ADAPTER@@Cocos24Registration;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;
using V = @@NAMESPACE@@.@@ADAPTER@@;

namespace Grea
{
    public static partial class SourceEngineNodes
    {
        const string KeyDown = "keydown", KeyUp = "keyup", KeyPressing = "key-pressing", Motion = "devicemotion";
        static readonly (KeyCode key,int code24,int code38)[] hardwareKeys = HardwareKeys().ToArray();
        static object sourceInput, keyboardEvent, motionEvent;
        static bool accelerometer;
        static double motionInterval, elapsedMotion;

        static void InstallSystemInput()
        {
            accelerometer = false;
            motionInterval = 1d / 60;
            elapsedMotion = 0;
            string classPath = ModernEvents ? "cc.Input" : "cc.SystemEvent";
            var type = V.BindDeclaredConstructor(classPath, (r,a) => {
                var hub = (Record)r;
                Profile.BindNodeEvents(hub);
                hub.DefineHidden("dispatchEvent", V.HostFunction(1,(owner,args) => {
                    object evt = Arg(args,0);
                    EmitSystemInput(owner, V.ToStringValue(Key(evt,"type")), evt);
                    return V.Undefined;
                }));
                hub.DefineHidden("removeAll", V.HostFunction(1,(owner,args) => {
                    object value = Arg(args,0);
                    if (value is string) V.InvokeMember(owner,"off",new[] {value});
                    else V.InvokeMember(owner,"targetOff",new[] {value});
                    return V.Undefined;
                }));
                hub.DefineHidden("setAccelerometerEnabled", V.HostFunction(1,(owner,args) => {
                    accelerometer = V.Truth(Arg(args,0));
                    elapsedMotion = 0;
                    return V.Undefined;
                }));
                hub.DefineHidden("setAccelerometerInterval", V.HostFunction(1,(owner,args) => {
                    double seconds = V.ToNumber(Arg(args,0));
                    if (seconds > 0 && !double.IsInfinity(seconds)) motionInterval = seconds;
                    return V.Undefined;
                }));
                return V.Undefined;
            });
            var names = new Record { {"KEY_DOWN",KeyDown}, {"KEY_UP",KeyUp}, {"DEVICEMOTION",Motion} };
            if (ModernEvents) names.Add("KEY_PRESSING",KeyPressing);
            V.BindHostPath(classPath+".EventType", names);
            sourceInput = V.Construct(type,Array.Empty<object>());
            V.BindHostPath(ModernEvents ? "cc.input" : "cc.systemEvent", sourceInput);
            if (ModernEvents) V.BindHostPath("cc.InputEventType", names);
            var codes = KeyboardCodes();
            V.BindHostPath(ModernEvents ? "cc.KeyCode" : "cc.macro.KEY", codes);

            keyboardEvent = BindSystemEvent(ModernEvents ? "cc.EventKeyboard" : "cc.Event.EventKeyboard", (r,a) => {
                object kind = Arg(a,1), input = Arg(a,0);
                string eventType = !ModernEvents ? "keyboard" : kind is bool held ?
                    (held ? KeyDown : KeyUp) : V.ToStringValue(kind);
                EventInit(r, new object[] {eventType, Arg(a,2)});
                bool pressed = ModernEvents ? eventType != KeyUp : V.Truth(kind);
                V.WriteProperty(r, ModernEvents ? "_isPressed" : "isPressed", pressed);
                V.WriteProperty(r, "keyCode", V.IsObject(input) ? Key(input,"keyCode") : input);
                if (ModernEvents) {
                    V.WriteProperty(r, "rawEvent", V.IsObject(input) ? input : (object)V.Undefined);
                    V.WriteProperty(r, "windowId", 0);
                }
                return V.Undefined;
            });
            motionEvent = BindSystemEvent(ModernEvents ? "cc.EventAcceleration" : "cc.Event.EventAcceleration", (r,a) => {
                EventInit(r,new object[] {Motion, Arg(a,1)});
                V.WriteProperty(r,"acc",Arg(a,0));
                return V.Undefined;
            });
            if (ModernEvents) {
                V.BindHostPath("cc.Event.EventKeyboard", keyboardEvent);
                V.BindHostPath("cc.Event.EventAcceleration", motionEvent);
            } else {
                V.BindHostPath("cc.Event.KEYBOARD", "keyboard");
                V.BindHostPath("cc.Event.ACCELERATION", "acceleration");
            }
        }

        static object BindSystemEvent(string name, Func<object,object[],object> init)
        {
            object type = V.BindDeclaredConstructor(name, (r,a) => init(r,a));
            object root = EngineClass("Event");
            object objects = V.GlobalValue("Object");
            V.InvokeMember(objects,"setPrototypeOf",new[] {type,root});
            V.InvokeMember(objects,"setPrototypeOf",new[] {Key(type,"prototype"),Key(root,"prototype")});
            return type;
        }

        static bool Listening(string type) =>
            V.Truth((object)V.InvokeMember(sourceInput,"hasEventListener",new object[] {type}));

        static void EmitSystemInput(object owner, string type, object evt)
        {
            V.WriteProperty(evt,"type",type);
            V.WriteProperty(evt,"target",owner);
            V.WriteProperty(evt,"currentTarget",owner);
            V.WriteProperty(evt,"eventPhase",2);
            try { V.InvokeMember(owner,"emit",new object[] {type,evt}); }
            catch (Exception error) { V.LogSink("error", V.DescribeThrown((object)V.Caught(error))); }
        }

        public static void AdvanceSystemInput(float delta)
        {
            if (sourceInput == null) return;
            bool down = Listening(KeyDown), up = Listening(KeyUp), pressing = ModernEvents && Listening(KeyPressing);
            if (down || up || pressing)
                foreach (var (key,cocos24,cocos38) in hardwareKeys) {
                    int code = ModernEvents ? cocos38 : cocos24;
                    bool started = Input.GetKeyDown(key);
                    if (down && started) SendKey(KeyDown, code);
                    if (pressing && !started && Input.GetKey(key)) SendKey(KeyPressing, code);
                    if (up && Input.GetKeyUp(key)) SendKey(KeyUp, code);
                }
            if (!accelerometer || !SystemInfo.supportsAccelerometer || !Listening(Motion)) return;
            elapsedMotion += delta;
            if (elapsedMotion < motionInterval) return;
            elapsedMotion %= motionInterval;
            var motion = Input.acceleration;
            var sample = new Record { {"x",motion.x}, {"y",motion.y}, {"z",motion.z},
                {"timestamp",(double)DateTimeOffset.UtcNow.ToUnixTimeMilliseconds()} };
            EmitSystemInput(sourceInput, Motion, V.Construct(motionEvent,new object[] {sample,false}));
        }

        static void SendKey(string name, int code)
        {
            object state = ModernEvents ? (object)name : name != KeyUp;
            EmitSystemInput(sourceInput, name, V.Construct(keyboardEvent,new object[] {code,state,false}));
        }

        static List<(KeyCode,int,int)> HardwareKeys()
        {
            var keys = new List<(KeyCode,int,int)>();
            void Same(KeyCode key, int code) => keys.Add((key,code,code));
            for(int i=0;i<26;i++) Same(KeyCode.A+i,65+i);
            for(int i=0;i<10;i++) {
                Same(KeyCode.Alpha0+i,48+i);
                Same(KeyCode.Keypad0+i,96+i);
            }
            for(int i=0;i<12;i++) Same(KeyCode.F1+i,112+i);
            foreach(var (key,code) in new (KeyCode,int)[] {
                (KeyCode.Backspace,8),(KeyCode.Tab,9),(KeyCode.Return,13),(KeyCode.LeftShift,16),
                (KeyCode.LeftControl,17),(KeyCode.LeftAlt,18),(KeyCode.Pause,19),(KeyCode.CapsLock,20),(KeyCode.Escape,27),
                (KeyCode.Space,32),(KeyCode.PageUp,33),(KeyCode.PageDown,34),(KeyCode.End,35),(KeyCode.Home,36),
                (KeyCode.LeftArrow,37),(KeyCode.UpArrow,38),(KeyCode.RightArrow,39),(KeyCode.DownArrow,40),
                (KeyCode.Insert,45),(KeyCode.Delete,46),(KeyCode.KeypadMultiply,106),(KeyCode.KeypadPlus,107),
                (KeyCode.KeypadMinus,109),(KeyCode.KeypadPeriod,110),(KeyCode.KeypadDivide,111),
                (KeyCode.Numlock,144),(KeyCode.ScrollLock,145),(KeyCode.Semicolon,186),(KeyCode.Equals,187),
                (KeyCode.Comma,188),(KeyCode.Minus,189),(KeyCode.Period,190),(KeyCode.Slash,191),
                (KeyCode.BackQuote,192),(KeyCode.LeftBracket,219),(KeyCode.Backslash,220),(KeyCode.RightBracket,221),
                (KeyCode.Quote,222)
            }) Same(key,code);
            keys.Add((KeyCode.RightShift,16,2000));
            keys.Add((KeyCode.RightControl,17,2001));
            keys.Add((KeyCode.RightAlt,18,2002));
            keys.Add((KeyCode.KeypadEnter,13,2003));
            return keys;
        }
    }
}
