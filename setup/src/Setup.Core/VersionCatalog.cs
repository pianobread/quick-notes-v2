namespace QuickNotes.Setup;

/// <summary>One branch the user can pick, with the builds published on it (newest first).</summary>
public sealed record BranchChoice(string Name, IReadOnlyList<ReleaseInfo> Builds, bool IsDefault)
{
    public ReleaseInfo? Newest => Builds.Count > 0 ? Builds[0] : null;
    public override string ToString() => Builds.Count == 0 ? $"{Name} (no builds yet)" : Name;
}

public static class VersionCatalog
{
    /// <summary>
    /// Branches that have at least one published build, default branch first, then alphabetical. The default
    /// branch is always listed even when it has no builds yet, so the choice never silently disappears.
    /// <paramref name="existingBranches"/> (when GitHub could list them) drops builds of deleted branches, except for
    /// <paramref name="alwaysKeep"/> (the branch that is installed now).
    /// </summary>
    public static IReadOnlyList<BranchChoice> Build(IEnumerable<ReleaseInfo> releases, string defaultBranch,
        IEnumerable<string>? existingBranches = null, string? alwaysKeep = null)
    {
        var alive = existingBranches?.ToHashSet(StringComparer.Ordinal);
        var byBranch = new Dictionary<string, List<ReleaseInfo>>(StringComparer.Ordinal);
        foreach (var r in releases)
        {
            if (alive is not null && !alive.Contains(r.Branch) && r.Branch != defaultBranch && r.Branch != alwaysKeep) continue;
            if (!byBranch.TryGetValue(r.Branch, out var list)) byBranch[r.Branch] = list = new List<ReleaseInfo>();
            list.Add(r);
        }
        byBranch.TryAdd(defaultBranch, new List<ReleaseInfo>());

        var choices = new List<BranchChoice>();
        foreach (var (name, list) in byBranch)
        {
            // Same build published twice (a re-run): keep the newest publication.
            var builds = list.GroupBy(r => r.Build)
                             .Select(g => g.OrderByDescending(r => r.PublishedAt ?? DateTimeOffset.MinValue).First())
                             .OrderByDescending(r => r.Build)
                             .ToList();
            choices.Add(new BranchChoice(name, builds, name == defaultBranch));
        }
        return choices.OrderByDescending(c => c.IsDefault).ThenBy(c => c.Name, StringComparer.OrdinalIgnoreCase).ToList();
    }

    /// <summary>
    /// The branch to select automatically: the one that is installed (a person who switched to another branch should not
    /// be moved back by surprise), else the configured default, else the first one that has builds.
    /// </summary>
    public static BranchChoice? Pick(IReadOnlyList<BranchChoice> choices, string? installedBranch, string defaultBranch)
    {
        if (installedBranch is not null && choices.FirstOrDefault(c => c.Name == installedBranch && c.Builds.Count > 0) is { } installed)
            return installed;
        return choices.FirstOrDefault(c => c.Name == defaultBranch && c.Builds.Count > 0)
               ?? choices.FirstOrDefault(c => c.Builds.Count > 0)
               ?? choices.FirstOrDefault();
    }
}
