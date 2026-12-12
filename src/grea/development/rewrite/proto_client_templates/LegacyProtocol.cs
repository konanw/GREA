using System;
using System.Collections;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Text;
using Type = System.Type;
using Google.Protobuf;
using Google.Protobuf.Reflection;
using Google.Protobuf.WellKnownTypes;
using Grea.Client.V1;
using Server = Grea.Server.V1;
using Packet = Grea.LegacyPacketContract;

namespace Grea.GeneratedProtocolRuntime
{
    public static partial class LegacyProtocol
    {
        const string TypePrefix = "type.googleapis.com/";
        static readonly Lazy<TypeRegistry> Registry = new Lazy<TypeRegistry>(() => TypeRegistry.FromFiles(Schemas));
        static readonly ConcurrentDictionary<(string, Type), Shape> Shapes =
            new ConcurrentDictionary<(string, Type), Shape>();
        static readonly UTF8Encoding Utf8 = new UTF8Encoding(false, true);
        static readonly Lazy<JsonFormatter> Formatter = new Lazy<JsonFormatter>(() =>
            new JsonFormatter(JsonFormatter.Settings.Default.WithTypeRegistry(Registry.Value)));
        static readonly Lazy<JsonParser> Parser = new Lazy<JsonParser>(() =>
            new JsonParser(JsonParser.Settings.Default.WithTypeRegistry(Registry.Value)));

        public static string ToProtoJson(IMessage message) => Formatter.Value.Format(message);
        public static T FromProtoJson<T>(string json) where T : IMessage<T>, new() => Parser.Value.Parse<T>(json);

        public sealed class RequestContext
        {
            public int Cmd { get; }
            public uint Echo { get; }
            public string Kind { get; }
            public string Branch { get; internal set; }
            public string OperationId { get; }
            internal string ConfigVersion { get; }
            internal IMessage Payload { get; }
            internal RequestRoute Route { get; }
            internal RequestContext(int cmd, uint echo, string operationId, string config, IMessage payload, RequestRoute route)
            {
                Cmd = cmd; Echo = echo; OperationId = operationId; ConfigVersion = config ?? "";
                Kind = route.Kind; Payload = payload; Route = route;
            }

            // A retry can reuse this context, including the unmodified operation ID and payload.
            public ClientFrame Frame(string playerId) => new ClientFrame
            {
                Execute = new ExecuteRequest
                {
                    PlayerId = playerId,
                    Command = new Server.Command
                    {
                        Kind = Kind, OperationId = OperationId, ConfigVersion = ConfigVersion,
                        Payload = Any.Pack(Payload)
                    }
                }
            };
        }

        public sealed class Projection
        {
            public Packet Packet { get; }
            public bool Notification { get; }
            public string Branch { get; }
            internal Projection(Packet packet, bool notification, string branch)
            {
                Packet = packet; Notification = notification; Branch = branch;
            }
        }

        public sealed class Result
        {
            public Server.CommandResult Standard { get; }
            public IMessage Outcome { get; }
            public IReadOnlyList<Projection> Packets { get; }
            internal Result(Server.CommandResult standard, IMessage outcome, IReadOnlyList<Projection> packets)
            {
                Standard = standard; Outcome = outcome; Packets = packets;
            }
        }

        public static RequestContext Prepare(Packet packet, string operationId, string configVersion)
        {
            if (packet == null) throw new ArgumentNullException(nameof(packet));
            if (operationId == null || !Guid.TryParseExact(operationId, "N", out _) || operationId != operationId.ToLowerInvariant())
                throw new ArgumentException("Operation ID must be 32 lowercase hex digits.", nameof(operationId));
            var cmd = Convert.ToInt32(Get(packet.Head, "Cmd"));
            var echo = Convert.ToUInt32(Get(packet.Head, "Echo"));
            var route = Route(cmd);
            var source = Get(packet.Body, route.Member);
            if (source == null) throw new InvalidDataException($"Request {cmd} has no {route.Member}.");
            var context = new RequestContext(cmd, echo, operationId, configVersion, Encode(route.Payload, source), route);
            context.Branch = Classify(cmd, context, false, false);
            return context;
        }

        public static Result Decode(RequestContext request, Server.CommandResult result)
        {
            if (result == null || result.OperationId != request.OperationId)
                throw new InvalidDataException("Result operation ID does not match the request.");
            var outcome = result.Result == null ? null : Unpack(result.Result, request.Route.Outcome);
            var packets = result.Replayed || result.View == null ? Array.Empty<Projection>() :
                ProjectView(result.View, request.Route.View, request, result.ServerTime);
            return new Result(result, outcome, packets);
        }

        public static IReadOnlyList<Projection> DecodeRead(Server.ReadReply reply, string bundleTypeUrl)
        {
            return reply?.View == null ? Array.Empty<Projection>() :
                ProjectView(reply.View, bundleTypeUrl, null, reply.ServerTime);
        }

