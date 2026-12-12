using System;
using System.Collections.Generic;
using Grea.Game.Contracts;
using NUnit.Framework;

namespace Grea.Game.Tests
{
    public sealed class ConfigTableTests
    {
        sealed class Item
        {
            public double Id;
            public string Name;
            public static Item Of(JsonObject row) => new Item { Id = (double)row["id"], Name = row["name"] as string };
        }

        [Test]
        public void Json_reads_values_as_javascript_does_and_rejects_what_is_not_json()
        {
            var root = (JsonObject)Json.Parse("{\"b\":1,\"2\":true,\"a\":[1.5,-2e3,null,\"x\\u0041\\n\"],\"1\":{},\"b\":7}");
            // Index keys first in ascending order, then the others in file order; a repeated key keeps its place.
            CollectionAssert.AreEqual(new[] { "1", "2", "b", "a" }, root.Keys);
            Assert.AreEqual(7.0, root["b"], "the last value of a repeated key");
            Assert.AreEqual(true, root["2"]);
            var list = (List<object>)root["a"];
            Assert.AreEqual(1.5, list[0]);
            Assert.AreEqual(-2000.0, list[1]);
            Assert.IsNull(list[2]);
            Assert.AreEqual("xA\n", list[3]);
            Assert.IsNull(root["missing"]);
            Assert.AreEqual(double.PositiveInfinity, Json.Parse("1e400"));
            foreach (var bad in new[] { "", "{", "[1,]", "{\"a\" 1}", "01", "1.", "'a'", "tru", "{} x", "\"a\tb\"", "\"\\q\"" })
                Assert.Throws<FormatException>(() => Json.Parse(bad));
        }

        [Test]
        public void Keyed_tables_keep_every_record_and_resolve_repeated_keys_by_policy()
        {
            var first = new KeyedTable<double, Item>("items", i => i.Id, DuplicateKeys.KeepFirst);
            var last = new KeyedTable<double, Item>("items", i => i.Id, DuplicateKeys.KeepLast);
            var strict = new KeyedTable<double, Item>("items", i => i.Id);
            Item a = new Item { Id = 1, Name = "a" }, b = new Item { Id = 1, Name = "b" };
            foreach (var table in new[] { first, last }) { table.Add(a); table.Add(b); }
            Assert.AreSame(a, first.Get(1));
            Assert.AreSame(b, last.Get(1));
            Assert.AreEqual(2, first.Count, "the record list keeps both");
            Assert.IsNull(first.Get(2));
            Assert.IsFalse(first.TryGet(2, out _));
            strict.Add(a);
            var error = Assert.Throws<FormatException>(() => strict.Add(b));
            Assert.IsTrue(error.Message.Contains("repeats key 1"), error.Message);
            Assert.AreEqual(1, strict.Count, "a rejected record is not added");
        }

        [Test]
        public void Config_tables_load_together_report_missing_documents_and_reload_cleanly()
        {
            var tables = new ConfigTables();
            var items = tables.Keyed<double, Item>("Item", i => i.Id, Item.Of);
            double openTime = 0;
            tables.Single("Ad", row => openTime = (double)row["openTime"]);
            int loaded = 0;
            tables.Loaded += () => loaded++;
            var files = new Dictionary<string, string>
            {
                ["Item"] = "[{\"id\":3,\"name\":\"c\"},{\"id\":1,\"name\":\"a\"}]",
                ["Ad"] = "{\"openTime\":12}",
            };
            Assert.AreEqual(0, tables.Load(name => files.TryGetValue(name, out var text) ? text : null).Count);
            Assert.AreEqual(1, loaded);
            Assert.AreEqual("c", items.Records[0].Name, "file order");
            Assert.AreEqual("a", items.Get(1).Name);
            Assert.AreEqual(12.0, openTime);

            // An object of records reads in JavaScript order; a reload replaces the records.
            files["Item"] = "{\"b\":{\"id\":9,\"name\":\"z\"},\"0\":{\"id\":8,\"name\":\"y\"}}";
            files.Remove("Ad");
            var missing = tables.Load(name => files.TryGetValue(name, out var text) ? text : null);
            CollectionAssert.AreEqual(new[] { "Ad" }, missing);
            Assert.AreEqual(1, loaded, "a load with a missing table does not report Loaded");
            Assert.AreEqual(2, items.Count);
            Assert.AreEqual("y", items.Records[0].Name);
            Assert.IsNull(items.Get(1));

            files["Item"] = "[{\"id\":1,\"name\":\"a\"},{\"id\":1,\"name\":\"b\"}]";
            var error = Assert.Throws<FormatException>(() => tables.Load(name => files.TryGetValue(name, out var text) ? text : "{}"));
            Assert.IsTrue(error.Message.Contains("Item"), error.Message);
            files["Item"] = "[1]";
            Assert.Throws<FormatException>(() => tables.Load(name => files.TryGetValue(name, out var text) ? text : "{}"));
            files["Item"] = "[{\"id\":1,";
            error = Assert.Throws<FormatException>(() => tables.Load(name => files.TryGetValue(name, out var text) ? text : "{}"));
            Assert.IsTrue(error.Message.StartsWith("Table Item: JSON"), error.Message);
            Assert.Throws<InvalidOperationException>(() => tables.Single("Ad", row => { }));
        }

        sealed class Offer
        {
            public double Id;
            public string Name = "";
            public double Price;
        }

        // Assigns the members an item has onto the record, as Object.assign does for declared fields.
        static Offer FillOffer(JsonObject item, Offer record)
        {
            record = record ?? new Offer();
            if (item.TryGet("id", out var id) && id is double i) record.Id = i;
            if (item.TryGet("name", out var name) && name is string n) record.Name = n;
            if (item.TryGet("price", out var price) && price is double p) record.Price = p;
            return record;
        }

