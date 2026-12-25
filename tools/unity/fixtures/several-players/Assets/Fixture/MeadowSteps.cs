using System.Collections.Generic;
using GreaDevelopment.Steps;
using UnityEngine;

/// <summary>The project side of a scene with several players: who this player is, and whom the game shows.</summary>
public sealed class MeadowSteps : GreaStepExtension
{
    [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.BeforeSceneLoad)]
    static void Register()
    {
        GreaStepRunner.Register(new MeadowSteps());
        UnityEngine.SceneManagement.SceneManager.sceneLoaded += (scene, mode) =>
        {
            var game = Object.FindFirstObjectByType<MeadowGame>();
            game.Pushed += () => GreaStepRunner.Hit("stone-1");
            game.StoneFell += (stone, owner) => GreaStepRunner.Fell(stone, owner);
            game.Lost += GreaStepRunner.Away;
            game.Returned += GreaStepRunner.Back;
        };
    }

    public override IEnumerable<KeyValuePair<string, double>> PlayerState() => MeadowGame.Now.Body;

    public override string PlayerName() => MeadowGame.Now != null && MeadowGame.Now.IsIn ? MeadowGame.Own : null;

    // For the walk: a small guide that points at coming in and then at waving.
    public override bool GuideTarget(out GameObject target)
    {
        target = GameObject.Find("Meadow/Enter") ?? GameObject.Find("Meadow/Wave");
        return true;
    }

    // Read from what is drawn, not from what the server said: a figure that is missing on the picture is not seen.
    public override IEnumerable<string> SeenPlayers()
    {
        var people = GameObject.Find("Meadow/People");
        if (people == null)
            return null;
        var names = new List<string>();
        foreach (Transform figure in people.transform)
            names.Add(figure.name.Substring("Player".Length));
        return names;
    }
}