        public static Projection DecodePush(Push push)
        {
            if (push?.Payload == null) throw new InvalidDataException("Push has no payload.");
            // Unmapped typed topics can be consumed through the original Push event.
            // Legacy projections that require an originating operation fail explicitly.
            return Reply(push.Payload.TypeUrl) == null ? null : Project(push.Payload, true, null, null);
        }

        internal static IReadOnlyList<Projection> ProjectPush(Push push)
        {
            if (push?.Payload?.TypeUrl == BundleType)
                return Bundle(push.Payload, BundleType, null, null);
            var single = DecodePush(push);
            return single == null ? Array.Empty<Projection>() : new[] { single };
        }

        static Projection[] ProjectView(Any value, string bundleTypeUrl, RequestContext context, Timestamp timestamp)
        {
            if (value.TypeUrl == bundleTypeUrl) return Bundle(value, bundleTypeUrl, context, timestamp);
            var route = View(value.TypeUrl);
            if (route == null)
            {
                return Reply(value.TypeUrl) == null ? Array.Empty<Projection>() :
                    new[] { Project(value, context == null, context, timestamp) };
            }
            var source = Unpack(value);
            var field = source.Descriptor.FindFieldByName(route.Source).Accessor.GetValue(source);
            if (field == null) return Array.Empty<Projection>();
            var projected = Descriptor(route.Reply).Parser.ParseFrom(ByteString.Empty);
            projected.Descriptor.FindFieldByName(route.Target).Accessor.SetValue(projected, field);
            return new[] { Project(Any.Pack(projected), true, context, timestamp) };
        }

        static Projection[] Bundle(Any value, string expected, RequestContext context, Timestamp timestamp)
        {
            var message = Unpack(value, expected);
            var replies = message.Descriptor.FindFieldByName("replies");
            if (replies == null || !replies.IsRepeated)
                throw new InvalidDataException($"View {value.TypeUrl} has no ordered replies.");
            var list = (IList)replies.Accessor.GetValue(message);
            var values = new Any[list.Count];
            var notifications = new bool[list.Count];
            var commands = new HashSet<int>();
            for (var i = 0; i < list.Count; i++)
            {
                var reply = (IMessage)list[i];
                var payload = (Any)reply.Descriptor.FindFieldByName("payload").Accessor.GetValue(reply);
                var route = FindReply(payload);
                values[i] = payload;
                commands.Add(route.Cmd);
                notifications[i] = (bool)reply.Descriptor.FindFieldByName("notification").Accessor.GetValue(reply);
            }
            var packets = new Projection[list.Count];
            for (var i = 0; i < list.Count; i++)
                packets[i] = Project(values[i], notifications[i], context, timestamp, commands);
            return packets;
        }

        static ReplyRoute FindReply(Any value)
        {
            if (value == null) throw new InvalidDataException("Reply has no Any payload.");
            return Reply(value.TypeUrl) ?? throw new NotSupportedException($"No legacy reply for {value.TypeUrl}.");
        }

        static Projection Project(Any value, bool notification, RequestContext context, Timestamp timestamp,
            HashSet<int> commands = null)
        {
            var route = FindReply(value);
            if (context == null && RequiresReplyContext(route.Cmd))
                throw Unsupported(route.Cmd, "reply requires an originating operation");
            var message = Unpack(value);
            var packet = new Packet();
            InitializeHeader(packet.Head);
            Set(packet.Head, "Cmd", route.Cmd);
            Set(packet.Head, "Echo", notification || context == null ? 0u : context.Echo);
            if (timestamp != null) Set(packet.Head, "SvrTime", timestamp.Seconds);
            Set(packet.Body, route.Member, Decode(message, route.LegacyType));
            return new Projection(packet, notification || context == null,
                context == null ? null : Classify(route.Cmd, context, notification, true, message, commands));
        }

        static MessageDescriptor Descriptor(string url)
        {
            if (url == null || !url.StartsWith(TypePrefix, StringComparison.Ordinal))
                throw new InvalidDataException($"Invalid Any URL {url}.");
            return Registry.Value.Find(url.Substring(TypePrefix.Length)) ??
                throw new InvalidDataException($"Unknown Any URL {url}.");
        }

        static IMessage Unpack(Any value, string expected = null)
        {
            if (expected != null && value.TypeUrl != expected)
                throw new InvalidDataException($"Expected Any {expected}, received {value.TypeUrl}.");
            return Descriptor(value.TypeUrl).Parser.ParseFrom(value.Value);
        }

