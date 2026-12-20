using System.Collections.Generic;
using UnityEngine;

namespace Ferry.Presentation
{
    // Finds room for a short text among those that are shown already. A room is as high as the text and its way up together, so texts that start at
    // different times do not run into each other either.
    public static class TextRoom
    {
        // Right and left of the place, then below it, in turn farther away; above it the next hit would come up.
        static readonly Vector2[] Around = { new Vector2(0, 0), new Vector2(1, 0), new Vector2(-1, 0), new Vector2(0, -1), new Vector2(1, -1), new Vector2(-1, -1), new Vector2(2, 0), new Vector2(-2, 0) };

        // at: where the text should begin; size: of the whole room; reach: how far from the middle the screen goes to each side. free: false when every place is taken; the place asked for is returned then.
        public static Rect Find(Vector2 at, Vector2 size, float reach, IReadOnlyList<Rect> taken, out bool free)
        {
            float most = Mathf.Max(0, reach - size.x / 2); at.x = Mathf.Clamp(at.x, -most, most);
            foreach (var step in Around)
            {
                var room = new Rect(at.x - size.x / 2 + step.x * size.x, at.y + step.y * size.y, size.x, size.y); free = true;
                if (Mathf.Abs(room.center.x) > most + .5f) continue;
                foreach (var one in taken) if (one.Overlaps(room)) { free = false; break; }
                if (free) return room;
            }
            free = false;
            return new Rect(at.x - size.x / 2, at.y, size.x, size.y);
        }
    }
}
