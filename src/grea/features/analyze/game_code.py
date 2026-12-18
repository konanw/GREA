"""The game's own JavaScript: its classes and systems, its network layer and messages, and the SDKs it calls.

Published Creator code mixes the engine, adapters, libraries and the game in a few large files. The files are cut at
their module boundaries (``define("…")`` of mini games, ``System.register("chunks:///…")`` of Creator 3,
``cc._RF.push`` of every Creator class) and each piece is classed as engine, library, SDK or game code. Only game,
library and SDK code count as findings; what every engine build carries is not a finding of the game.

Everything here is read from text; nothing is run. Names that do not translate are listed as they are.
"""

import re
from collections import Counter

DEFINE = re.compile(r'define\(\s*"([^"]+)"')
CHUNK = re.compile(r'System\.register\(\s*"chunks:///_virtual/([^"]+)"')
RF = re.compile(r'_RF\.push\(\s*[^,()]{0,40},\s*"([^"]+)"\s*,\s*"([^"]+)"')
ENGINE = ("cocos-js/", "cocos/", "cocos2d-js", "cocos3d-js", "cc.js", "libs/wrapper/", "libs/common/", "adapter",
          "jsb-adapter", "engine-adapter", "@swc/", "src/polyfills", "src/system.bundle", "src/import-map",
          "src/bundle-scripts/", "src/chunks/", "first-screen", "application.", "game.js", "main.js", "laya.", "egret",
          "weapp-adapter", "builtin", "physics", "spine", "box2d", "cannon", "bullet")
ENGINE_CHUNKS = ("cc", "env", "_rollupPluginModLoBabelHelpers.js")
SDK_WORDS = ("sdk", "bridge", "platform")

# System name -> words. A CamelCase word must equal one of them; a lowercase compound name may contain one of four
# or more letters. The longest match decides, so "rankup" (an upgrade) does not count as a ranking.
SYSTEMS = (
    ("活动", ("act", "activity", "festival", "carnival", "celebrate", "anniversary")),
    ("招募与抽卡", ("recruit", "summon", "gacha", "wish", "draw", "lottery", "pray", "luck", "egg")),
    ("充值与商城", ("shop", "store", "mall", "recharge", "charge", "pay", "gift", "pack", "buy", "sell", "bargain", "market",
                "exchange", "discount", "firstpay", "money")),
    ("月卡与特权", ("monthly", "month", "vip", "privilege", "fund", "pass", "battlepass", "weekcard", "monthcard")),
    ("排行", ("rank", "ranking", "leaderboard", "top")),
    ("战斗", ("battle", "fight", "war", "combat", "pvp", "pve", "arena", "skill", "buff", "attack", "boss", "army", "troop",
            "siege", "duel", "formation", "embattle")),
    ("背包与道具", ("bag", "backpack", "inventory", "prop", "goods", "consume")),
    ("装备与养成", ("equip", "equipment", "armour", "armor", "armoury", "weapon", "relic", "rune", "gem", "artifact", "forge",
                "refine", "star", "upgrade", "potential", "talent", "train", "awaken", "evolve", "rankup", "levelup",
                "strengthen", "enhance", "cultivate", "realm")),
    ("角色与伙伴", ("hero", "role", "general", "girl", "pet", "beast", "partner", "mount", "servant", "character", "player",
                "figure", "dress", "skin", "avatar")),
    ("关卡与副本", ("dungeon", "dgn", "stage", "level", "chapter", "map", "tower", "instance", "raid", "patrol", "explore",
                "adventure", "hilltop", "trial", "copy")),
    ("任务与成就", ("task", "quest", "mission", "daily", "achieve", "achievement", "target", "goal")),
    ("社交", ("friend", "guild", "union", "team", "chat", "mail", "clan", "league", "alliance", "marry", "social")),
    ("福利与签到", ("sign", "signin", "checkin", "welfare", "reward", "award", "bonus", "online", "offline")),
    ("登录与账号", ("login", "register", "account", "server", "loading", "launch")),
    ("新手引导", ("guide", "tutorial", "novice", "newbie")),
    ("剧情", ("story", "plot", "drama", "dialog", "dialogue")),
    ("设置与公告", ("setting", "settings", "notice", "announce", "announcement", "option", "feedback")),
    ("平台与 SDK", ("pf", "sdk", "platform", "wechat", "share", "minigame", "wx", "alipay", "bytedance", "douyin", "vivo",
                   "oppo", "huawei", "ios", "android")),
    ("界面框架与通用组件", ("base", "mgr", "manager", "ctrl", "controller", "util", "utils", "tool", "tools", "const", "define",
                     "global", "ui", "view", "comp", "component", "tip", "tips", "popup", "red", "redpoint", "list", "tab",
                     "btn", "button", "label", "scroll", "effect", "anim", "audio", "sound", "timer", "net", "event",
                     "model", "data", "cfg", "config", "res", "loader", "pool", "log", "lang", "i18n", "item", "cell",
                     "panel", "dlg", "dialog", "win", "window", "node", "page", "layer", "render", "mdl", "info", "logic")),
)
FRAMEWORK = SYSTEMS[-1][0]  # only when no specific system matches
_EXACT = {}
_PART = []
for _system, _words in SYSTEMS:
    for _word in _words:
        _EXACT.setdefault(_word, _system)
        if len(_word) >= 4:
            _PART.append((_word, _system))
