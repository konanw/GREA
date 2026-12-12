"""A synthetic Spine 3.8 skeleton that exercises every attachment and timeline type."""

WHITE = 0xFFFFFFFF


def bone(name, parent, **kw):
    b = dict(name=name, parent=parent, rotation=0.0, x=0.0, y=0.0, scaleX=1.0, scaleY=1.0, shearX=0.0, shearY=0.0,
             length=0.0, transform="normal", skin=False, color=0x9B9B9BFF)
    b.update(kw)
    return b


def slot(name, bone_name, attachment=None, **kw):
    s = dict(name=name, bone=bone_name, color=WHITE, dark=None, attachment=attachment, blend="normal")
    s.update(kw)
    return s


def keys(*rows):
    """rows of (time, curve, values-dict)."""
    return [dict(time=t, **values, curve=c) for t, c, values in rows]


EASE = (0.25, 0.0, 0.75, 1.0)


def sample():
    bones = [
        bone("root", None),
        bone("body", "root", rotation=30.0, x=10.5, y=-4.25, length=60.0, scaleX=1.5, color=0xFF0000FF),
        bone("arm", "body", rotation=-45.0, x=60.0, length=40.0, shearX=5.0, shearY=-3.0),
        bone("hand", "arm", x=40.0, transform="noScale", length=10.0),
        bone("target", "root", x=80.0, y=40.0),
        bone("free", "root", transform="onlyTranslation", skin=True, scaleY=0.5),
        bone("rail", "root", y=-50.0, scaleX=0.5, scaleY=0.5),
    ]
    slots = [
        slot("back", "root", "back"),
        slot("body", "body", "torso", color=0xFFEEDDCC, blend="additive"),
        slot("arm", "arm", "sleeve", dark=0x102030),
        slot("hand", "hand", "hand-point", blend="multiply"),
        slot("hit", "body", "hitbox", blend="screen"),
        slot("clip", "root", "mask"),
        slot("rail", "rail", "rail"),
    ]
    ik = [dict(name="reach", order=0, skin=False, bones=["arm", "hand"], target="target", mix=0.75, softness=3.5,
               bendDirection=-1, compress=True, stretch=True, uniform=True),
          dict(name="single", order=3, skin=False, bones=["hand"], target="target", mix=1.0, softness=0.0,
               bendDirection=1, compress=True, stretch=True, uniform=True)]
    transform = [dict(name="follow", order=1, skin=True, bones=["free"], target="body", local=True, relative=False,
                      rotation=12.5, x=3.0, y=-2.0, scaleX=0.25, scaleY=0.0, shearY=4.0, rotateMix=0.5,
                      translateMix=0.8, scaleMix=0.2, shearMix=0.0),
                 dict(name="pin", order=4, skin=False, bones=["rail"], target="root", local=False, relative=True,
                      rotation=0.0, x=0.0, y=0.0, scaleX=0.0, scaleY=0.0, shearY=0.0, rotateMix=1.0,
                      translateMix=1.0, scaleMix=1.0, shearMix=1.0)]
    path = [dict(name="along", order=2, skin=False, bones=["free"], target="rail", positionMode="percent",
                 spacingMode="fixed", rotateMode="chain", rotation=90.0, position=0.25, spacing=12.0, rotateMix=0.0,
                 translateMix=1.0)]
    mesh = dict(type="mesh", name="torso", path=None, color=0xFFFFFF80,
                uvs=[0.0, 0.0, 1.0, 0.0, 1.0, 1.0, 0.0, 1.0], triangles=[0, 1, 2, 2, 3, 0], weighted=False,
                vertices=[-20.0, -30.0, 20.0, -30.0, 20.0, 30.0, -20.0, 30.0], hull=4, edges=[0, 2, 2, 4, 4, 6, 6, 0],
                width=40.0, height=60.0)
    weighted = dict(type="mesh", name="sleeve", path="arm/sleeve", color=WHITE,
                    uvs=[0.0, 0.0, 1.0, 0.0, 0.5, 1.0], triangles=[0, 1, 2], weighted=True,
                    vertices=[2, 2, 0.0, 5.0, 0.75, 3, 1.0, -2.0, 0.25,
                              1, 2, 40.0, 5.0, 1.0,
                              2, 2, 20.0, -5.0, 0.5, 3, 0.0, 0.0, 0.5],
                    hull=3, edges=[0, 2, 2, 4, 4, 0], width=40.0, height=10.0)
    default = {
        "back": {"back": dict(type="region", name="back", path=None, rotation=0.0, x=0.0, y=0.0, scaleX=1.0,
                              scaleY=1.0, width=200.0, height=100.0, color=WHITE),
                 "back2": dict(type="region", name="images/back-alt", path="alt/back", rotation=90.0, x=1.5,
                               y=-2.5, scaleX=0.5, scaleY=2.0, width=64.0, height=32.0, color=0x80808080)},
        "body": {"torso": mesh,
                 "torso-copy": dict(type="linkedmesh", name="torso-copy", path="torso2", color=WHITE, skin=None,
                                    parent="torso", deform=False, width=40.0, height=60.0)},
        "arm": {"sleeve": weighted},
        "hand": {"hand-point": dict(type="point", name="hand-point", rotation=45.0, x=4.0, y=2.0,
                                    color=0xF1F100FF)},
        "hit": {"hitbox": dict(type="boundingbox", name="hitbox", vertexCount=3, weighted=False,
                               vertices=[0.0, 0.0, 10.0, 0.0, 5.0, 8.0], color=0x60F000FF)},
        "clip": {"mask": dict(type="clipping", name="mask", end="arm", vertexCount=4, weighted=False,
                              vertices=[-50.0, -50.0, 50.0, -50.0, 50.0, 50.0, -50.0, 50.0], color=0xCE3A3AFF)},
        "rail": {"rail": dict(type="path", name="rail", closed=False, constantSpeed=True, vertexCount=6,
                              weighted=False, vertices=[-10.0, 0.0, 0.0, 0.0, 10.0, 10.0, 50.0, 10.0, 60.0, 0.0,
                                                        70.0, 0.0], lengths=[1.0, 2.0], color=0xFF7F00FF)},
    }
    extra = dict(name="extra", bones=["free"], ik=[], transform=["follow"], path=[], attachments={
        "body": {"torso-skin": dict(type="linkedmesh", name="torso-alt", path=None, color=0xFF00FFFF, skin=None,
                               parent="torso", deform=True, width=40.0, height=60.0)},
    })
    events = [dict(name="step", int=3, float=0.5, string="left", audio=None),
              dict(name="sound", int=0, float=0.0, string=None, audio="sfx/hit.ogg", volume=0.8, balance=-0.25)]
    animation = dict(
        name="move",
        slots=[
            dict(slot="body", type="color", frames=keys((0.0, EASE, dict(color=WHITE)),
                                                        (0.5, "stepped", dict(color=0xFF000080)),
                                                        (1.0, "linear", dict(color=0x00FF00FF)))),
            dict(slot="arm", type="twoColor", frames=keys((0.0, (0.5, 0.0, 0.5, 1.0), dict(light=WHITE,
                                                                                            dark=0x000000)),
                                                          (1.0, "linear", dict(light=0x336699FF, dark=0x112233)))),
            dict(slot="back", type="attachment", frames=[dict(time=0.0, name="back2"), dict(time=0.5, name=None)]),
        ],
        bones=[
            dict(bone="body", type="rotate", frames=keys((0.0, EASE, dict(angle=170.0)),
                                                         (0.5, "linear", dict(angle=-170.0)),
                                                         (1.0, "linear", dict(angle=10.0)))),
            dict(bone="body", type="translate", frames=keys((0.0, (0.1, 0.2, 0.3, 0.4), dict(x=0.0, y=0.0)),
                                                            (1.0, "linear", dict(x=30.0, y=-15.0)))),
            dict(bone="arm", type="scale", frames=keys((0.0, "stepped", dict(x=1.0, y=1.0)),
                                                       (0.25, EASE, dict(x=1.5, y=0.5)),
                                                       (1.0, "linear", dict(x=2.0, y=0.5)))),
            dict(bone="arm", type="shear", frames=keys((0.0, "linear", dict(x=0.0, y=0.0)),
                                                       (1.0, "linear", dict(x=10.0, y=-5.0)))),
        ],
        ik=[dict(constraint="reach", frames=keys(
            (0.0, EASE, dict(mix=1.0, softness=0.0, bendDirection=1, compress=False, stretch=False)),
            (1.0, "linear", dict(mix=0.25, softness=10.0, bendDirection=-1, compress=True, stretch=True)))),
            dict(constraint="single", frames=keys(
                (0.0, "stepped", dict(mix=0.5, softness=2.0, bendDirection=-1, compress=True, stretch=False)),
                (0.5, "linear", dict(mix=0.5, softness=2.0, bendDirection=1, compress=False, stretch=True))))],
        transform=[dict(constraint="follow", frames=keys(
            (0.0, EASE, dict(rotateMix=1.0, translateMix=0.5, scaleMix=0.25, shearMix=0.0)),
            (1.0, "linear", dict(rotateMix=0.0, translateMix=1.0, scaleMix=1.0, shearMix=1.0))))],
        path=[
            dict(constraint="along", type="position", frames=keys((0.0, EASE, dict(position=0.0)),
                                                                   (1.0, "linear", dict(position=1.0)))),
            dict(constraint="along", type="spacing", frames=keys((0.0, "linear", dict(spacing=12.0)),
                                                                  (1.0, "linear", dict(spacing=20.0)))),
            dict(constraint="along", type="mix", frames=keys((0.0, EASE, dict(rotateMix=0.0, translateMix=1.0)),
                                                              (1.0, "linear", dict(rotateMix=1.0, translateMix=0.5)))),
        ],
        deform=[
            dict(skin="default", slot="body", attachment="torso", frames=keys(
                (0.0, EASE, dict(offset=0, vertices=[])),
                (0.5, "linear", dict(offset=2, vertices=[5.0, -2.5, 0.0, 0.0, 1.25, 3.0])),
                (1.0, "linear", dict(offset=0, vertices=[])))),
            dict(skin="default", slot="arm", attachment="sleeve", frames=keys(
                (0.0, "linear", dict(offset=0, vertices=[1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0])),
                (1.0, "linear", dict(offset=0, vertices=[])))),
        ],
        drawOrder=[dict(time=0.5, offsets=[dict(slot="back", offset=2)]), dict(time=1.0, offsets=[])],
        events=[dict(time=0.25, name="step", int=3, float=0.5, string="left"),
                dict(time=0.75, name="step", int=7, float=1.5, string="right"),
                dict(time=1.0, name="sound", int=0, float=0.0, string=None, volume=0.5, balance=0.25)],
    )
    idle = dict(name="idle", slots=[], bones=[dict(bone="root", type="rotate", frames=keys(
        (0.0, "linear", dict(angle=0.0)), (1.0, "linear", dict(angle=0.0))))], ik=[], transform=[], path=[],
        deform=[], drawOrder=[], events=[])
    return dict(skeleton=dict(hash="synthetic", spine="3.8.99", x=-100.0, y=-50.0, width=200.0, height=100.0,
                              nonessential=True, fps=30.0, images="./images/", audio="./audio/"),
                bones=bones, slots=slots, ik=ik, transform=transform, path=path,
                skins=[dict(name="default", bones=[], ik=[], transform=[], path=[], attachments=default), extra],
                events=events, animations=[animation, idle])
