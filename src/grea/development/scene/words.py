"""The words of the report, for people who make games but do not build renderers."""

# rule: (title, what it is, why a phone gets hot or slow, what usually helps)
RULES = {
    "triangles": ("面数太多", "3D 的东西都由小三角面拼成，面数就是有多少个三角面。", "每一帧每个面都要算一遍位置。面越多，显卡越忙，手机越烫。",
                  "先减最重的那一两个模型；远处换成简化版；镜头永远看不到的背面和底面删掉。"),
    "draws": ("要画的次数太多", "一个物件的一种材质要单独画一次。这里数的是全部摆着的，一眼看到的会少一些。", "每画一次，处理器都要先准备一遍，次数多了处理器先忙不过来，表现为掉帧。",
              "不动的东西合并成一块；同样的物件用同一种材质；小摆件少放几个。"),
    "materials": ("材质太多", "材质决定表面长什么样。换一种材质，就要停下来重新准备一次。", "材质多，准备的次数就多，处理器忙，掉帧。", "几张贴图拼成一张大图，多个物件共用一种材质；几乎一样的材质并成一种。"),
    "bones": ("骨骼太多", "会动的角色靠骨骼带动皮肤，每根骨骼每帧都要算。", "一个角色多几十根不明显，同屏二十个就是几百上千根，处理器会忙不过来。", "手指、飘带、装饰的骨骼能去就去；远处的人用骨骼少的版本。"),
    "texture-memory": ("贴图占的显存太多", "贴图要整张放进显存才能用。显存里的大小和文件大小无关，一张很小的 JPG 也可能占很多。", "超出手机的内存，游戏会被系统直接关掉；数据来回搬，也费电。",
                       "先看最大的几张：缩小一半，显存只剩四分之一；检查有没有压缩；用不到的贴图从材质上拿掉。"),
    "texture-size": ("贴图太大", "贴图的长边超过了预算。", "边长大一倍，显存是四倍。在手机上看，物件往往只占屏幕的一小块，大图看不出差别。", "在导入设置里把 Max Size 调小一档，进游戏看一眼，看不出差别就留着。"),
    "texture-unpacked": ("贴图没有压缩", "贴图有一种显卡能直接读的压缩格式。没压缩的，显存要多占四到九倍。", "占显存，读的时候也费电，手机更烫。",
                         "导入设置里 Compression 改成 Normal。提示边长不是 4 的倍数时，把图改成 4 的倍数，或在手机上用 ASTC。"),
    "texture-no-mipmaps": ("贴图没有缩小图", "离得远时，显卡会改用同一张贴图的小号版本，叫缩小图。", "没有它，远处也要读整张大图，更费电，画面还会闪。", "导入设置里打开 Generate Mipmaps，显存只多三分之一。界面图片不用开。"),
    "lights": ("实时灯太多", "实时灯照到的东西，每一帧都重新算明暗。", "每多一盏，照到的东西就要多算一遍。", "只留一盏太阳光，其余的烘焙进贴图，或用一张发光的图代替。"),
    "realtime-shadows": ("开了实时阴影", "实时阴影要从灯的方向把所有东西再画一遍。", "等于面数和绘制次数翻倍，还多一张大贴图。这是手机发烫最常见的原因。",
                         "灯的 Shadow Type 改成 No Shadows。角色脚下放一张圆形的黑影图；房子和地面的影子烘焙进贴图。"),
    "effects": ("后期效果开得多", "后期效果是整个画面画完以后再加工一遍，例如泛光、景深、调色。", "屏幕上每个点都要重算，屏幕越清楚越费。", "手机上先全关，再一样一样打开看值不值。泛光可以用发光的贴图代替。"),
    "transparent": ("半透明的东西多", "半透明的东西要一层叠一层地画，前面的挡不住后面的。", "同一个点画五层，就是五倍的活。特效、树叶、云雾最容易叠起来。", "能不透明就不透明；树叶用镂空代替半透明；大片的雾和光少叠几层。叠了几层要跑起来才量得出。"),
    "particles": ("粒子太多", "烟、火、光点由很多小片组成，这里数的是同时最多有几片。", "每一片都要算位置，而且大多是半透明的，会叠很多层。", "减少最多同时几片；用少而大的片；做成一张会动的图。"),
    "without-lod": ("远处没有简化版", "复杂的模型应该准备一个面少的版本，离远了自动换上。", "远处只有指甲大，也照样按全部的面来画，白费。", "给这几个模型做一份面数减半的版本，用 LOD Group 挂上。镜头永远很近的游戏，可以在预算里关掉这一项。"),
}
SUBJECTS = {"scene": "场景", "prefab": "预制件", "mesh": "模型", "texture": "贴图"}
# What the numbers of a scene are called in the table, and the limit each is held against.
COLUMNS = (("triangles", "三角面", "triangles"), ("draws", "要画几次", "draws"), ("materials", "材质", "materials"), ("textureMB", "贴图显存 MB", "textureMB"), ("lights", "实时灯", "lights"),
           ("shadowLights", "带阴影的灯", "shadowLights"), ("effects", "后期效果", "effects"), ("transparent", "半透明", "transparent"), ("particles", "粒子", "particles"))
REASONS = {
    "a mesh that is made or set by code": "网格由代码生成，要跑起来才知道有多少面", "a terrain, whose surface depends on the distance": "地形的面数跟远近有关，要跑起来量",
    "the mesh is not in the project": "用到的网格不在工程里", "it is saved in binary form; choose Force Text in the Editor settings of the project": "存成了二进制，读不了；在 Editor 设置里选 Force Text",
    "a Prefab it uses is not in the project": "用到的某个预制件不在工程里", "the material cannot be read": "材质读不出来", "it has no import settings": "没有导入设置",
    "the picture cannot be read": "图片读不出来", "EXR files are not read": "EXR 图片读不了", "the FBX file is written as text; only the usual binary form is read": "FBX 是文本格式的，只读得了常见的二进制格式",
    "it is not imported as a texture": "没有当成贴图导入", "the size of its format is not known": "这种格式占多少显存不清楚",
    "the model has several meshes, and this one cannot be told from its number": "模型里有好几个网格，分不清用的是哪一个"}


def number(value):
    """A number as people say it: 12.3 万, 8,000, 1.5."""
    if value >= 10000:
        return f"{value / 10000:.1f} 万"
    return f"{value:,.0f}" if value == int(value) else f"{value:,.1f}"


def faces(value):
    return f"{value / 10000:.1f} 万面" if value >= 10000 else f"{value:,.0f} 面"


def amount(rule, value):
    """A value with its unit."""
    return {"triangles": faces(value), "without-lod": f"{number(value)} 个", "texture-memory": f"{value:g} MB", "texture-unpacked": f"{value / 1024:.1f} MB" if value >= 1024 else f"{value:g} KB",
            "texture-size": f"{value:g} 像素", "texture-no-mipmaps": f"{value:g} 像素", "bones": f"{value:g} 根", "draws": f"{number(value)} 次", "materials": f"{value:g} 种",
            "effects": f"{value:g} 样", "lights": f"{value:g} 盏", "realtime-shadows": f"{value:g} 盏", "particles": f"{number(value)} 片", "transparent": f"{number(value)} 个"}[rule]