_PART.sort(key=lambda row: (row[1] == FRAMEWORK, -len(row[0])))
WORD = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")

# Mini-game platform APIs by capability; other names of the platform object are not counted.
APIS = {
    "登录": ("login", "checkSession", "getUserProfile", "getUserInfo", "createUserInfoButton", "authorize", "getSetting"),
    "支付": ("requestPayment", "requestMidasPayment", "requestVirtualPayment", "requestMidasFriendPayment"),
    "广告": ("createRewardedVideoAd", "createInterstitialAd", "createBannerAd", "createCustomAd", "createGridAd",
           "getDirectAdStatusSync"),
    "分享": ("shareAppMessage", "onShareAppMessage", "showShareMenu", "updateShareMenu", "onShareTimeline", "shareToGroup"),
    "订阅消息": ("requestSubscribeMessage", "requestSubscribeSystemMessage"),
    "客服": ("openCustomerServiceConversation",),
    "游戏圈": ("createGameClubButton", "getGameClubData"),
    "跳转小程序": ("navigateToMiniProgram",),
    "统计上报": ("reportEvent", "reportAnalytics", "reportMonitor", "reportScene", "reportPerformance", "getRealtimeLogManager"),
    "开放数据域": ("getOpenDataContext", "setUserCloudStorage", "getFriendCloudStorage"),
    "分包与更新": ("loadSubpackage", "getUpdateManager"),
}
_API = {name: kind for kind, names in APIS.items() for name in names}
PLATFORM_OBJECT = re.compile(r"(?<![\w$.])(wx|tt|qq|swan|ks|qg|my|uc|bl)\.(\w+)\s*\(")
CAPABILITY_WORDS = (("登录", ("login", "logout", "account")), ("支付", ("pay", "recharge", "order", "midas")),
                    ("分享", ("share",)), ("广告", ("advert", "rewardvideo", "videoad", "showad")),
                    ("订阅消息", ("subscribe",)), ("客服", ("customer", "service")),
                    ("统计上报", ("report", "track", "gravity", "analytics")), ("游戏圈", ("club",)),
                    ("侧边栏与推荐", ("sidebar", "feed", "secondfloor")), ("内容安全", ("checkcontent", "msgsec", "msgcheck")))
LIBRARIES = (("MD5", r"\bhex_md5\b|\bmd5\s*\(|/MD5\.js"), ("SHA", r"\bsha1\b|\bsha256\b|/SHA1\.js|/SHA256\.js"),
             ("CryptoJS", r"CryptoJS|cryptojs"), ("AES/DES", r"\bAES\b|/AES\.js|/DES\.js"), ("Base64", r"\b[Bb]ase64\b"),
             ("CRC32", r"\bcrc32\b"), ("二维码", r"qrcode|QRCode"), ("zlib/pako", r"\bpako\b|\bzlib\b|\binflate\("),
             ("protobuf.js", r"\$protobuf|protobuf\.Root|\.encode\([^)]*\)\.finish\(\)"), ("MessagePack", r"msgpack"),
             ("LZ-String", r"LZString"), ("微信加密数据解密", r"WXBizDataCrypt"))
