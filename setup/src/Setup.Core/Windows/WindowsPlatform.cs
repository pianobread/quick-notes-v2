using System.ComponentModel;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Runtime.Versioning;
using System.Security.Cryptography.X509Certificates;
using System.Text.Json;
using Microsoft.Win32;

namespace QuickNotes.Setup.Windows;

/// <summary>
/// Registry, shortcuts and prerequisite installers. Everything here is per-user except the prerequisites, which Microsoft's own
/// installers elevate for (one UAC prompt). NOT exercised by the automated tests, which run on Linux: see setup/README.md.
/// </summary>
[SupportedOSPlatform("windows")]
public sealed class WindowsPlatform : IPlatform
{
    private const string UninstallKey = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\QuickNotes";
    private const string StartMenuFolder = "Quick Notes";

    // Microsoft's permanent redirect links (always the current version).
    private const string VcRedistUrl = "https://aka.ms/vs/17/release/vc_redist.x64.exe";
    private const string WebView2Url = "https://go.microsoft.com/fwlink/p/?LinkId=2124703";
    private const string WebView2ClientId = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}";

    public string DefaultInstallDir =>
        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Programs", "QuickNotes");

    /// <summary>Same rule as utils/paths.get_root_dir: %USERPROFILE%\QuickNotes, unless root.json there says otherwise.</summary>
    public string UserDataDir
    {
        get
        {
            var home = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), "QuickNotes");
            try
            {
                using var doc = JsonDocument.Parse(File.ReadAllText(Path.Combine(home, "root.json")));
                if (doc.RootElement.TryGetProperty("root", out var r) && r.GetString() is { } s && Path.IsPathFullyQualified(s)) return s;
            }
            catch (Exception e) when (e is IOException or JsonException or UnauthorizedAccessException) { }
            return home;
        }
    }

    // -- prerequisites ------------------------------------------------------------------------------------

    public string RequirementTitle(string id) => id switch
    {
        "vcredist" => "Microsoft Visual C++ Runtime",
        "webview2" => "Microsoft Edge WebView2 Runtime",
        _ => id,
    };

    public bool IsRequirementMet(string id) => id switch
    {
        "vcredist" => VcRedistInstalled(),
        "webview2" => WebView2Installed(),
        _ => true,   // unknown to this build: do not block the install on something it cannot check
    };

    private static bool VcRedistInstalled()
    {
        using var hklm = RegistryKey.OpenBaseKey(RegistryHive.LocalMachine, RegistryView.Registry64);
        using var key = hklm.OpenSubKey(@"SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64");
        return key?.GetValue("Installed") is int i && i == 1;
    }

    private static bool WebView2Installed()
    {
        var sub = @"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\" + WebView2ClientId;
        using var hklm = RegistryKey.OpenBaseKey(RegistryHive.LocalMachine, RegistryView.Registry64);
        using var machine = hklm.OpenSubKey(sub);
        using var user = Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\EdgeUpdate\Clients\" + WebView2ClientId);
        foreach (var key in new[] { machine, user })
            if (key?.GetValue("pv") is string v && v.Length > 0 && v != "0.0.0.0") return true;
        return false;
    }

    public async Task InstallRequirementAsync(string id, IProgress<SetupProgress>? progress, CancellationToken ct)
    {
        var (url, args) = id switch
        {
            "vcredist" => (VcRedistUrl, "/install /quiet /norestart"),
            "webview2" => (WebView2Url, "/silent /install"),
            _ => throw new SetupException(ErrorKind.Requirement, $"Unknown requirement \"{id}\"."),
        };
        var title = RequirementTitle(id);
        var temp = Path.Combine(Path.GetTempPath(), $"quicknotes-{id}-{Guid.NewGuid():N}.exe");
        try
        {
            using (var http = GitHubClient.CreateHttpClient())
            {
                http.DefaultRequestHeaders.UserAgent.ParseAdd("QuickNotesSetup/1");
                progress?.Report(new SetupProgress("requirement", $"Downloading {title}", -1));
                try
                {
                    using var res = await http.GetAsync(url, HttpCompletionOption.ResponseHeadersRead, ct).ConfigureAwait(false);
                    res.EnsureSuccessStatusCode();
                    await using var src = await res.Content.ReadAsStreamAsync(ct).ConfigureAwait(false);
                    await using var dst = File.Create(temp);
                    await src.CopyToAsync(dst, ct).ConfigureAwait(false);
                }
                catch (HttpRequestException e)
                {
                    throw new SetupException(ErrorKind.Network, $"Could not download {title} from Microsoft.", e);
                }
            }
            if (!IsSignedByMicrosoft(temp))
                throw new SetupException(ErrorKind.Signature, $"The {title} installer is not signed by Microsoft, so it was not run.");

            progress?.Report(new SetupProgress("requirement", $"Installing {title} (Windows may ask for permission)", -1));
            using var proc = Process.Start(new ProcessStartInfo(temp, args) { UseShellExecute = true, Verb = "runas" })
                             ?? throw new SetupException(ErrorKind.Requirement, $"Could not start the {title} installer.");
            await proc.WaitForExitAsync(ct).ConfigureAwait(false);
            // 0 = done, 3010 = done but a restart is advised, 1638 = a newer version is already there.
            if (proc.ExitCode is not (0 or 3010 or 1638))
                throw new SetupException(ErrorKind.Requirement, $"The {title} installer failed (exit code {proc.ExitCode}).");
        }
        catch (Win32Exception e) when (e.NativeErrorCode == 1223)
        {
            throw new SetupException(ErrorKind.Requirement, $"{title} is required and its installation was declined.", e);
        }
        finally
        {
            try { File.Delete(temp); } catch (IOException) { }
        }
    }

    private static bool IsSignedByMicrosoft(string path)
    {
        try
        {
            using var cert = new X509Certificate2(X509Certificate.CreateFromSignedFile(path));
            using var chain = new X509Chain();
            chain.ChainPolicy.RevocationMode = X509RevocationMode.Online;
            chain.ChainPolicy.RevocationFlag = X509RevocationFlag.ExcludeRoot;
            if (!chain.Build(cert)) return false;
            return cert.Subject.Contains("O=Microsoft Corporation", StringComparison.Ordinal);
        }
        catch (Exception e) when (e is System.Security.Cryptography.CryptographicException or ArgumentException)
        {
            return false;   // no signature at all
        }
    }

    // -- shortcuts + Apps & features --------------------------------------------------------------------------

    private static string StartMenuDir =>
        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs), StartMenuFolder);

    private static string DesktopLink => Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), "Quick Notes.lnk");

    public void CreateShortcuts(string installDir, bool desktop, bool startMenu)
    {
        var exe = Path.Combine(installDir, "app", "QuickNotes.exe");
        var updater = Path.Combine(installDir, "updater", "QuickNotesUpdater.exe");
        if (startMenu)
        {
            Directory.CreateDirectory(StartMenuDir);
            Link(Path.Combine(StartMenuDir, "Quick Notes.lnk"), exe, "", "Quick Notes");
            if (File.Exists(updater))
                Link(Path.Combine(StartMenuDir, "Quick Notes Updater.lnk"), updater, "", "Update Quick Notes or switch branch", exe);
        }
        if (desktop) Link(DesktopLink, exe, "", "Quick Notes");
    }

    private static void Link(string lnkPath, string target, string args, string description, string? icon = null)
    {
        // The Windows scripting host is the one shortcut writer that needs no extra package.
        var type = Type.GetTypeFromProgID("WScript.Shell")
                   ?? throw new SetupException(ErrorKind.Other, "Windows cannot create shortcuts here (WScript.Shell is missing).");
        dynamic shell = Activator.CreateInstance(type)!;
        dynamic link = shell.CreateShortcut(lnkPath);
        try
        {
            link.TargetPath = target;
            link.Arguments = args;
            link.WorkingDirectory = Path.GetDirectoryName(target);
            link.Description = description;
            link.IconLocation = icon ?? target;
            link.Save();
        }
        finally
        {
            Marshal.FinalReleaseComObject(link);
            Marshal.FinalReleaseComObject(shell);
        }
    }

    public void RegisterUninstall(string installDir, InstallState state)
    {
        using var key = Registry.CurrentUser.CreateSubKey(UninstallKey);
        key.SetValue("DisplayName", "Quick Notes");
        key.SetValue("DisplayVersion", string.IsNullOrEmpty(state.Label) ? $"build {state.Build}" : state.Label);
        key.SetValue("Publisher", "Quick Notes");
        key.SetValue("InstallLocation", installDir);
        key.SetValue("DisplayIcon", Path.Combine(installDir, "app", "QuickNotes.exe"));
        key.SetValue("UninstallString", $"\"{Path.Combine(installDir, "updater", "QuickNotesUpdater.exe")}\" --uninstall");
        key.SetValue("NoModify", 1, RegistryValueKind.DWord);
        key.SetValue("NoRepair", 1, RegistryValueKind.DWord);
    }

    public string? LoadToken()
    {
        try { return CredentialStore.Read(CredentialStore.GitHubTarget); }
        catch (Exception e) when (e is Win32Exception or DllNotFoundException or EntryPointNotFoundException) { return null; }
    }

    public void SaveToken(string token)
    {
        try { CredentialStore.Write(CredentialStore.GitHubTarget, token); }
        catch (Exception e) when (e is Win32Exception or DllNotFoundException or EntryPointNotFoundException) { }
    }

    public void ClearToken()
    {
        try { CredentialStore.Delete(CredentialStore.GitHubTarget); }
        catch (Exception e) when (e is Win32Exception or DllNotFoundException or EntryPointNotFoundException) { }
    }

    public void Unregister(string installDir)
    {
        ClearToken();   // the token is ours: do not leave it behind
        Registry.CurrentUser.DeleteSubKeyTree(UninstallKey, throwOnMissingSubKey: false);
        try { if (Directory.Exists(StartMenuDir)) Directory.Delete(StartMenuDir, true); } catch (IOException) { }
        try { if (File.Exists(DesktopLink)) File.Delete(DesktopLink); } catch (IOException) { }
    }
}
