"""What has to be changed for one release of WeChat's Unity converter on one Unity release.

The converter was written for older engines. On a newer one it still reports success, although parts of its work did not take hold.
Every recipe was checked with a real build. Nothing here is applied to another converter or another engine: the converter is
recognised by the content of its files (its version number is not reliable), and each text has to be found exactly once.

The converter itself is not part of GREA. Whoever builds downloads it from REPOSITORY; it is under the MIT licence.
"""

from dataclasses import dataclass

REPOSITORY = "https://github.com/wechat-miniprogram/minigame-tuanjie-transform-sdk"
PACKAGE = "com.qq.weixin.minigame"
SDK_VARIABLE = "GREA_WEIXIN_SDK"


@dataclass(frozen=True)
class Change:
    id: str
    purpose: str
    old: str
    new: str
    # A text of the engine script that is there only when the game uses the part of the engine this change is for.
    # None: every game has it.
    needs: str | None = None


@dataclass(frozen=True)
class Recipe:
    id: str
    commit: str
    sdk_sha256: str
    unity: str
    emscripten: str
    sdk: dict                # file of the converter -> its changes
    texture_library: dict    # colour space of the project -> the converter's library for it, switched on for the web
    modules: tuple           # parts of the engine the converter needs and does not declare; a project may have left them out
    script: tuple            # changes of the engine script, after the converter's own
    start: tuple             # changes of game.js: GREA's own scripts run after the converter's and before the engine
    unmatched: frozenset     # the converter's own rules that find nothing on this engine, by fingerprint; each one was looked at
    unmatched_without: dict  # a text of the engine script -> rules that also find nothing when the game does not use that part
    copies: tuple            # files of the generated package that nothing loads


TAKEN = ("Editor", "Runtime", "LICENSE", "package.json")
# Tools for other platforms, native libraries built for other engines, and shaders that would get into every build through Resources.
LEFT_OUT = (
    "Editor/AHP/GradlePatch/GradleDist", "Editor/AHP/README.md", "Editor/AHP/ahp-build", "Editor/AHP/ahp-integration-demo",
    "Editor/AHP/ahp-minigame-startdemo", "Editor/AHP/jslib-transpile", "Editor/AHP/localAar", "Editor/Baker",
    "Editor/BuildProfile/lib", "Editor/LuaHooker", "Editor/Node", "Editor/TextureEditor", "Editor/convert.exe",
    "Runtime/Baker", "Runtime/playable-default", "Runtime/Plugins/AHP", "Runtime/Plugins/LuaAdaptor",
    "Runtime/Plugins/WxPerfJsBridge.jslib", "Runtime/Plugins/libemscriptenglx-mt-wasmex.a", "Runtime/Plugins/libemscriptenglx-mt.a",
    "Runtime/Plugins/libemscriptenglx.a", "Runtime/Plugins/libemscriptenglx_2021.a", "Runtime/Plugins/wx_perf_2021.a",
    "Runtime/Plugins/wx_perf_2022.a", "Runtime/Plugins/wx-runtime-ahp.dll", "Runtime/Plugins/wx-runtime-ahp.xml",
    # It turns off the engine's own keyboard for phones, which the converter has already connected to the platform's.
    "Runtime/DisableKeyboardInput.cs",
)

_WEB_OFF = "  - first:\n      WebGL: WebGL\n    second:\n      enabled: 0"
TEXTURES = Change("sdk.textures", "打开和工程颜色空间对应的贴图函数库", _WEB_OFF, _WEB_OFF[:-1] + "1")

SDK = {
    "Runtime/WXRuntimeExtDef.cs": (
        Change("sdk.instance-id", "这版引擎去掉了 GetInstanceID", "return unityObject.GetInstanceID();", "return unityObject.GetHashCode();"),),
    "Editor/WXConvertCore.cs": (
        Change("sdk.native-libraries", "不再开关已经去掉或固定好的库", """            // 可能有顺序要求？如果没要求，可挪到此函数外
            if (!isPlayableBuild)
            {
                ProcessWxPerfBinaries();
                ProcessGameDataReporterPlugin();
            }
            // iOS metal 的相关特性
            ProcessWxiOSMetalBinaries();
            // emscriptenglx的相关特性
            ProcessWxEmscriptenGLXBinaries();
            MakeEnvForLuaAdaptor();
            // JSLib
            SettingWXTextureMinJSLib();
""", ""),),
}

