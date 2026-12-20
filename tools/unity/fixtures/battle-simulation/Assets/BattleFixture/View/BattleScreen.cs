using System;
using System.Collections.Generic;
using System.IO;
using BattleFixture;
using Grea.Game.Battle;
using Grea.Game.Contracts;
using UnityEngine;

// Shows battles of the same rules in real time. The screen only reads the battle; every tick comes from BattleSession.
// GREA_BATTLE_PLAN names a JSON file [{"level":"17","account":{...},"seed":"16 hex digits"}]; the game plays it and ends with 3 when a
// battle was lost, as a test case that fails.
public sealed class BattleScreen : MonoBehaviour
{
    [Serializable] public sealed class Texts { public TextAsset heroes, levels; }
    public Texts texts;
    public float speed = 1;

    TeamGame game; string config; BattleSession session; float time; int next, lost;
    List<object> plan;

    void Start()
    {
        var sources = new Dictionary<string, string> { ["heroes"] = texts.heroes.text, ["levels"] = texts.levels.text };
        game = new TeamGame(sources);
        config = BattleConfig.Version(sources);
        string path = Environment.GetEnvironmentVariable("GREA_BATTLE_PLAN");
        plan = path == null ? null : (List<object>)Json.Parse(File.ReadAllText(path));
        if (float.TryParse(Environment.GetEnvironmentVariable("GREA_BATTLE_SPEED"), out float wanted)) speed = wanted;
        Begin();
    }

    void Begin()
    {
        var entry = plan != null ? (JsonObject)plan[next] : (JsonObject)Json.Parse(
            "{\"level\":\"5\",\"account\":{\"team\":[{\"hero\":\"guard\",\"level\":3},{\"hero\":\"archer\",\"level\":3},{\"hero\":\"mage\",\"level\":3}]}}");
        // A released game takes the seed from its server or from any random source, and keeps it in the record.
        ulong seed = entry["seed"] is string hex ? BattleRecord.Number(hex) : BitConverter.ToUInt64(Guid.NewGuid().ToByteArray(), 0);
        session = new BattleSession(game, new BattleSetup((string)entry["level"], (JsonObject)entry["account"], seed));
        time = 0; next++;
    }

    void Update()
    {
        if (session == null) return;
        var pilot = game.Pilot(session.Setup);
        for (time += Time.unscaledDeltaTime * speed; time >= 1f / game.TicksPerSecond && session.Outcome == BattleOutcome.Running; time -= 1f / game.TicksPerSecond)
        {
            if (plan != null) pilot.Decide(session.Battle, session.Tick + 1, session.Input);
            try { session.Step(); }
            catch (Exception error) { session.Fail(error); Debug.LogException(error); }
        }
        if (session.Outcome == BattleOutcome.Running) return;
        var record = session.Record(config);
        string saved = BattleRecords.Save(record);
        Debug.Log("BATTLE level=" + record.Setup.Level + " seed=" + BattleRecord.Hex(record.Setup.Seed) + " outcome=" + BattleRecord.Name(record.Outcome) + " ticks=" + record.Ticks + " record=" + saved);
        if (record.Outcome != BattleOutcome.Win) { lost++; Debug.Log("BLOCK battle lost level=" + record.Setup.Level); }
        session = null;
        if (plan != null && next < plan.Count) Begin();
        else if (plan != null) Application.Quit(lost > 0 ? 3 : 0);
    }

    void OnGUI()
    {
        if (session == null) return;
        var battle = (TeamBattle)session.Battle;
        GUI.skin.label.fontSize = Screen.width / 24;
        float y = 40;
        void Row(Fighter one, int index)
        {
            GUI.Label(new Rect(20, y, Screen.width, 60), one.Name + "  " + one.Health + " / " + one.Full);
            // A tap starts the hero's skill; the session gives it to the rules in the next tick.
            if (index >= 0 && one.Alive && one.Ready == 0 && GUI.Button(new Rect(Screen.width - 180, y, 160, 50), "skill")) session.Input("skill", index.ToString());
            y += 64;
        }
        for (int i = 0; i < battle.Team.Count; i++) Row(battle.Team[i], i);
        y += 60;
        foreach (var monster in battle.Monsters) Row(monster, -1);
    }
}