CALL = re.compile(r"\.(\w+)\(\s*(\d{3,6})\s*[,)]")
# Functions that send a message by number, and functions that register a handler for one, judged by their name.
SENDING = re.compile(r"(?i)^(send|req|request|rpc|emit|ask)\w*$|^\w*(send|req|request|rpc)\w*$|^\w*(net|msg|proto|cmd)$")
REGISTERING = re.compile(r"(?i)^(reg|register|listen|handle|bind|on|add|sub)\w*(net|msg|proto|cmd|handler|listener)\w*$|^(reg|listen)\w*$")
HANDLER = re.compile(r"[.,{]\s*([a-zA-Z]{1,6})(\d{4,6})\s*[=:]\s*function")
CONFIG_NAME = re.compile(r"(?i)^[a-z][\w/.-]{0,80}?(_cfg|_config|_conf|_table|_tbl|cfg|config|conf)$|^(cfg|config|configs|conf)/[\w/.-]+$")
STRINGS = re.compile(r'\[\s*"[^"\\\n]{1,80}"(?:\s*,\s*"[^"\\\n]{1,80}"){2,}\s*\]')
ARRAY_NAME = re.compile(r'(?:\(\s*"(\w+)"\s*,|(\w+)\s*[=:])\s*$')
CONFIG_USE = re.compile(r'\.(get\w*(?:Cfg|Config|Conf|Table)\w*|\w*(?:Cfg|Config)Data)\(\s*"([\w/.-]{2,80})"')
CONFIG_URL = re.compile(r'"([\w./-]*(?:config|cfg|conf|table)s?/)"\s*\+\s*[\w.$]+\s*\+\s*"(\.\w{2,5})')
CONFIG_BUNDLE = re.compile(r'\.load\w*\(\s*[\w.$]+\s*,\s*"([\w/]*(?:config|cfg|conf)s?/)"\s*\+')
NAMED = re.compile(r"\.(\w*(?:[Ss]end|[Rr]equest|[Rr]pc)\w*)\(\s*\"([A-Za-z][\w.]{2,40})\"\s*,")


def kind_of(label, chunk):
    lower = label.lower()
    if chunk:
        if label in ENGINE_CHUNKS or "." not in label:
            return "engine"  # helpers and the registration stubs of bundles
        return "game" if lower.endswith((".ts", ".js")) and not lower.endswith((".mjs",)) and "/" not in label else "library"
    if lower.startswith(ENGINE) or "/engine/" in lower:
        return "engine"
    if any(word in lower for word in SDK_WORDS):
        return "sdk"
    return "library"


def regions(location, text):
    """(location, kind, name, start, end) of the modules of one script file."""
    marks = [(m.start(), m.group(1), False) for m in DEFINE.finditer(text)]
    marks += [(m.start(), m.group(1), True) for m in CHUNK.finditer(text)]
    marks.sort()
    if not marks:
        name = location.rsplit("!", 1)[-1]
        return [(location, "engine" if name.rsplit("/", 1)[-1].lower().startswith(ENGINE) else
                 "game" if RF.search(text) else "library", name, 0, len(text))]
    rows = []
    if marks[0][0] > 0:
        rows.append((location, "library", location.rsplit("/", 1)[-1], 0, marks[0][0]))
    for index, (start, name, chunk) in enumerate(marks):
        end = marks[index + 1][0] if index + 1 < len(marks) else len(text)
        kind = kind_of(name, chunk)
        if kind != "engine" and not chunk and RF.search(text, start, end):
            kind = "game"
        rows.append((f"{location}#{name}", kind, name, start, end))
    return rows


def words(name):
    return [word.lower() for word in WORD.findall(name)]


