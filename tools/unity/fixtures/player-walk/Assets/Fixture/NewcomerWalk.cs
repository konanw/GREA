using System.Collections.Generic;
using GreaDevelopment.Steps;
using UnityEngine;

// The fixture's project side of a walk: where the guide points, which dots are lit, what is sent and what the player owns.
sealed class NewcomerWalk : GreaStepExtension
{
    [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.BeforeSceneLoad)]
    static void Install()
    {
        NewcomerGame.Sending += GreaStepRunner.Sent;
        GreaStepRunner.Register(new NewcomerWalk());
    }

    static NewcomerGame Game => NewcomerGame.Current;

    public override bool GuideTarget(out GameObject target)
    {
        target = Game ? Game.GuideTarget() : null;
        return true;
    }

    public override IEnumerable<GameObject> Dots() => Game ? Game.Dots() : new GameObject[0];

    public override IEnumerable<GameObject> OpenWindows() => Game ? Game.OpenWindows() : new GameObject[0];

    public override IEnumerable<KeyValuePair<string, string>> WalkFacts()
    {
        if (!Game)
            yield break;
        yield return new KeyValuePair<string, string>("level", Game.Level.ToString());
        yield return new KeyValuePair<string, string>("guide step", Game.Step.ToString());
    }

    // The fight goes on by itself, so it is progress but no fact of the time line.
    public override string ProgressToken() => Game ? "kills=" + Game.Kills : null;

    public override string StateSummary() => Game ? $"level={Game.Level} step={Game.Step} kills={Game.Kills}" : "";

    public override bool? AutoplayCheck(string name, IDictionary<string, object> args) =>
        name == "guide-done" ? Game && Game.GuideDone : (bool?)null;

    public override long? Owned(string item) => Game && Game.Bag.TryGetValue(item, out var count) ? count : (long?)null;

    // A game reads these from its item table; the fixture has three.
    public override IEnumerable<GreaWalkSource> WalkSources()
    {
        yield return new GreaWalkSource { Item = "gem", From = "签到", Path = new[] { "SignEntry", "@领取" } };
        yield return new GreaWalkSource { Item = "gem", From = "锻造", Path = new[] { "@锻造", "UpgradeButton" } };
        yield return new GreaWalkSource { Item = "gem", From = "商城", Path = new[] { "MallEntry", "Goods10" } };
    }
}
