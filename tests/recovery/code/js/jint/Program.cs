using System;
using System.Text.Json;
using Jint;

// Test262 runs its harness and the selected test as separate scripts in one realm.
using var scripts = JsonDocument.Parse(Console.In.ReadToEnd());
var realm = new Engine();
realm.Execute(scripts.RootElement.GetProperty("harness").GetString()!);
realm.Execute(scripts.RootElement.GetProperty("test").GetString()!);
