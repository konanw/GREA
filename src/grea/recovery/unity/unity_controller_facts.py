"""Animator controllers and shaders as plain facts: which states play which clips and when they change, and which properties a shader has.

A built controller keeps names as CRC-32 hashes with a table of the texts. A built shader keeps its property list, tags and render
state; the programs are compiled for the graphics chip and cannot be turned back into source.
"""
from grea.recovery.unity.unity_object_tree import number

CONDITIONS = {1: "true", 2: "false", 3: "greater", 4: "less", 6: "equals", 7: "notEqual"}
PROPERTIES = {0: "color", 1: "vector", 2: "float", 3: "range", 4: "texture", 5: "int"}
NONE = 0xFFFFFFFF


def _data(value):
    return value["data"] if isinstance(value, dict) and "data" in value else value


def _kept(**fields):
    return {name: value for name, value in fields.items() if value not in (None, [], "")}


def controller(tree, refer):
    """An ``AnimatorController`` type tree; ``refer`` turns a pointer into a reference, see ``unity_object_tree.Tree``."""
    texts = dict(tree["m_TOS"])
    clips = [refer(pointer) for pointer in tree["m_AnimationClips"]]
    body = tree["m_Controller"]
    machines = [_data(item) for item in body["m_StateMachineArray"]]

    def text(value):
        return texts.get(value, str(value))

    def condition(item):
        return dict(parameter=text(item["m_EventID"]), test=CONDITIONS.get(item["m_ConditionMode"], item["m_ConditionMode"]),
                    value=number(item["m_EventThreshold"]))

    def transition(item, names):
        target = item["m_DestinationState"]
        return _kept(to=names[target] if target < len(names) else "exit", exitTime=number(item["m_ExitTime"]) if item["m_HasExitTime"] else None,
                     duration=number(item["m_TransitionDuration"]),
                     conditions=[condition(_data(part)) for part in item["m_ConditionConstantArray"] if _data(part)["m_EventID"]])

    def state(item, names):
        nodes = [_data(node) for blend in item["m_BlendTreeConstantArray"] for node in _data(blend)["m_NodeArray"]]
        played = [clips[node["m_ClipID"]] for node in nodes if node.get("m_ClipID", NONE) != NONE and node["m_ClipID"] < len(clips)]
        return _kept(name=text(item["m_NameID"]), clips=[clip for clip in played if clip], speed=number(item["m_Speed"]), loop=bool(item["m_Loop"]),
                     transitions=[transition(_data(part), names) for part in item["m_TransitionConstantArray"]])

    layers = []
    for layer in map(_data, body["m_LayerArray"]):
        machine = layer["m_StateMachineIndex"]
        states = [_data(item) for item in machines[machine]["m_StateConstantArray"]] if machine < len(machines) else []
        names = [text(item["m_NameID"]) for item in states]
        layers.append(dict(name=text(layer["m_Binding"]), states=[state(item, names) for item in states]))
    values = _data(body["m_Values"])
    values = values.get("m_ValueArray", []) if isinstance(values, dict) else values
    return dict(name=tree["m_Name"], parameters=[text(_data(item)["m_ID"]) for item in values], clips=clips, layers=layers)


def override(tree, refer):
    """An ``AnimatorOverrideController``: the controller it changes, and which clip is played in place of which."""
    return dict(name=tree["m_Name"], controller=refer(tree["m_Controller"]),
                clips=[dict(original=refer(item["m_OriginalClip"]), clip=refer(item["m_OverrideClip"])) for item in tree["m_Clips"]])


def shader(tree):
    """A built ``Shader``. Shaders of Unity 5.4 and earlier hold their text and have none of this."""
    form = tree.get("m_ParsedForm")
    if not form:
        return dict(name=tree.get("m_Name", ""), source=tree.get("m_Script", "") or None)

    def standard(item):
        kind = item["m_Type"]
        if kind == 4:
            return item["m_DefTexture"]["m_DefaultName"]
        values = [number(item[f"m_DefValue[{i}]"]) for i in range(4)]
        return values if kind < 2 else values[0]

    def state(item):
        return {name.removeprefix("m_"): value["name"] if value.get("name") not in (None, "", "<noninit>") else number(value["val"])
                for name, value in item.items() if isinstance(value, dict) and "val" in value}

    properties = [_kept(name=item["m_Name"], label=item["m_Description"], type=PROPERTIES.get(item["m_Type"], item["m_Type"]), default=standard(item),
                        range=[number(item["m_DefValue[1]"]), number(item["m_DefValue[2]"])] if item["m_Type"] == 3 else None)
                  for item in form["m_PropInfo"]["m_Props"]]
    subshaders = [dict(tags=dict(item["m_Tags"]["tags"]), lod=item["m_LOD"],
                       passes=[dict(name=part["m_State"].get("m_Name", ""), tags=dict(part["m_State"]["m_Tags"]["tags"]), state=state(part["m_State"]))
                               for part in item["m_Passes"]]) for item in form["m_SubShaders"]]
    return dict(name=form["m_Name"], fallback=form.get("m_FallbackName") or None, properties=properties, subshaders=subshaders,
                note="the compiled programs are not exported")