def system_of(name):
    """The system a class belongs to. In a CamelCase name the first word that names a system decides; a lowercase
    compound such as "wishrecruitselit" takes the longest system word it contains. Framework words only decide when
    nothing else does."""
    lower = name.lower()
    for brand in ("wechat", "alipay", "bytedance", "douyin"):
        if brand in lower:
            return "平台与 SDK"
    tokens = words(name)
    specific = [_EXACT[token] for token in tokens if token in _EXACT and _EXACT[token] != FRAMEWORK]
    if specific:
        return specific[0]
    if len(tokens) <= 2:
        for word, system in _PART:
            if word in lower and system != FRAMEWORK:
                return system
    # Framework only when every word is a framework word, e.g. BaseView or RedPointMgr; BuildingComp stays unclassified.
    if tokens and all(_EXACT.get(token) == FRAMEWORK or token.isdigit() or len(token) == 1 for token in tokens):
        return FRAMEWORK
    return None


def analyse(texts):
    """Game code facts of the script files [(location, text)], or None when no game classes are found."""
    pieces, classes = [], []
    for location, text in texts:
        for row in regions(location, text):
            pieces.append((row, text))
            if row[1] == "game":
                classes += [(name, uuid, row[0]) for uuid, name in RF.findall(text, row[3], row[4])]
    sizes = Counter()
    lines = statements = 0
    for (location, kind, name, start, end), text in pieces:
        sizes[kind] += end - start
        if kind == "game":
            lines += text.count("\n", start, end) + 1
            statements += text.count(";", start, end)
    if not classes:
        return None
    names = sorted({name for name, _, _ in classes})
    systems, unclassified = {}, {}
    for name in names:
        system = system_of(name)
        if system:
            systems.setdefault(system, []).append(name)
        else:
            prefix = (words(name) or [name.lower()])[0][:12]
            unclassified.setdefault(prefix, []).append(name)
    order = [system for system, _ in SYSTEMS]
    game_text = [(location, text[start:end]) for (location, kind, name, start, end), text in pieces if kind == "game"]
    other_text = [(location, text[start:end], kind, name) for (location, kind, name, start, end), text in pieces
                  if kind in ("library", "sdk")]
    return dict(
        classes=len(names), declarations=len(classes), bytes=sizes["game"], lines=lines, statements=statements,
        bytesByKind=dict(sizes),
        systems=[dict(name=system, classes=len(systems[system]), examples=systems[system][:12])
                 for system in sorted(systems, key=lambda key: (-len(systems[key]), order.index(key)))],
        unclassified=[dict(prefix=prefix, classes=len(rows), examples=rows[:8])
                      for prefix, rows in sorted(unclassified.items(), key=lambda item: (-len(item[1]), item[0]))],
        network=network(game_text, other_text), platform=platform(game_text, other_text, names), configs=configs(game_text),
        libraries=libraries(game_text, other_text),
        modules=dict(Counter(kind for (_, kind, _, _, _), _ in pieces)))


def network(game_text, other_text):
    transports, frames = [], set()
    for location, text, kind, name in other_text + [(location, text, "game", location.rsplit("#", 1)[-1]) for location, text in game_text]:
        for transport, pattern in (("WebSocket", r"new WebSocket\(|connectSocket\("), ("HTTP", r"XMLHttpRequest|(?<![\w$.])wx\.request\(")):
            if re.search(pattern, text):
                binary = bool(re.search(r'binaryType\s*=\s*"arraybuffer"', text))
                packing = bool(re.search(r"[Pp]ack(?:Stream)?|ByteArray|DataView|writeUint|readUint", text))
                transports.append(dict(kind=transport, module=name, code=kind, binary=binary and transport == "WebSocket",
                                       customPacking=packing and transport == "WebSocket"))
                if binary and transport == "WebSocket":
                    frames.add("binary")
    sent, registered, handled, functions, named = set(), set(), set(), Counter(), set()
    for _, text in game_text:
        for function, number in CALL.findall(text):
            if REGISTERING.match(function):
                registered.add(int(number))
                functions[function] += 1
            elif SENDING.match(function):
                sent.add(int(number))
                functions[function] += 1
        for prefix, number in HANDLER.findall(text):
            handled.add(int(number))
        named.update(name for _, name in NAMED.findall(text))
    ids = sent | registered | handled
    serialization = [name for name, pattern in (("protobuf", r"\$protobuf|protobuf\.Root|\.encode\([^)]*\)\.finish\(\)"),
                                                ("MessagePack", r"msgpack"))
                     if any(re.search(pattern, text) for _, text, _, _ in other_text) or any(re.search(pattern, text) for _, text in game_text)]
    if not serialization and any(row["customPacking"] for row in transports):
        serialization = ["自定义二进制封包"]
    elif not serialization and transports:
        serialization = ["JSON"] if any("JSON.parse" in text for _, text in game_text) else []
    return dict(transports=transports, serialization=serialization,
                messages=dict(count=len(ids) + len(named), ids=len(ids), sent=len(sent), registered=len(registered),
                              handlers=len(handled), named=len(named), functions=dict(functions.most_common(6)),
                              range=[min(ids), max(ids)] if ids else None, examples=sorted(ids)[:12] + sorted(named)[:6]))