        static IMessage Encode(string url, object source, long? selection = null)
        {
            var result = Descriptor(url).Parser.ParseFrom(ByteString.Empty);
            var shape = GetShape(url, source.GetType());
            foreach (var f in shape.Fields)
            {
                if (!f.Present(source) || (shape.Union && selection != f.Value)) continue;
                var field = result.Descriptor.FindFieldByNumber(f.Number);
                var value = Get(source, f.Name);
                if (f.Bound >= 0)
                {
                    var array = (Array)value;
                    var count = f.Count == null ? f.Bound : Convert.ToInt32(Get(source, f.Count));
                    CheckCount(f, count, array?.Length ?? 0);
                    var list = (IList)field.Accessor.GetValue(result);
                    for (var i = 0; i < count; i++) list.Add(EncodeValue(f, field, array.GetValue(i), null));
                }
                else field.Accessor.SetValue(result, EncodeValue(f, field, value,
                    f.Select == null ? (long?)null : Convert.ToInt64(Get(source, f.Select))));
            }
            if (shape.Union && !Array.Exists(shape.Fields, f => f.Value == selection))
                throw new InvalidDataException($"Unknown oneof selector {selection} for {url}.");
            return result;
        }

        static object EncodeValue(FieldMap map, FieldDescriptor field, object value, long? selection)
        {
            if (field.FieldType == FieldType.Message)
                return value == null ? throw new InvalidDataException($"Missing legacy field {map.Name}.") :
                    Encode(TypePrefix + field.MessageType.FullName, value, selection);
            if (field.FieldType == FieldType.String) return CheckString((string)value, map);
            value = map.Transform(value, true);
            switch (field.FieldType)
            {
                case FieldType.UInt32: return Convert.ToUInt32(value);
                case FieldType.Int32: return Convert.ToInt32(value);
                case FieldType.UInt64: return Convert.ToUInt64(value);
                case FieldType.Int64: return Convert.ToInt64(value);
                case FieldType.Float: return Convert.ToSingle(value);
                case FieldType.Double: return Convert.ToDouble(value);
                default: throw new NotSupportedException($"Unsupported protobuf field {field.FullName}.");
            }
        }

        static object Decode(IMessage source, Type target, long? selection = null)
        {
            var url = TypePrefix + source.Descriptor.FullName;
            var shape = GetShape(url, target);
            var result = Activator.CreateInstance(target);
            var selected = false;
            // Set guard, count and selector fields before consulting them. Generated
            // legacy layouts can declare discriminators after the dependent field.
            foreach (var f in shape.Fields)
                if (f.Bound < 0 && f.Guards.Length == 0 && !shape.Union &&
                    source.Descriptor.FindFieldByNumber(f.Number).FieldType != FieldType.Message)
                    DecodeField(source, result, f);
            foreach (var f in shape.Fields)
            {
                var field = source.Descriptor.FindFieldByNumber(f.Number);
                if (shape.Union)
                {
                    if (!field.Accessor.HasValue(source)) continue;
                    if (f.Value != selection) throw new InvalidDataException($"Mismatched oneof selector for {url}.");
                    selected = true;
                }
                else if (f.Bound < 0 && f.Guards.Length == 0 && field.FieldType != FieldType.Message) continue;
                if (f.Present(result)) DecodeField(source, result, f);
            }
            if (shape.Union && !selected)
                throw new InvalidDataException($"Missing selected oneof member for {url}.");
            return result;
        }

        static void DecodeField(IMessage source, object result, FieldMap f)
        {
            var descriptor = source.Descriptor.FindFieldByNumber(f.Number);
            var value = descriptor.Accessor.GetValue(source);
            var field = Member(result.GetType(), f.Name);
            if (f.Bound >= 0)
            {
                var list = (IList)value;
                var storage = (Array)field.GetValue(result);
                var count = f.Count == null ? f.Bound : Convert.ToInt32(Get(result, f.Count));
                if (f.Count != null && count != list.Count)
                    throw new InvalidDataException($"Count and repeated entries differ for {f.Name}.");
                CheckCount(f, list.Count, f.Bound);
                if (storage == null || storage.Length < count)
                    storage = Array.CreateInstance(field.FieldType.GetElementType(), f.Bound);
                for (var i = 0; i < list.Count; i++)
                    storage.SetValue(DecodeValue(f, list[i], storage.GetType().GetElementType(), null), i);
                field.SetValue(result, storage);
            }
            else if (value != null)
            {
                var selector = f.Select == null ? (long?)null : Convert.ToInt64(Get(result, f.Select));
                field.SetValue(result, DecodeValue(f, value, field.FieldType, selector));
            }
            else if (f.Select != null)
                throw new InvalidDataException($"Missing oneof {f.Name}.");
        }

        static object DecodeValue(FieldMap map, object value, Type type, long? selection)
        {
            if (value is IMessage nested) return Decode(nested, type, selection);
            if (value is string text) return CheckString(text, map);
            return Convert.ChangeType(map.Transform(value, false), type);
        }

