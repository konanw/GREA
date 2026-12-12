// Target ABI for the selected Emscripten imports on the Unity macOS main thread.
(function (root) {
    "use strict";
    let nextTimer = 1;
    const timers = new Map();
    root.setTimeout = function (fn, delay, ...args) {
        if (typeof fn !== "function") throw TypeError("Expected timer callback");
        const id = nextTimer++;
        timers.set(id, {frame: root.__greaFrame, due: Date.now() + Math.max(0, Number(delay) || 0), fn, args});
        return id;
    };
    root.clearTimeout = function (id) { timers.delete(id); };
    root.__greaHasTimers = function () { return timers.size !== 0; };
    root.__greaTick = function () {
        const now = Date.now();
        for (const [id, timer] of Array.from(timers)) {
            if (root.__greaFrame !== undefined && timer.frame === root.__greaFrame) continue;
            if (timer.due <= now && timers.delete(id)) timer.fn(...timer.args);
        }
    };
    const strings = new Map();
    let nextPointer = 1;
    root.__greaWithText = function (name, value) {
        if (value === null) return root.__greaImports[name](0);
        if (nextPointer > 0x7fffffff) throw RangeError("String handle space exhausted");
        const ptr = nextPointer++;
        strings.set(ptr, value);
        try { return root.__greaImports[name](ptr); }
        finally { strings.delete(ptr); }
    };
    root.UTF8ToString = function (ptr) {
        if (ptr === 0) return "";
        if (!strings.has(ptr)) throw RangeError("Unknown or released UTF-8 string handle");
        const value = strings.get(ptr);
        const end = value.indexOf("\0");
        return end < 0 ? value : value.slice(0, end);
    };
    root.Pointer_stringify = root.UTF8ToString;
    root.Module = {ccall: function (name, result, types, args) {
        const signatures = {SendMessage: "string,string", SendMessageString: "string,string,string",
                            SendMessageFloat: "string,string,number"};
        if (result !== null || !Object.prototype.hasOwnProperty.call(signatures, name) || signatures[name] !== types.join(",") ||
                args.length !== types.length || args.some((arg, i) => typeof arg !== types[i]))
            throw TypeError("Unsupported Unity ccall: " + name);
        root.__greaDeliver(name, ...args);
    }};
})(globalThis);
