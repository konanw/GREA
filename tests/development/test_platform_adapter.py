"""The framework's platform adapter (interface, simulated channel, purchase flow) content rollout and battles, compiled and run on .NET.

The NUnit tests in the package run in the Unity Editor. Here the same test file is compiled against the package
sources with a minimal NUnit stand-in and every [Test] is run, so the cases for a canceled payment, a lost reply and a
network cut are checked without Unity.
"""
from pathlib import Path

from dotnet_sdk import require_sdk

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / 'tools/unity/framework/packages/com.grea.framework'
SOURCES = [
    *sorted((PACKAGE / 'Runtime/Game/Contracts/Platform').glob('*.cs')),
    *sorted((PACKAGE / 'Runtime/Game/Contracts/Battle').glob('*.cs')),
    PACKAGE / 'Runtime/Game/Contracts/Json.cs',
    PACKAGE / 'Runtime/Game/Contracts/KeyValueStore.cs',
    PACKAGE / 'Runtime/Foundation/Contracts/DiagnosticBuffer.cs',
    PACKAGE / 'Runtime/Game/Contracts/PlatformPorts.cs',
    PACKAGE / 'Runtime/Game/Contracts/ContentRollout.cs',
    PACKAGE / 'Tests/Game/Editor/PlatformAdapterTests.cs',
    PACKAGE / 'Tests/Game/Editor/PlatformPortsTests.cs',
    PACKAGE / 'Tests/Game/Editor/ContentRolloutTests.cs',
    PACKAGE / 'Tests/Game/Editor/BattleTests.cs',
]

NUNIT = r'''
using System;
using System.Collections;
using System.Linq;
namespace NUnit.Framework
{
    [AttributeUsage(AttributeTargets.Method)] public sealed class TestAttribute : Attribute { }
    public delegate void TestDelegate();
    public sealed class AssertionException : Exception { public AssertionException(string m) : base(m) { } }
    public static class Assert
    {
        static bool Same(object a, object b)
        {
            if (a is IConvertible && b is IConvertible && !(a is string) && !(b is string) && !(a is Enum) && !(b is Enum))
            {
                try { return Convert.ToDecimal(a) == Convert.ToDecimal(b); } catch (Exception) { }
            }
            return Equals(a, b);
        }
        static void Fail(string what, string message) => throw new AssertionException(what + (message == null ? "" : " - " + message));
        public static void AreEqual(object expected, object actual, string message = null) { if (!Same(expected, actual)) Fail($"expected <{expected}> but was <{actual}>", message); }
        public static void AreNotEqual(object expected, object actual, string message = null) { if (Same(expected, actual)) Fail($"did not expect <{actual}>", message); }
        public static void IsTrue(bool value, string message = null) { if (!value) Fail("expected true", message); }
        public static void IsFalse(bool value, string message = null) { if (value) Fail("expected false", message); }
        public static void IsNull(object value, string message = null) { if (value != null) Fail($"expected null but was <{value}>", message); }
        public static void AreSame(object expected, object actual, string message = null) { if (!ReferenceEquals(expected, actual)) Fail($"expected the same object as <{expected}>", message); }
        public static void IsNotNull(object value, string message = null) { if (value == null) Fail("expected a value", message); }
        public static T Throws<T>(TestDelegate code) where T : Exception
        {
            try { code(); } catch (T e) when (e.GetType() == typeof(T)) { return e; } catch (Exception e) { Fail($"expected {typeof(T).Name} but got {e.GetType().Name}", e.Message); }
            Fail($"expected {typeof(T).Name}", null);
            return null;
        }
    }
    public static class CollectionAssert
    {
        public static void AreEqual(IEnumerable expected, IEnumerable actual, string message = null)
        {
            var a = expected.Cast<object>().ToArray(); var b = actual.Cast<object>().ToArray();
            if (!a.SequenceEqual(b)) throw new AssertionException("expected [" + string.Join(", ", a) + "] but was [" + string.Join(", ", b) + "]" + (message == null ? "" : " - " + message));
        }
    }
}
'''

RUNNER = r'''
using System;
using System.Linq;
using System.Reflection;
using System.Threading.Tasks;
public static class Runner
{
    public static int Main()
    {
        int failed = 0, run = 0;
        foreach (var type in typeof(Runner).Assembly.GetTypes().Where(t => t.Namespace == "Grea.Game.Tests"))
        foreach (var method in type.GetMethods().Where(m => m.GetCustomAttribute<NUnit.Framework.TestAttribute>() != null))
        {
            run++;
            try
            {
                var result = method.Invoke(Activator.CreateInstance(type), null);
                if (result is Task task && !task.Wait(TimeSpan.FromSeconds(20))) throw new TimeoutException("test did not finish");
                Console.WriteLine("PASS " + method.Name);
            }
            catch (Exception e)
            {
                failed++;
                var inner = e is TargetInvocationException || e is AggregateException ? e.GetBaseException() : e;
                Console.WriteLine("FAIL " + method.Name + ": " + inner);
            }
        }
        Console.WriteLine($"{run - failed}/{run} passed");
        return failed == 0 && run > 0 ? 0 : 1;
    }
}
'''


def test_platform_adapter_cases_pass_on_dotnet(tmp_path):
    sdk = require_sdk()
    (tmp_path / 'NUnit.cs').write_text(NUNIT, encoding='utf-8')
    (tmp_path / 'Runner.cs').write_text(RUNNER, encoding='utf-8')
    program = sdk.compile(tmp_path / 'PlatformAdapter.exe', *SOURCES, tmp_path / 'NUnit.cs', tmp_path / 'Runner.cs')
    done = sdk.run(program, timeout=120)
    names = {line.split()[1].rstrip(':') for line in done.stdout.splitlines() if line.startswith(('PASS ', 'FAIL '))}
    # The scenarios the issue requires stay covered.
    for case in ('Canceling_the_payment_grants_nothing_and_forgets_the_purchase',
                 'A_lost_order_reply_is_retried_with_the_same_intent_and_makes_one_order',
                 'A_network_cut_after_paying_leaves_the_purchase_pending_until_resume_finds_it_granted',
                 'Canceled_bought_again_cut_off_and_granted_after_a_restart',
                 'The_old_ports_forward_to_the_platform_and_grant_only_what_the_server_granted',
                 'A_share_grows_without_losing_anybody_and_a_withdrawn_version_is_left',
                 'A_version_that_never_becomes_playable_is_given_up_for_the_last_good_one'):
        assert case in names, done.stdout
    assert 'FAIL' not in done.stdout, done.stdout


def test_contracts_stay_free_of_unity():
    for path in (*(PACKAGE / 'Runtime/Game/Contracts/Platform').glob('*.cs'), *(PACKAGE / 'Runtime/Game/Contracts/Battle').glob('*.cs'), PACKAGE / 'Runtime/Game/Contracts/ContentRollout.cs'):
        text = path.read_text(encoding='utf-8')
        assert 'UnityEngine' not in text and 'UnityEditor' not in text, path.name