        static string CheckString(string value, FieldMap map)
        {
            value = value ?? "";
            if (map.StringBytes > 0 && Utf8.GetByteCount(value) >= map.StringBytes)
                throw new InvalidDataException($"String exceeds the UTF-8 bound for {map.Name}.");
            return value;
        }

        static void CheckCount(FieldMap map, int count, int available)
        {
            if (count < 0 || count > available || count > map.Bound)
                throw new InvalidDataException($"Invalid repeated count for {map.Name}.");
        }

        static Shape GetShape(string url, Type legacyType) => Shapes.GetOrAdd((url, legacyType),
            key => Mapping(key.Item1, key.Item2) ??
                   throw new NotSupportedException($"No codec projection for {key.Item1} and {key.Item2}."));

        static readonly ConcurrentDictionary<(Type, string), FieldInfo> Members =
            new ConcurrentDictionary<(Type, string), FieldInfo>();
        static FieldInfo Member(Type type, string path) => Members.GetOrAdd((type, path), key =>
            key.Item1.GetField(key.Item2, BindingFlags.Instance | BindingFlags.Public) ??
            throw new InvalidDataException($"Legacy field {key.Item1.FullName}.{key.Item2} is missing."));

        static object Get(object value, string path)
        {
            foreach (var part in path.Split('.')) value = Member(value.GetType(), part).GetValue(value);
            return value;
        }

        static void Set(object target, string name, object value)
        {
            var field = Member(target.GetType(), name);
            field.SetValue(target, Convert.ChangeType(value, field.FieldType));
        }

        static bool Between(IMessage payload, string name, long lo, long hi)
        {
            object current = payload;
            foreach (var part in name.Split('.'))
                current = current is IMessage message ? message.Descriptor.FindFieldByName(part)?.Accessor.GetValue(message) : null;
            if (current == null) return false;
            var value = Convert.ToDecimal(current);
            return lo <= value && value <= hi;
        }

        static NotSupportedException Unsupported(int cmd, string reason) =>
            new NotSupportedException($"Legacy command {cmd}: {reason}.");

        internal sealed class RequestRoute
        {
            public readonly string Member, Kind, Payload, Outcome, View, Followup;
            public readonly bool BindPlayer;
            public readonly string[] Recovery;
            public RequestRoute(string member, string kind, string payload, string outcome, string view, string followup,
                bool bindPlayer, string[] recovery)
            {
                Member = member; Kind = kind; Payload = payload; Outcome = outcome;
                View = view; Followup = followup; BindPlayer = bindPlayer; Recovery = recovery;
            }
        }

        sealed class ViewRoute
        {
            public readonly string Source, Target, Reply;
            public ViewRoute(string source, string target, string reply) { Source = source; Target = target; Reply = reply; }
        }

        sealed class ReplyRoute
        {
            public readonly int Cmd;
            public readonly string Member;
            public readonly Type LegacyType;
            public ReplyRoute(int cmd, string member, Type legacyType) { Cmd = cmd; Member = member; LegacyType = legacyType; }
        }

        sealed class Shape
        {
            public readonly bool Union;
            public readonly FieldMap[] Fields;
            public Shape(bool union, FieldMap[] fields) { Union = union; Fields = fields; }
        }

        sealed class Guard
        {
            public readonly string Field;
            public readonly long EqualsValue;
            public Guard(string field, long equalsValue) { Field = field; EqualsValue = equalsValue; }
        }

        sealed class FieldMap
        {
            public readonly int Number, Bound, StringBytes;
            public readonly string Name, Count, Select;
            public readonly long Value;
            public readonly Guard[] Guards;
            readonly double toProto, toLegacy;
            readonly int roundDigits;
            readonly bool positiveOnly;

            public FieldMap(int number, string name, string count, int bound, bool fixedLength, int stringBytes,
                string select, long value, Guard[] guards, double toProto, double toLegacy, int roundDigits, bool positiveOnly)
            {
                Number = number; Name = name; Count = count; Bound = bound; StringBytes = stringBytes;
                Select = select; Value = value; Guards = guards; this.toProto = toProto; this.toLegacy = toLegacy;
                this.roundDigits = roundDigits; this.positiveOnly = positiveOnly;
                if (fixedLength && count != null) throw new InvalidDataException($"Fixed field {name} has a count.");
            }

            public bool Present(object source) => Array.TrueForAll(Guards,
                guard => Convert.ToInt64(Get(source, guard.Field)) == guard.EqualsValue);

            public object Transform(object value, bool encode)
            {
                var factor = encode ? toProto : toLegacy;
                if (factor == 1) return value;
                var scalar = Convert.ToDouble(value);
                if (positiveOnly && scalar <= 0) return value;
                var scaled = scalar * factor;
                return roundDigits < 0 ? scaled : Math.Round(scaled, roundDigits, MidpointRounding.AwayFromZero);
            }
        }
    }
}
