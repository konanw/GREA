using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Threading.Tasks;
using Ferry.Config;
using Ferry.Gameplay;
using Ferry.Services;
using Grea.Game.Contracts;
using Grea.Game.Platform;
using UnityEngine;

namespace Ferry.Presentation
{
    // What every window may use. Bootstrap makes one and hands it to the windows; there is no static instance.
    public sealed class App
    {
        public GameSession Session; public IContent Content; public Localization Labels; public Sounds Sounds; public IPlatform Platform; public WindowNavigator Windows; public Offers Offers; public ICloud Cloud;     // Cloud: null where the game knows no server.
       
        public Toast Toast; public Guide Guide; public Shine Shine; public string Version = "", ContentVersion = ""; public float BattleSpeed = 1;

        // ---- text ----

        public string T(string key, params object[] values)
        {
            var text = Labels.Get(key, values.Length == 0 ? null : values.Select(value => Convert.ToString(value, CultureInfo.InvariantCulture)).ToArray());
            return text ?? key;
        }

        public static string Number(long value) => value < 100000 ? value.ToString("N0", CultureInfo.InvariantCulture) : (value / 1000).ToString("N0", CultureInfo.InvariantCulture) + "K";

        // A moment on this device's clock, without the year.
        public static string Time(long seconds) => DateTimeOffset.FromUnixTimeSeconds(seconds).ToLocalTime().ToString("MM-dd HH:mm", CultureInfo.InvariantCulture);

        // "+25%" reads better than "25%" where a share is added.
        static readonly HashSet<Stat> Plain = new HashSet<Stat> { Stat.pierce, Stat.side, Stat.burn, Stat.chain, Stat.skillCost, Stat.energyNow, Stat.knock, Stat.heal, Stat.regen, Stat.shield, Stat.armor, Stat.thorns, Stat.execute, Stat.slow };
        public string Effect(Stat stat, int amount) => T("stat." + stat, Plain.Contains(stat) ? amount.ToString(CultureInfo.InvariantCulture) : "+" + amount.ToString(CultureInfo.InvariantCulture));
        public string Effects(IEnumerable<BoonEffect> effects) => string.Join("\n", effects.Select(one => Effect(one.Stat, one.Amount)));

        // ---- rewards ----

        public Sprite RewardPicture(RewardSum reward) => Content.Picture(reward.Kind switch
        {
            RewardKind.coins => "Icons/coin", RewardKind.pearls => "Icons/pearl", RewardKind.parts => "Icons/parts", RewardKind.gear => "Gear/" + reward.Id, _ => "Crew/" + reward.Id,
        });

        public string RewardName(RewardSum reward) => reward.Kind switch { RewardKind.gear => T("gear." + reward.Id), RewardKind.tokens => T("reward.tokens", T("crew." + reward.Id)), _ => T("reward." + reward.Kind) };

        // ---- windows ----

        public void Open(WindowName id, object data = null) => Watch(Windows.AddView((int)id, data));
        public void Close(WindowName id) => Watch(Windows.HideView((int)id));
        public bool IsOpen(WindowName id) => Windows.IsOpen((int)id);

        // Runs a command of the player: a refusal becomes a message, anything else is an error of the game.
        public bool Try(Action command)
        {
            try { command(); return true; }
            catch (RefusedException refused) { Sounds.Play("refuse"); Toast.Show(T(refused.Code)); }
            catch (Exception error) { Debug.LogException(error); Sounds.Play("refuse"); Toast.Show(T("error.save")); }
            return false;
        }

        public static async void Watch(Task task)
        {
            try { await task; }
            catch (Exception error) { Debug.LogException(error); }
        }
    }
}
