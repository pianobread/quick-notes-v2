using System.Diagnostics;
using System.IO.Pipes;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;

namespace QuickNotes.Setup;

/// <summary>
/// Finds a running Quick Notes and asks it to quit the normal way (the app takes its shutdown snapshot and releases its
/// locks), so the updater never has to kill it. The app listens on a local socket named by
/// <c>utils/activation.py</c>: <c>QuickNotes-&lt;profile&gt;-&lt;sha1(user name)[:8]&gt;</c>, which Qt on Windows serves as the
/// named pipe <c>\\.\pipe\&lt;name&gt;</c>.
/// </summary>
public static class AppControl
{
    public const string ProcessName = "QuickNotes";

    public static string PipeName(string profile, string userName)
    {
        var digest = Convert.ToHexString(SHA1.HashData(Encoding.UTF8.GetBytes(userName))).ToLowerInvariant();
        return $"QuickNotes-{profile}-{digest[..8]}";
    }

    /// <summary>Same rules as <c>utils/paths.get_profile</c>: QUICKNOTES_PROFILE, lower-cased, only [a-z0-9_-], default "prod".</summary>
    public static string ProfileFromEnvironment()
    {
        var raw = (Environment.GetEnvironmentVariable("QUICKNOTES_PROFILE") ?? "prod").Trim().ToLowerInvariant();
        var cleaned = Regex.Replace(raw, "[^a-z0-9_-]", "");
        return cleaned.Length > 0 ? cleaned : "prod";
    }

    /// <summary>Python's getpass.getuser(): the first non-empty of LOGNAME, USER, LNAME, USERNAME.</summary>
    public static string UserNameLikePython()
    {
        foreach (var name in new[] { "LOGNAME", "USER", "LNAME", "USERNAME" })
        {
            var v = Environment.GetEnvironmentVariable(name);
            if (!string.IsNullOrEmpty(v)) return v;
        }
        return Environment.UserName;
    }

    /// <summary>Copies of Quick Notes running from this install folder (another copy elsewhere is not ours to close).</summary>
    public static IReadOnlyList<Process> FindRunning(string installDir)
    {
        var appDir = Path.GetFullPath(Path.Combine(installDir, "app")).TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar;
        var found = new List<Process>();
        foreach (var p in Process.GetProcessesByName(ProcessName))
        {
            try
            {
                var path = p.MainModule?.FileName;
                if (path is not null && Path.GetFullPath(path).StartsWith(appDir, StringComparison.OrdinalIgnoreCase)) found.Add(p);
                else p.Dispose();
            }
            catch (Exception e) when (e is System.ComponentModel.Win32Exception or InvalidOperationException)
            {
                p.Dispose();   // another user's process, or one that just exited
            }
        }
        return found;
    }

    /// <summary>True if the running app answered the quit request. Never throws: "no app running" is simply false.</summary>
    public static async Task<bool> RequestQuitAsync(string pipeName, int timeoutMs = 3000)
    {
        try
        {
            await using var pipe = new NamedPipeClientStream(".", pipeName, PipeDirection.InOut, PipeOptions.Asynchronous);
            using var cts = new CancellationTokenSource(timeoutMs);
            await pipe.ConnectAsync(cts.Token).ConfigureAwait(false);
            await pipe.WriteAsync(Encoding.ASCII.GetBytes("quit\n"), cts.Token).ConfigureAwait(false);
            await pipe.FlushAsync(cts.Token).ConfigureAwait(false);
            var buf = new byte[256];
            var n = await pipe.ReadAsync(buf, cts.Token).ConfigureAwait(false);
            return n >= 2 && buf[0] == (byte)'o' && buf[1] == (byte)'k';
        }
        catch (Exception e) when (e is OperationCanceledException or IOException or UnauthorizedAccessException or PlatformNotSupportedException)
        {
            return false;
        }
    }

    /// <summary>
    /// Asks every running copy to quit and waits for them to go. Never kills: a hard kill can interrupt a database write.
    /// Throws <see cref="ErrorKind.AppRunning"/> if one is still there after <paramref name="wait"/> so the UI can offer "try again".
    /// </summary>
    public static async Task CloseAsync(string installDir, TimeSpan wait, CancellationToken ct, string? pipeName = null)
    {
        var running = FindRunning(installDir);
        if (running.Count == 0) return;
        try
        {
            await RequestQuitAsync(pipeName ?? PipeName(ProfileFromEnvironment(), UserNameLikePython())).ConfigureAwait(false);
            var deadline = DateTime.UtcNow + wait;
            while (DateTime.UtcNow < deadline)
            {
                ct.ThrowIfCancellationRequested();
                if (running.All(p => { try { return p.HasExited; } catch (InvalidOperationException) { return true; } })) return;
                await Task.Delay(250, ct).ConfigureAwait(false);
            }
        }
        finally
        {
            foreach (var p in running) p.Dispose();
        }
        throw new SetupException(ErrorKind.AppRunning,
            "Quick Notes is still running. Close it (right-click its tray icon, Quit Quick Notes) and try again.");
    }
}