def configs(game_text):
    """Configs the game declares in its code: string tables of config names, the names it reads, and the address
    patterns it loads them from (for example ``"config/" + name + ".bin"``)."""
    groups, used, urls, bundles = [], set(), set(), set()
    for location, text in game_text:
        for match in STRINGS.finditer(text):
            values = re.findall(r'"([^"]+)"', match.group(0))
            if sum(bool(CONFIG_NAME.match(value)) for value in values) < 0.8 * len(values):
                continue
            label = ARRAY_NAME.search(text, max(0, match.start() - 60), match.start())
            groups.append(dict(name=(label and (label.group(1) or label.group(2))) or location.rsplit("#", 1)[-1],
                               module=location.rsplit("#", 1)[-1], names=values))
        used.update(name for _, name in CONFIG_USE.findall(text))
        urls.update((folder.lstrip("/"), extension) for folder, extension in CONFIG_URL.findall(text))
        bundles.update(folder.lstrip("/") for folder in CONFIG_BUNDLE.findall(text))
    declared = sorted({name for group in groups for name in group["names"]})
    return dict(declared=declared, groups=[dict(name=group["name"], module=group["module"], count=len(set(group["names"])))
                                           for group in groups],
                used=len(used), usedNotDeclared=sorted(used - set(declared))[:50],
                urls=[dict(folder=folder, extension=extension) for folder, extension in sorted(urls)],
                bundleFolders=sorted(bundles))


def platform(game_text, other_text, names):
    apis = {}
    for _, text in game_text + [(location, text) for location, text, _, _ in other_text]:
        for _, api in PLATFORM_OBJECT.findall(text):
            if api in _API:
                apis.setdefault(_API[api], set()).add(api)
        for api, kind in _API.items():
            if f'"{api}"' in text or f"'{api}'" in text:
                apis.setdefault(kind, set()).add(api)
    wrappers = [name for name in names if any(word in ("pf", "sdk", "platform") for word in words(name))
                or name.lower().endswith(("pf", "sdk"))]
    methods = set()
    for _, text in game_text:
        if any(f'"{name}"' in text[:400] for name in wrappers):
            methods.update(match.lower() for match in re.findall(r"\.(\w{4,40})=function", text))
    capabilities = sorted({kind for kind, keys in CAPABILITY_WORDS for method in methods if any(key in method for key in keys)})
    sdk_modules = sorted({name for _, _, kind, name in other_text if kind == "sdk"})
    return dict(apis={kind: sorted(values) for kind, values in sorted(apis.items())}, wrappers=wrappers[:30],
                capabilities=capabilities, sdkModules=sdk_modules)


def libraries(game_text, other_text):
    modules = sorted({(name, kind) for _, _, kind, name in other_text})
    found = []
    for label, pattern in LIBRARIES:
        where = [name for _, text, _, name in other_text if re.search(pattern, text) or re.search(pattern, name)]
        used = sum(1 for _, text in game_text if re.search(pattern, text))
        if where or used:
            found.append(dict(name=label, modules=sorted(set(where))[:5], gameUses=used))
    return dict(found=found, modules=[dict(name=name, kind=kind) for name, kind in modules])
