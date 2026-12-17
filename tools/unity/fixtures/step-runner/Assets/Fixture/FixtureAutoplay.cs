using System.Collections.Generic;
using System.Linq;
using GreaDevelopment.Steps;
using UnityEngine;

// The fixture's project side of autoplay: a "levels" flow that starts the next level from the main window until
// "target" levels are won, a "won-at-least" check, the win count as progress, and the open top-level windows.
sealed class FixtureAutoplay : GreaStepExtension
{
    [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.BeforeSceneLoad)]
    static void Install() => GreaStepRunner.Register(new FixtureAutoplay());

    public override bool? AutoplayCheck(string name, IDictionary<string, object> args) =>
        name == "won-at-least" ? FixtureLevels.Won >= (int)(double)args["levels"] : (bool?)null;

    public override GreaFlowResult AdvanceFlow(GreaStepRunner runner, GreaFlowState state)
    {
        if (state.Flow.Kind != "levels")
            return null;
        int target = (int)(double)state.Flow.Raw["target"];
        int seen = state.Values.TryGetValue("won", out var value) ? (int)value : 0;
        if (FixtureLevels.Won > seen)
        {
            state.Records.Add($"level {FixtureLevels.Won} won");
            runner.RequestCapture($"won-{FixtureLevels.Won}");
            state.Values["won"] = FixtureLevels.Won;
        }
        if (FixtureLevels.Won >= target)
            return GreaFlowResult.Done($"won={FixtureLevels.Won}");
        // "levelSeconds": the longest one battle may last before the flow gives up with a timeout (exit 5).
        var battle = GameObject.Find("BattleWindow");
        if (battle == null)
            state.Values.Remove("battleSince");
        else if (!state.Values.ContainsKey("battleSince"))
            state.Values["battleSince"] = Time.realtimeSinceStartup;
        if (battle != null && state.Flow.Raw.TryGetValue("levelSeconds", out var limit) &&
            Time.realtimeSinceStartup - (float)state.Values["battleSince"] > (double)limit)
            return GreaFlowResult.Timeout($"level {FixtureLevels.Won + 1} longer than {limit}s");
        var main = GameObject.Find("MainWindow");
        if (main == null || new[] { "BattleWindow", "SkillPopup", "VictoryPopup", "RewardPopup" }.Any(name => GameObject.Find(name) != null) ||
            runner.ClosableWindowOpen())
            return GreaFlowResult.Running();
        return GreaFlowResult.Apply(new GreaStep { Root = "MainWindow", Click = "PlayButton", Label = $"start level {FixtureLevels.Won + 1}" });
    }

    public override IEnumerable<GameObject> OpenWindows() => Windows().Where(window => window.name != "MainWindow");

    public override string ProgressToken() => "won=" + FixtureLevels.Won;

    public override string StateSummary() => "won=" + FixtureLevels.Won;

    static IEnumerable<GameObject> Windows()
    {
        var canvas = GameObject.Find("Canvas");
        if (canvas == null)
            yield break;
        foreach (Transform child in canvas.transform)
            if (child.gameObject.activeSelf)
                yield return child.gameObject;
    }
}