        static JsonObject Row(params (string, object)[] members)
        {
            var list = new List<KeyValuePair<string, object>>();
            foreach (var (key, value) in members) list.Add(new KeyValuePair<string, object>(key, value));
            return JsonObject.From(list);
        }

        [Test]
        public void Decoded_documents_fill_existing_tables_in_place_merge_and_group_by_sheet()
        {
            var tables = new ConfigTables();
            var offers = new KeyedTable<double, Offer>("offers", o => o.Id, DuplicateKeys.KeepLast);
            var sheeted = new KeyedTable<double, Offer>("sheeted", o => o.Id, DuplicateKeys.KeepLast);
            var sheets = new SheetGroups<double, Offer>();
            Offer settings = null;
            Assert.AreSame(offers, tables.Keyed("Offer", offers, "id", FillOffer));
            tables.Keyed("Sheeted", sheeted, "id", FillOffer, sheets);
            tables.Single("Settings", () => settings, value => settings = value, FillOffer);
            var events = new List<string>();
            tables.DocumentsLoaded += (loaded, merge) => events.Add(string.Join(",", loaded) + (merge ? " merged" : ""));

            // JavaScript order: array-index keys first.
            var built = Row(("b", 1.0), ("2", 2.0), ("1", 3.0));
            CollectionAssert.AreEqual(new[] { "1", "2", "b" }, built.Keys);

            var documents = new Dictionary<string, object>
            {
                // A repeated key updates the first record in place: one record, the later values.
                ["Offer"] = new List<object> { Row(("id", 1.0), ("name", "a"), ("price", 5.0)), Row(("id", 2.0), ("name", "b")), Row(("id", 1.0), ("price", 7.0)) },
                ["Sheeted"] = Row(("east", new List<object> { Row(("id", 1.0), ("name", "x")) }),
                                  ("west", Row(("k", Row(("id", 1.0), ("price", 9.0))), ("j", Row(("id", 2.0), ("name", "y")))))),
                ["Settings"] = Row(("price", 3.0)),
            };
            Assert.AreEqual(0, tables.LoadDocuments(name => documents.TryGetValue(name, out var d) ? d : null).Count);
            Assert.AreEqual(2, offers.Count);
            Assert.AreEqual("a", offers.Get(1).Name);
            Assert.AreEqual(7.0, offers.Get(1).Price, 0.0);
            Assert.AreSame(offers.Records[0], offers.Get(1), "the updated record keeps its position");
            // A record belongs to the first sheet that brought its key; a later sheet updates it.
            CollectionAssert.AreEqual(new[] { "east", "west" }, sheets.Sheets);
            Assert.AreEqual(1, sheets.RecordsOf("east").Count);
            Assert.AreEqual(9.0, sheets.Get("east", 1).Price, 0.0);
            Assert.AreEqual(1, sheets.RecordsOf("west").Count);
            Assert.AreEqual("y", sheets.Get("west", 2).Name);
            Assert.IsNull(sheets.RecordsOf("north"));
            Assert.AreEqual(3.0, settings.Price, 0.0);
            var first = settings;

            // A merging load with some documents: records update in place and new ones are added; a table without
            // a document keeps its records.
            documents = new Dictionary<string, object>
            {
                ["Offer"] = new List<object> { Row(("id", 2.0), ("name", "B")), Row(("id", 3.0), ("name", "c")) },
                ["Settings"] = Row(("name", "zh")),
            };
            CollectionAssert.AreEqual(new[] { "Sheeted" }, tables.LoadDocuments(name => documents.TryGetValue(name, out var d) ? d : null, merge: true));
            Assert.AreEqual(3, offers.Count);
            Assert.AreEqual("B", offers.Get(2).Name);
            Assert.AreEqual("a", offers.Get(1).Name);
            Assert.AreEqual(2, sheeted.Count, "no document: kept");
            Assert.AreSame(first, settings, "a merge fills the current record");
            Assert.AreEqual("zh", settings.Name);
            Assert.AreEqual(3.0, settings.Price, 0.0);

            // A replacing load starts over; an item without its key field makes a new record.
            documents = new Dictionary<string, object> { ["Offer"] = new List<object> { Row(("id", 4.0)), Row(("name", "nokey")) } };
            tables.LoadDocuments(name => documents.TryGetValue(name, out var d) ? d : null);
            Assert.AreEqual(2, offers.Count);
            Assert.IsNull(offers.Get(1));
            Assert.AreEqual("nokey", offers.Get(0).Name);
            CollectionAssert.AreEqual(new[] { "Offer,Sheeted,Settings", "Offer,Settings merged", "Offer" }, events);

            documents["Sheeted"] = new List<object>();
            var error = Assert.Throws<FormatException>(() => tables.LoadDocuments(name => documents.TryGetValue(name, out var d) ? d : null));
            Assert.IsTrue(error.Message.Contains("Sheeted"), error.Message);
            documents["Sheeted"] = Row(("east", 1.0));
            error = Assert.Throws<FormatException>(() => tables.LoadDocuments(name => documents.TryGetValue(name, out var d) ? d : null));
            Assert.IsTrue(error.Message.Contains("Sheeted/east"), error.Message);
            // The JSON text path reads the same registrations.
            Assert.AreEqual(0, tables.Load(name => name == "Offer" ? "[{\"id\":5}]" : name == "Sheeted" ? "{\"s\":[{\"id\":6}]}" : "{}").Count);
            Assert.AreEqual(5.0, offers.Records[0].Id, 0.0);
            CollectionAssert.AreEqual(new[] { "s" }, sheets.Sheets);
        }
    }
}