# Script of the package -> its source in development/targets.
SCRIPTS = {"grea-calls.js": "WeixinCalls.js", "grea-files.js": "WeixinFiles.js", "grea-screen.js": "WeixinScreen.js"}
_ENGINE = 'import commFrameWork from "./framework";'
_ENTRY = (Change("start.own-scripts", "先载入存档、缺接口和画面大小的处理，再载入引擎", _ENGINE,
                 "".join(f"import './{name[:-3]}';\n" for name in SCRIPTS) + _ENGINE),)
_VIEWS = ", ".join("HEAP" + kind for kind in ("8", "U8", "16", "U16", "32", "U32", "F32", "F64"))
_START = (
    Change("script.old-text-name", "旧的取文字函数名还有人用", "var UTF8ToString=(ptr,",
           "function Pointer_stringify(ptr){return UTF8ToString(ptr)}var UTF8ToString=(ptr,"),
    Change("script.program-source", "程序由启动插件下载", "async function instantiateAsync(binary,binaryFile,imports){",
           'async function instantiateAsync(binary,binaryFile,imports){'
           'if(Module["wasmBin"])return WebAssembly.instantiate(Module["wasmBin"],imports);'
           'if(Module["wasmPath"])return WebAssembly.instantiate(Module["wasmPath"],imports);'),
    Change("script.graphics-options", "告诉平台哪些图形接口不要替换", "var imports={env:wasmImports,wasi_snapshot_preview1:wasmImports};return imports",
           'var imports={env:wasmImports,wasi_snapshot_preview1:wasmImports,wx:{ignore_opt_glue_apis:["glGenTextures","glBindTexture",'
           '"glDeleteTextures","glFramebufferTexture2D","glIsTexture","glCompressedTexImage2D","glGetString"],'
           'wx_disable_wasm_opt:(wx.getDeviceInfo?wx.getDeviceInfo().platform=="ios":wx.getSystemInfoSync().platform=="ios")'
           '?(WXGameKit.config.runtime.contextConfig.contextType==2?1:0):1}};return imports'),
    Change("script.start-order", "等首资源包和程序都好了再开始", "wasmExports=await (createWasm());run();",
           'addRunDependency("wasm-instantiate");addRunDependency("wasm-preloadAssets");'
           'WXGameKit.TimeLogger.timeStart("wasm编译耗时");wasmExports=await (createWasm());'
           'if(Module.wasmInstantiated)Module.wasmInstantiated();removeRunDependency("wasm-instantiate");run();'),
    Change("script.log-waiting", "记录在等什么", 'var addRunDependency=id=>{runDependencies++;Module["monitorRunDependencies"]?.(runDependencies)}',
           'var addRunDependency=id=>{WXGameKit.Logger.eventLog("addRunDependency: ",id);runDependencies++;'
           'Module["monitorRunDependencies"]?.(runDependencies,id)}'),
    Change("script.log-ready", "记录等到了什么", 'var removeRunDependency=id=>{runDependencies--;Module["monitorRunDependencies"]?.(runDependencies);',
           'var removeRunDependency=id=>{WXGameKit.Logger.eventLog("removeRunDependency: ",id);runDependencies--;'
           'Module["monitorRunDependencies"]?.(runDependencies,id);'),
    Change("script.report-abort", "出错时交给启动插件上报", "readyPromiseReject?.(e);throw e}var wasmBinaryFile",
           "if(Module.IsWxGame)window.WXWASMSDK.WXUncaughtException(true);readyPromiseReject?.(e);throw e}var wasmBinaryFile"),
    Change("script.main-loop-name", "启动插件按旧名字找主循环", "var _emscripten_get_now=()=>performance.now();",
           "var _emscripten_get_now=()=>performance.now();WXGameKit.gameInstance.Browser={mainLoop:MainLoop};"),
    Change("script.named-group", "开发者工具转译命名分组时会少带文件", "const sharedAssetsRegex=/(?<baseName>sharedassets", "const sharedAssetsRegex=/(sharedassets"),
    Change("script.named-group-use", "同上，取分组", "sharedAssetsMatch.groups.baseName", "sharedAssetsMatch[1]"),
    Change("script.function-table", "没有这个函数表", "return getWasmTableEntry(cb)(arg1);", 'return dynCallLegacy("vi",cb,[arg1]);'),
)
_FRAME = (
    Change("script.early-resume", "主循环晚于入口建好，启动插件一进入口就来恢复它", "resume(){MainLoop.currentlyRunningMainloop++;",
           "resume(){if(!MainLoop.func)return;MainLoop.currentlyRunningMainloop++;"),
    Change("script.pause-in-background", "切到后台就停", "MainLoop.runIter(iterFunc);if(!checkIsRunning())return;",
           "if(WXGameKit.status.isVisible)MainLoop.runIter(iterFunc);if(!checkIsRunning())return;"),
    Change("script.frame-timer", "计时器换成屏幕刷新", "(mode,value)=>{MainLoop.timingMode=mode;MainLoop.timingValue=value;",
           "(mode,value)=>{if(mode==0){if(value==16){mode=1;value=1}else if(value==33){mode=1;value=2}else if(value==66){mode=1;value=3}}"
           "else if(mode==2){mode=1;value=1}MainLoop.timingMode=mode;MainLoop.timingValue=value;"),
    Change("script.frame-rate", "帧率由平台控制", "}else if(mode==1){MainLoop.scheduler=function MainLoop_scheduler_rAF",
           "}else if(mode==1){MainLoop.timingValue=1;wx.setPreferredFramesPerSecond(60/value);"
           "MainLoop.scheduler=function MainLoop_scheduler_rAF"),
)
_DEVICE = (
    Change("script.sound-start", "声音初始化也交给平台，插件只换了另一种写法的函数", "var _JS_Sound_Init=function(){",
           "var _JS_Sound_Init=function(){return window.WXWASMSDK._JS_Sound_Init();", needs="_JS_Sound_Init"),
    Change("script.one-canvas", "只有一块画布", "var findEventTarget=target=>{", 'var findEventTarget=target=>{return Module["canvas"];'),
    Change("script.compressed-textures", "平台自己压缩的贴图不预先占位", "var _emscripten_glTexStorage2D=(x0,x1,x2,x3,x4)=>GLctx.texStorage2D(x0,x1,x2,x3,x4)",
           "var _emscripten_glTexStorage2D=(x0,x1,x2,x3,x4)=>{window._lastTexStorage2DParams=[x0,x1,x2,x3,x4];"
           "if(x2==36196||x2==37492||x2==37493)return;GLctx.texStorage2D(x0,x1,x2,x3,x4)}"),
    Change("script.ios-float-canvas", "苹果手机不支持浮点画布", 'Module["ctx"]=GLctx=GL.currentContext?.GLctx;',
           'Module["ctx"]=GLctx=GL.currentContext?.GLctx;if(GLctx&&!GLctx.__wxExt&&wx.getSystemInfoSync().platform==="ios"){'
           "GLctx.__wxExt=1;const all=GLctx.getSupportedExtensions()||[];"
           'GLctx.getSupportedExtensions=()=>all.filter(x=>x!=="EXT_color_buffer_float")}'),
    Change("script.random", "没有浏览器的随机数", "var initRandomFill=()=>view=>crypto.getRandomValues(view);",
           "var initRandomFill=()=>view=>{for(let i=0;i<view.length;i++)view[i]=Math.random()*256|0;return view};"),
    Change("script.keyboard-memory", "键盘只在第一次记下内存，内存扩过就失效，改成每次现取", "stringToUTF8, lengthBytesUTF8, HEAP32 })",
           "stringToUTF8, lengthBytesUTF8, get HEAP32() { return HEAP32 } })"),
    Change("script.gamepad", "没有手柄", "try{if(navigator.getGamepads)return", "try{if(navigator.getGamepads&&!Module.IsWxGame)return"),
    Change("script.focus-event", "焦点事件没有内容", "var focusEventHandlerFunc=(e=event)=>{",
           "var focusEventHandlerFunc=e=>{dynCall_iiii(callbackfunc,eventTypeId,JSEvents.focusEvent,userData);return;"),
    Change("script.show-and-hide", "切到后台和回来当作失去和得到焦点", "eventHandler.eventListenerFunc=function(event){",
           'if(eventHandler.eventTypeString==="blur")wx.onHide(()=>eventHandler.handlerFunc());'
           'else if(eventHandler.eventTypeString==="focus")wx.onShow(()=>eventHandler.handlerFunc());'
           "eventHandler.eventListenerFunc=function(event){"),
)
# See WeixinFiles.js. The engine calls it after every file that was written, not only when the game asks for a copy.
_SAVES = (
    Change("script.save-files", "存档和 PlayerPrefs 存进手机，小游戏里没有浏览器的数据库", "syncfs:(mount,populate,callback)=>{IDBFS.getLocalSet(",
           "syncfs:(mount,populate,callback)=>{return GameGlobal.greaFiles.sync(IDBFS,mount,populate,callback);IDBFS.getLocalSet("),
    # The start plugin brings a function of its own, which only makes an empty folder that nothing is copied from.
    Change("script.save-start", "用引擎自己的文件初始化，启动插件带的那个不存盘", 'var unityFileSystemInit=Module["unityFileSystemInit"]||function(){', "var unityFileSystemInit=function(){"),
    Change("script.save-always", "写完一个文件就存，不等游戏自己要求", '{autoPersist:!!Module["autoSyncPersistentDataPath"]}', "{autoPersist:true}"),
)
# Asset bundles stay in the platform's file cache instead of the engine's memory; the engine reads the parts it needs.
_BUNDLES = (
    Change("script.bundle-open", "资源包留在平台的文件缓存里：按编号找文件", "getStreamFromFD(fd){",
           "getStreamFromFD(fd){if(fd>FS.MAX_OPEN_FDS){var wxStream=WXFS.fd2wxStream.get(fd);"
           "if(wxStream==undefined)throw new FS.ErrnoError(8);return wxStream}"),
    Change("script.bundle-exists", "同上，文件在不在", "path=SYSCALLS.calculateAt(dirfd,path);if(amode&~7){return-28}",
           "path=SYSCALLS.calculateAt(dirfd,path);"
           'if(typeof WXFS!=="undefined"&&WXFS.isWXAssetBundle(path)){return WXFS.path2fd.has(path)?0:WXFS.doWXAccess(path,amode)}'
           "if(amode&~7){return-28}"),
    Change("script.bundle-size", "同上，文件多大", "return SYSCALLS.writeStat(buf,FS.stat(path))",
           'if(typeof WXFS!=="undefined"&&WXFS.isWXAssetBundle(path))return SYSCALLS.writeStat(buf,WXFS.wxstat(path));'
           "return SYSCALLS.writeStat(buf,FS.stat(path))"),
    Change("script.bundle-size-at", "同上，相对路径", "return SYSCALLS.writeStat(buf,nofollow?FS.lstat(path):FS.stat(path))",
           'if(typeof WXFS!=="undefined"&&WXFS.isWXAssetBundle(path))return SYSCALLS.writeStat(buf,WXFS.wxstat(path));'
           "return SYSCALLS.writeStat(buf,nofollow?FS.lstat(path):FS.stat(path))"),
    Change("script.bundle-size-open", "同上，已经打开的", "return SYSCALLS.writeStat(buf,FS.fstat(fd))",
           "if(fd>FS.MAX_OPEN_FDS)return SYSCALLS.writeStat(buf,WXFS.wxstat(SYSCALLS.getStreamFromFD(fd).path));"
           "return SYSCALLS.writeStat(buf,FS.fstat(fd))"),
)
_MEMORY = (
    Change("script.memory-views", "平台的脚本从 Module 上读内存，新版引擎不再挂上去", "HEAPF64=new Float64Array(b)}",
           "HEAPF64=new Float64Array(b);Object.assign(Module,{" + _VIEWS + "})}"),
    Change("script.allocate", "同上，分配内存", '_malloc=wasmExports["malloc"];', '_malloc=Module["_malloc"]=wasmExports["malloc"];'),
    Change("script.free", "同上，释放内存", '_free=wasmExports["free"];', '_free=Module["_free"]=wasmExports["free"];'),
    # dynCall itself is only there when the game makes web requests; dynCallLegacy, which it calls, always is.
    Change("script.callbacks", "同上，回调", "var dynCallLegacy=(sig,ptr,args)=>{",
           'Module["dynCall_viii"]=(ptr,...args)=>dynCallLegacy("viii",ptr,args);'
           'Module["dynCall_viiiii"]=(ptr,...args)=>dynCallLegacy("viiiii",ptr,args);'
           'Module["dynCall_viiiiiiii"]=(ptr,...args)=>dynCallLegacy("viiiiiiii",ptr,args);'
           "var dynCallLegacy=(sig,ptr,args)=>{"),
    Change("script.report-full-memory", "内存扩不动时上报", "wasmMemory.grow(pages);updateMemoryViews();return 1}catch(e){}",
           "wasmMemory.grow(pages);updateMemoryViews();return 1}catch(e){WXGameKit.reporter.alarm.malloc("
           '{stage:"WasmMemoryGrowException",error:String(e),oldSize:oldHeapSize,newSize:size})}'),
    Change("script.report-growth", "每次扩内存上报", "var replacement=growMemory(newSize);",
           'WXGameKit.reporter.alarm.malloc({stage:"TryToRealloc",oldSize:oldSize,requestedSize:requestedSize,newSize:newSize});'
           "var replacement=growMemory(newSize);"),
)

