namespace QuickNotes.Setup;

/// <summary>
/// What only Windows can do. The flows talk to this so they can run (and be tested) anywhere; the real
/// implementation is <c>Windows/WindowsPlatform</c>.
/// </summary>
public interface IPlatform
{
    string DefaultInstallDir { get; }
    string UserDataDir { get; }

    /// <summary>Whether a prerequisite named in the manifest's <c>requirements</c> (vcredist, webview2) is present.</summary>
    bool IsRequirementMet(string id);
    string RequirementTitle(string id);
    Task InstallRequirementAsync(string id, IProgress<SetupProgress>? progress, CancellationToken ct);

    void CreateShortcuts(string installDir, bool desktop, bool startMenu);
    void RegisterUninstall(string installDir, InstallState state);
    /// <summary>Remove shortcuts and the Apps &amp; features entry.</summary>
    void Unregister(string installDir);

    /// <summary>The GitHub token the person chose to remember on this computer, or null. Never throws.</summary>
    string? LoadToken();
    /// <summary>Remember a token for this Windows user. Best effort: a failure only means the person types it again.</summary>
    void SaveToken(string token);
    void ClearToken();
}

/// <summary>Does nothing; for tests and for running the flows on a machine that is not Windows.</summary>
public sealed class NullPlatform : IPlatform
{
    public string DefaultInstallDir => Path.Combine(Path.GetTempPath(), "QuickNotes");
    public string UserDataDir => Path.Combine(Path.GetTempPath(), "QuickNotesData");
    public HashSet<string> Missing { get; } = new();
    public List<string> Installed { get; } = new();
    public bool IsRequirementMet(string id) => !Missing.Contains(id);
    public string RequirementTitle(string id) => id;
    public Task InstallRequirementAsync(string id, IProgress<SetupProgress>? progress, CancellationToken ct)
    {
        Installed.Add(id);
        Missing.Remove(id);
        return Task.CompletedTask;
    }
    public void CreateShortcuts(string installDir, bool desktop, bool startMenu) { }
    public void RegisterUninstall(string installDir, InstallState state) { }
    public void Unregister(string installDir) { }
    public string? StoredToken { get; set; }
    public string? LoadToken() => StoredToken;
    public void SaveToken(string token) => StoredToken = token;
    public void ClearToken() => StoredToken = null;
}
