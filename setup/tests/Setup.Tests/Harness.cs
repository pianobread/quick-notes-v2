using System.Reflection;

namespace QuickNotes.Setup.Tests;

[AttributeUsage(AttributeTargets.Method)]
public sealed class TestAttribute : Attribute { }

public sealed class Failure : Exception { public Failure(string m) : base(m) { } }

public static class Check
{
    public static void True(bool condition, string what = "expected true") { if (!condition) throw new Failure(what); }
    public static void Equal<T>(T expected, T actual, string? what = null)
    {
        if (!EqualityComparer<T>.Default.Equals(expected, actual))
            throw new Failure($"{what ?? "values differ"}: expected <{expected}> but was <{actual}>");
    }
    public static void Sequence<T>(IEnumerable<T> expected, IEnumerable<T> actual, string? what = null)
    {
        var e = expected.ToList(); var a = actual.ToList();
        if (!e.SequenceEqual(a))
            throw new Failure($"{what ?? "sequences differ"}: expected [{string.Join(", ", e)}] but was [{string.Join(", ", a)}]");
    }
    public static async Task<SetupException> ThrowsAsync(ErrorKind kind, Func<Task> action, string? contains = null)
    {
        try { await action(); }
        catch (SetupException e)
        {
            if (e.Kind != kind) throw new Failure($"expected {kind} but got {e.Kind}: {e.Message}");
            if (contains is not null && !e.Message.Contains(contains, StringComparison.OrdinalIgnoreCase))
                throw new Failure($"message should contain \"{contains}\" but was: {e.Message}");
            return e;
        }
        throw new Failure($"expected a SetupException ({kind}) but nothing was thrown");
    }
    public static Task<SetupException> ThrowsAsync(ErrorKind kind, Action action, string? contains = null) =>
        ThrowsAsync(kind, () => { action(); return Task.CompletedTask; }, contains);
}

public static class Program
{
    public static async Task<int> Main(string[] args)
    {
        var filter = args.FirstOrDefault();
        var tests = typeof(Program).Assembly.GetTypes()
            .SelectMany(t => t.GetMethods(BindingFlags.Public | BindingFlags.Instance | BindingFlags.Static))
            .Where(m => m.GetCustomAttribute<TestAttribute>() is not null)
            .Where(m => filter is null || $"{m.DeclaringType!.Name}.{m.Name}".Contains(filter, StringComparison.OrdinalIgnoreCase))
            .OrderBy(m => m.DeclaringType!.Name).ThenBy(m => m.Name).ToList();
        int failed = 0;
        foreach (var m in tests)
        {
            var name = $"{m.DeclaringType!.Name}.{m.Name}";
            try
            {
                var instance = m.IsStatic ? null : Activator.CreateInstance(m.DeclaringType!);
                var result = m.Invoke(instance, null);
                if (result is Task t) await t;
                Console.WriteLine($"  ok    {name}");
            }
            catch (Exception e)
            {
                failed++;
                var inner = e is TargetInvocationException { InnerException: { } i } ? i : e;
                Console.WriteLine($"  FAIL  {name}\n        {inner.GetType().Name}: {inner.Message}");
                if (inner is not Failure && inner is not SetupException) Console.WriteLine(inner.StackTrace);
            }
        }
        Console.WriteLine($"\n{tests.Count - failed} passed, {failed} failed");
        return failed;
    }
}
