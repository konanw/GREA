using System.Collections.Generic;
using Ferry.Config;

namespace Ferry.Gameplay
{
    // Rewards as they are shown: one entry per kind, however many tables gave a part of it.
    public sealed class RewardSum
    {
        public RewardKind Kind; public string Id; public int Count;

        public static List<RewardSum> Of(IEnumerable<Reward> rewards)
        {
            var sums = new List<RewardSum>();
            foreach (var one in rewards)
            {
                var same = sums.Find(sum => sum.Kind == one.Kind && sum.Id == one.Id);
                if (same == null) sums.Add(new RewardSum { Kind = one.Kind, Id = one.Id, Count = one.Count }); else same.Count += one.Count;
            }
            return sums;
        }

        public static implicit operator RewardSum(Reward one) => new RewardSum { Kind = one.Kind, Id = one.Id, Count = one.Count };
    }
}
