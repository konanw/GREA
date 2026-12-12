// Embed in the source entry for either LTS, with the two named EffectAssets in resources.
function check(condition, name) {
    if (!condition) throw Error("Resource fixture assertion " + name);
}
var loader = engine.loader, type = engine.EffectAsset;
var modern = typeof type.getAll === "function", paths = ["effects/probe.effect", "effects/probe.color"];
var count = 0, returned = false;
var blank = new type();
check(blank instanceof engine.Asset && blank.shaders.length === 0 && blank.techniques.length === 0, "constructor");
if (modern) {
    var renamed = new type("before");
    renamed._uuid = "fixture-registered";
    type.register(renamed);
    renamed.name = "after";
    type.remove("fixture-registered");
    check(type.get("before") === null, "remove renamed effect by registered UUID");
}
loader.loadResArray(paths, type, function (finished, total) {
    check(finished === ++count && total === 2, "progress");
}, function (error, pair) {
    check(returned && !error && pair.length === 2, "array callback");
    var first = pair[0];
    check(first instanceof type && first.shaders[0].name === "probe" && first.techniques.length === 1, "payload");
    check((first !== pair[1]) === modern && paths[1] === (modern ? "effects/probe.color" : "effects/probe"), "extension rules");
    check(loader.getItem(first._uuid).content === first && engine.resources.get("effects/probe", type) === first, "cache");
    loader.loadResDir("effects", type, function (err, assets, urls) {
        check(!err && assets.length === 2 && urls.indexOf("effects/probe.color") >= 0, "directory");
        var uuid = first._uuid;
        if (modern) check(type.get(uuid) === first && type.getAll().probe === first, "effect registry");
        loader.releaseRes("effects/probe", type);
        check(!loader.getItem(uuid) && (!modern || !type.get(uuid)), "release");
        loader.loadRes("effects/missing", type, function (missing) {
            check(!!missing, "error callback");
            loader.loadRes("effects/probe", type, function (retry, reloaded) {
                check(!retry && reloaded !== first && reloaded._uuid === uuid, "reload");
                console.log("GREA native resource fixture passed " + (modern ? "38" : "24"));
                engine.__resourceFixtureComplete = true;
            });
        });
    });
});
returned = true;