# Taken from three games, one without sound and one without web requests; the first set was the same in all of them.
_UNMATCHED = frozenset((
    "00c2f058ee0a 092ad83c4f89 0a584cee33fa 0b887413d15d 0dcdc498b695 0ddd9737099f 0e3a4c996482 0f50f227427c "
    "1287bcfa3291 19202e48bc36 1e40b95cf23f 1e81d6be831e 2a7e7c39d3a0 2c349aa0f8a6 31e4815e31d5 36e6d0a29a32 "
    "3794eb035f29 3b1f1144506b 3d34bf08a3e3 4194546dcb28 446b81a8b7a3 44716918d6ee 49b2d558fc86 4d81f288fdf2 "
    "520b20af1aea 5ac5d94fed22 5ad755bc4fa1 603c2460c173 60a89173edb6 61ac61334a9f 64d363fc35e4 673350b5d219 "
    "68f78ab70671 6f73d3b4aa51 70bde548c86a 74df0f64482a 76c7f76b41dd 78b4b1fe07a4 83855b03450c 86b2df0996b4 "
    "8bb2a27c33f5 9448578ab8ed 94de0813328f 9578053f7cfd 96154fd9c434 96657e2726e1 97361550ed43 9939ce1a932a "
    "9ce5ac33a9a0 9e27ef75f259 9ee12330d43c a07f9bd5ad0a a55f3455924b ac2d7bf8f987 adec5932a8c1 ae3adf35278f "
    "af88afb854d9 b0b23dc22e7c b230a67e2482 b55d71595feb b5c35cbe2079 b7b3d84e68d4 bc9a62998192 bce01bcffb2b "
    "bd4260817019 beef439b0076 c0005ef743f6 c1ed1b4c41aa c3c79db68adb c428291d8492 c56448c2c088 cb997e88baa3 "
    "cd0d72008a89 cdf89ff5b8da cf7e1529b732 d6da8f9ff1b9 df0b3ae3dd7f e452c2a4def6 e57e1bd5b58f e6d7545e3f88 "
    "e81c0378e632 eec0763d1a3c f74b34cd7e41 f7f1bfe01f1c f8c514226c73 fb76b4e4a542 fb9f3475523b fbac53dabf6c "
    "fd174f4771d5 fe1a38dcd220 ff424787fb49 ffbcd6db6093 "
).split())
_UNMATCHED_WITHOUT = {
    "_JS_WebRequest_Send": frozenset((
        "204a7766d337 23deabbc01e7 3d49a18eb8b2 42bcfa3d2205 648fa865199d 8c7a9f35b285 d3c41e25a807 df4c72722283 "
        "eb450b102756 "
    ).split()),
    "GetStreamingAssetsURL": frozenset({"34a06883e511"}),
    "_JS_Sound_GetMetaData": frozenset({"b3d855c086b3"}),
}

RECIPES = (
    Recipe(
        id="weixin-71c054b0-unity-6.7", commit="71c054b05ccde920898277fe9c8e8c2c5a3b8055", sdk_sha256="e4fcd04c244c112dd6bc8a0056dbb1ea2be91ee44368afad4f1bee45e5fb02fd",
        unity="6000.7.1f1", emscripten="4.0.20-git", sdk=SDK,
        texture_library={"gamma": "Runtime/Plugins/SDK-WX-TextureMin-JS-WEBGL2.jslib.meta",
                         "linear": "Runtime/Plugins/SDK-WX-TextureMin-JS-WEBGL2-Linear.jslib.meta"},
        modules=("com.unity.modules.assetbundle",),
        script=_START + _FRAME + _DEVICE + _SAVES + _BUNDLES + _MEMORY, start=_ENTRY, unmatched=_UNMATCHED, unmatched_without=_UNMATCHED_WITHOUT,
        copies=("check-version.js", "events.js", "plugin-config.js", "texture-config.js", "unity-namespace.js", "weapp-adapter.js",
                "unity-sdk", "images", "webgl.wasm.symbols.unityweb", "webgl.wasm.symbols.unityweb.br")),
)
