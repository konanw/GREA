using System;
using V = @@NAMESPACE@@.@@ADAPTER@@;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;
using Values = @@NAMESPACE@@.@@ADAPTER@@Array;

namespace Grea
{
    public static partial class SourceEngineNodes
    {
        static object PoolHandler(object pool, object node)
        {
            object type = Key(pool, "poolHandlerComp");
            return V.Truth(type) ? (object)V.InvokeMember(node, "getComponent", new[]{type}) : null;
        }

        static void InstallNodePool()
        {
            var constructor = V.BindDeclaredConstructor("cc.NodePool", (pool, args) => {
                V.WriteProperty(pool, "poolHandlerComp", Arg(args, 0));
                V.WriteProperty(pool, "_pool", new Values());
                return V.Undefined;
            });
            var prototype = (Record)Key(constructor, "prototype");
            void Publish(string name, object member) => prototype.DefineData(name,member,true,PoolMethodsEnumerable,true);
            Publish("constructor",constructor);
            Publish("size", V.HostFunction(0, (pool, args) => Key(Key(pool, "_pool"), "length")));
            Publish("put", V.HostFunction(1, (pool, args) => {
                object node = Arg(args, 0), storage = Key(pool, "_pool");
                if (!V.Truth(node) || V.ToNumber((object)V.InvokeMember(storage, "indexOf", new[]{node})) >= 0)
                    return V.Undefined;
                DetachForPool(node);
                object handler = PoolHandler((object)pool, node);
                if (V.Truth(handler) && V.Truth(Key(handler, "unuse")))
                    V.InvokeMember(handler, "unuse", Array.Empty<object>());
                V.InvokeMember(Key(pool, "_pool"), "push", new[]{node});
                return V.Undefined;
            }));
            Publish("get", V.HostFunction(0, (pool, args) => {
                object storage = Key(pool, "_pool");
                int last = (int)V.ToNumber(Key(storage, "length")) - 1;
                if (last < 0) return null;
                object node = V.Index(storage,last);
                V.WriteProperty(storage,"length",last);
                object handler = PoolHandler((object)pool, node);
                if (V.Truth(handler) && V.Truth(Key(handler, "reuse"))) ReuseFromPool(handler, args);
                return node;
            }));
            Publish("clear", V.HostFunction(0, (pool, args) => {
                object storage = Key(pool, "_pool");
                int count = (int)V.ToNumber(Key(storage, "length"));
                for (int i = 0; i < count; i++)
                    V.InvokeMember((object)V.Index(Key(pool,"_pool"), i), "destroy", Array.Empty<object>());
                V.WriteProperty(Key(pool,"_pool"), "length", 0);
                return V.Undefined;
            }));
        }
    }
}
