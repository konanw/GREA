import itertools

from grea.recovery.unity.unity_shader_variants import keep_runtime_variants, runtime_keywords


def program(keywords, variants):
    lines = ["HLSLPROGRAM"] + [f"#pragma shader_feature_local __ {k}" for k in keywords]
    for i, keys in enumerate(variants):
        lines += ["#" + ("elif " if i else "if ") + " && ".join(("" if k in keys else "!") + f"defined({k})" for k in keywords), "body"]
    return "\n".join([*lines, "#else", "#error Source_variant_unavailable", "#endif", "ENDHLSL"])


def test_keyword_compiled_on_and_off_for_every_material_combination_is_a_runtime_axis():
    materials = [(), ("_A",), ("_A", "_B")]  # _B alone was never compiled, so _A and _B follow materials
    variants = [m + c for m, c in itertools.product(materials, [(), ("UNITY_UI_CLIP_RECT",)])]
    text, changed = keep_runtime_variants("Pass {\n" + program(["UNITY_UI_CLIP_RECT", "_A", "_B"], variants) + "\n}")
    assert changed == ["UNITY_UI_CLIP_RECT"] and "#pragma multi_compile_local __ UNITY_UI_CLIP_RECT\n" in text
    assert "#pragma shader_feature_local __ _A\n#pragma shader_feature_local __ _B\n" in text
    assert keep_runtime_variants(text) == (text, [])


def test_each_pass_is_judged_by_its_own_variants():
    text, changed = keep_runtime_variants(program(["_ON"], [(), ("_ON",)]) + "\n}\nPass {\n" + program(["_ON", "_X"], [(), ("_ON", "_X")]))
    assert changed == ["_ON"] and text.count("multi_compile_local") == 1


def test_renderer_keywords_stay_material_features():
    assert runtime_keywords(["LIGHTPROBE_SH", "_ON"], [(), ("LIGHTPROBE_SH",), ("_ON",), ("LIGHTPROBE_SH", "_ON")]) == ["_ON"]
