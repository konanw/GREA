using System;
using System.Collections;
using System.Collections.Generic;
using UnityEngine;
using Entry = Grea.SourceSceneLifecycle.Entry;
using Profile = @@NAMESPACE@@.@@ADAPTER@@Cocos24Registration;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;
using Values = @@NAMESPACE@@.@@ADAPTER@@Array;
using V = @@NAMESPACE@@.@@ADAPTER@@;

namespace Grea
{
    internal static class Creator24CollisionManager
    {
        sealed class Sensor
        {
            internal Collider2D Collider;
            internal Entry Entry;
            internal Record World;
            internal int Order;
        }

        static readonly Dictionary<Collider2D,Sensor> sensors = new Dictionary<Collider2D,Sensor>();
        static readonly List<Collider2D> overlaps = new List<Collider2D>();
        static HashSet<(Sensor,Sensor)> contacts = new HashSet<(Sensor,Sensor)>();
        static HashSet<(Sensor,Sensor)> next = new HashSet<(Sensor,Sensor)>();
        static Record manager;
        static int nextOrder;

        internal static void Open()
        {
            sensors.Clear(); contacts.Clear(); next.Clear();
            nextOrder = 0;
            object type = V.BindDeclaredConstructor("cc.CollisionManager", (r,a) => {
                var instance = (Record)r;
                Profile.BindNodeEvents(instance);
                instance.DefineHidden("enabled", false);
                return V.Undefined;
            });
            manager = (Record)V.Construct(type, Array.Empty<object>());
            V.BindHostPath("cc.director.getCollisionManager", V.HostFunction(0, (r,a) => manager));
            SourceSceneLifecycle.CollisionAttached = Track;
        }

        static object EngineValue(string factory, params object[] args) =>
            V.InvokeMember((object)V.GlobalValue("cc"), factory, args);

        static void Track(Entry entry)
        {
            if (entry.NativeKind != "cc.BoxCollider" && entry.NativeKind != "cc.CircleCollider" &&
                entry.NativeKind != "cc.PolygonCollider") return;
            if (!(entry.Spec.native is Collider2D collider) || !collider) return;
            var world = new Record {
                {"aabb", EngineValue("rect", 0, 0, 0, 0)}, {"preAabb", EngineValue("rect", 0, 0, 0, 0)},
                {"matrix", EngineValue("mat4")}, {"radius", 0},
                {"points", collider is CircleCollider2D ? null : new Values()},
                {"position", collider is CircleCollider2D ? EngineValue("v2", 0, 0) : null}
            };
            entry.Value.DefineHidden("world", world);
            sensors[collider] = new Sensor { Collider = collider, Entry = entry, World = world, Order = ++nextOrder };
        }

        static void WriteRect(object target, float x, float y, float width, float height)
        {
            V.WriteProperty(target, "x", x); V.WriteProperty(target, "y", y);
            V.WriteProperty(target, "width", width); V.WriteProperty(target, "height", height);
        }

        static float Number(object target, string name) => (float)V.ToNumber((object)V.Index(target, name));

        static void UpdateWorld(Sensor sensor)
        {
            var world = sensor.World;
            var collider = sensor.Collider;
            object aabb = V.Index(world, "aabb");
            WriteRect((object)V.Index(world, "preAabb"), Number(aabb,"x"), Number(aabb,"y"), Number(aabb,"width"), Number(aabb,"height"));
            Bounds bounds = collider.bounds;
            WriteRect(aabb, bounds.min.x, bounds.min.y, bounds.size.x, bounds.size.y);
            object node = V.Index(sensor.Entry.Value, "node");
            V.InvokeMember(node, "getWorldMatrix", new object[] { V.Index(world, "matrix") });
            if (collider is CircleCollider2D circle) {
                var center = circle.transform.TransformPoint(circle.offset);
                var position = (object)V.Index(world, "position");
                V.WriteProperty(position, "x", center.x);
                V.WriteProperty(position, "y", center.y);
                V.WriteProperty(world, "radius", bounds.extents.x);
                return;
            }
            Vector2[] path;
            if (collider is BoxCollider2D box) {
                var half = box.size * .5f;
                path = new[] { new Vector2(-half.x,-half.y), new Vector2(half.x,-half.y),
                    new Vector2(half.x,half.y), new Vector2(-half.x,half.y) };
            } else {
                var polygon = (PolygonCollider2D)collider;
                path = polygon.pathCount == 0 ? Array.Empty<Vector2>() : polygon.GetPath(0);
            }
            var points = (Values)V.Index(world, "points");
            for (int index = 0; index < path.Length; index++) {
                var point = collider.transform.TransformPoint(collider.offset + path[index]);
                if (index == points.Count) points.Add(EngineValue("v2", point.x, point.y));
                else {
                    object current = points[index];
                    V.WriteProperty(current, "x", point.x);
                    V.WriteProperty(current, "y", point.y);
                }
            }
            while (points.Count > path.Length) points.RemoveAt(points.Count - 1);
        }

        static bool Active(Sensor sensor) => sensor.Entry.Active && sensor.Collider && sensor.Collider.enabled;

        static bool Allows(IList matrix, Sensor a, Sensor b)
        {
            if (a.Entry.Owner == b.Entry.Owner) return false;
            int first = a.Entry.Owner.sourceGroupIndex, second = b.Entry.Owner.sourceGroupIndex;
            if (matrix == null) return first == 0 && second == 0;
            return first >= 0 && first < matrix.Count && matrix[first] is IList row &&
                second >= 0 && second < row.Count && V.Truth(row[second]);
        }

        internal static void Advance()
        {
            if (manager == null || !V.Truth((object)V.Index(manager, "enabled"))) return;
            if (sensors.Count == 0 && contacts.Count == 0) return;
            var active = new List<Sensor>();
            var removed = new List<Collider2D>();
            foreach (var pair in sensors) {
                if (!pair.Key || pair.Value.Entry.Destroyed) removed.Add(pair.Key);
                else if (Active(pair.Value)) active.Add(pair.Value);
            }
            foreach (var collider in removed) sensors.Remove(collider);
            Physics2D.SyncTransforms();
            object game = V.Index((object)V.GlobalValue("cc"), "game");
            var matrix = (object)V.Index(game, "collisionMatrix") as IList;
            foreach (var sensor in active) {
                UpdateWorld(sensor);
                overlaps.Clear();
                sensor.Collider.Overlap(new ContactFilter2D { useTriggers = true }, overlaps);
                foreach (var collider in overlaps)
                    if (sensors.TryGetValue(collider, out var other) && sensor.Order < other.Order &&
                        Active(other) && Allows(matrix, sensor, other))
                        next.Add((sensor, other));
            }
            foreach (var pair in next) Emit(pair, contacts.Contains(pair) ? "onCollisionStay" : "onCollisionEnter");
            foreach (var pair in contacts)
                if (!next.Contains(pair)) Emit(pair, "onCollisionExit");
            (contacts, next) = (next, contacts);
            next.Clear();
        }

        static void Emit((Sensor self,Sensor other) pair, string method)
        {
            SourceSceneLifecycle.DispatchCollision(pair.self.Entry.Owner, method, pair.other.Entry.Value, pair.self.Entry.Value);
            SourceSceneLifecycle.DispatchCollision(pair.other.Entry.Owner, method, pair.self.Entry.Value, pair.other.Entry.Value);
        }
    }
}
