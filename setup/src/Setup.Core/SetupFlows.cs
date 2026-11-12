namespace QuickNotes.Setup;

public sealed class InstallRequest
{
    public string InstallDir { get; set; } = "";
    public ReleaseInfo Release { get; set; } = new();
    public Manifest Manifest { get; set; } = new();
    /// <summary>Pack ids to install; required packs are added whatever this holds.</summary>
    public HashSet<string> Selected { get; set; } = new();
    public bool DesktopShortcut { get; set; }
    public bool StartMenuShortcut { get; set; } = true;
}

/// <summary>The whole install and update sequences, shared by both programs and independent of any UI.</summary>
public static class SetupFlows
{
    public static void CheckInstallDir(string dir)
    {
        if (string.IsNullOrWhiteSpace(dir) || !Path.IsPathFullyQualified(dir))
            throw new SetupException(ErrorKind.Config, "Choose a full folder path for the installation.");
        var full = Path.GetFullPath(dir);
        if (Path.GetPathRoot(full)?.TrimEnd('\\', '/') == full.TrimEnd('\\', '/'))
            throw new SetupException(ErrorKind.Config, "Choose a folder, not the root of a drive.");
        if (Directory.Exists(full) && Directory.EnumerateFileSystemEntries(full).Any() && InstallStateStore.Load(full) is null)
            throw new SetupException(ErrorKind.Config,
                "That folder is not empty and does not hold a Quick Notes installation. Choose an empty folder (or a new one).");
    }

    public static void CheckDiskSpace(string dir, UpdatePlan plan)
    {
        var need = plan.Work.Sum(i => i.Pack.Size + i.Pack.InstalledSize);
        need += need / 10 + (50L << 20);   // headroom: the old copy is kept until the swap succeeds
        try
        {
            var probe = Path.GetFullPath(dir);
            while (!Directory.Exists(probe) && Path.GetDirectoryName(probe) is { } up) probe = up;
            var free = new DriveInfo(Path.GetPathRoot(probe)!).AvailableFreeSpace;
            if (free < need)
                throw new SetupException(ErrorKind.Other,
                    $"Not enough disk space: {InstallEngine.Format(need)} needed, {InstallEngine.Format(free)} free.");
        }
        catch (Exception e) when (e is ArgumentException or IOException or UnauthorizedAccessException) { /* cannot tell: go on */ }
    }

    private static async Task EnsureRequirementsAsync(Manifest manifest, IReadOnlySet<string> packIds, IPlatform platform,
        IProgress<SetupProgress>? progress, CancellationToken ct)
    {
        foreach (var req in manifest.Requirements)
        {
            if (!req.Needs.Any(packIds.Contains) || platform.IsRequirementMet(req.Id)) continue;
            progress?.Report(new SetupProgress("requirement", $"Installing {platform.RequirementTitle(req.Id)}", -1));
            await platform.InstallRequirementAsync(req.Id, progress, ct).ConfigureAwait(false);
            if (!platform.IsRequirementMet(req.Id))
                throw new SetupException(ErrorKind.Requirement,
                    $"{platform.RequirementTitle(req.Id)} could not be installed. Quick Notes needs it.");
        }
    }

    public static async Task<InstallState> InstallAsync(GitHubClient gh, IPlatform platform, InstallRequest req,
        IProgress<SetupProgress>? progress, CancellationToken ct)
    {
        CheckInstallDir(req.InstallDir);
        var existing = InstallStateStore.Load(req.InstallDir);
        var selected = UpdatePlanner.Selection(req.Manifest, null, req.Selected);
        var plan = UpdatePlanner.Plan(req.Manifest, existing, selected,
            existing is null ? null : p => InstallStateStore.FilesPresent(req.InstallDir, p));
        CheckDiskSpace(req.InstallDir, plan);
        await EnsureRequirementsAsync(req.Manifest, selected, platform, progress, ct).ConfigureAwait(false);

        var engine = new InstallEngine(gh, req.InstallDir);
        var state = await engine.ApplyAsync(plan, req.Release, existing, progress, ct,
            beforeSwap: c => AppControl.CloseAsync(req.InstallDir, TimeSpan.FromSeconds(30), c)).ConfigureAwait(false);

        progress?.Report(new SetupProgress("finish", "Creating shortcuts", 1));
        platform.CreateShortcuts(req.InstallDir, req.DesktopShortcut, req.StartMenuShortcut);
        platform.RegisterUninstall(req.InstallDir, state);
        return state;
    }

    public static async Task<InstallState> UpdateAsync(GitHubClient gh, IPlatform platform, string installDir, ReleaseInfo release,
        Manifest manifest, IEnumerable<string>? extraPacks, IProgress<SetupProgress>? progress, CancellationToken ct)
    {
        var installed = InstallStateStore.Load(installDir)
            ?? throw new SetupException(ErrorKind.Config, "Quick Notes is not installed in this folder. Run the installer first.");
        var selected = UpdatePlanner.Selection(manifest, installed, extraPacks);
        var plan = UpdatePlanner.Plan(manifest, installed, selected, p => InstallStateStore.FilesPresent(installDir, p));
        CheckDiskSpace(installDir, plan);
        await EnsureRequirementsAsync(manifest, selected, platform, progress, ct).ConfigureAwait(false);

        var engine = new InstallEngine(gh, installDir);
        var state = await engine.ApplyAsync(plan, release, installed, progress, ct,
            beforeSwap: c => AppControl.CloseAsync(installDir, TimeSpan.FromSeconds(30), c)).ConfigureAwait(false);
        platform.RegisterUninstall(installDir, state);
        return state;
    }

    /// <summary>Removes the installation. Returns what could not be deleted (the running updater's own exe, say).</summary>
    public static List<string> Uninstall(IPlatform platform, string installDir, bool removeUserData)
    {
        var left = new List<string>();
        platform.Unregister(installDir);
        DeleteTree(installDir, left);
        if (removeUserData) DeleteTree(platform.UserDataDir, left);
        return left;
    }

    private static void DeleteTree(string dir, List<string> left)
    {
        if (!Directory.Exists(dir)) return;
        foreach (var f in Directory.EnumerateFiles(dir, "*", SearchOption.AllDirectories))
        {
            try { File.SetAttributes(f, FileAttributes.Normal); File.Delete(f); }
            catch (Exception e) when (e is IOException or UnauthorizedAccessException) { left.Add(f); }
        }
        foreach (var d in Directory.EnumerateDirectories(dir, "*", SearchOption.AllDirectories).OrderByDescending(d => d.Length))
        {
            try { Directory.Delete(d); } catch (Exception e) when (e is IOException or UnauthorizedAccessException) { }
        }
        try { Directory.Delete(dir); } catch (Exception e) when (e is IOException or UnauthorizedAccessException) { }
    }
}
