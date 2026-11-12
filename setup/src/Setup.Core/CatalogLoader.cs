namespace QuickNotes.Setup;

/// <summary>Fetches what a person can choose from: the branches that have published builds, newest build first.</summary>
public static class CatalogLoader
{
    /// <summary>
    /// Lists releases and branches. Listing branches is best effort: if it fails (rate limit, network blip) the
    /// releases alone are used, so a deleted branch may still show up but nothing the person needs disappears.
    /// </summary>
    public static async Task<IReadOnlyList<BranchChoice>> LoadAsync(GitHubClient gh, SetupConfig config,
        string? installedBranch, CancellationToken ct = default)
    {
        var releases = await gh.ListBuildsAsync(ct).ConfigureAwait(false);
        IReadOnlyList<string>? branches = null;
        try { branches = await gh.ListBranchesAsync(ct).ConfigureAwait(false); }
        catch (SetupException e) when (e.Kind is ErrorKind.Network or ErrorKind.RateLimit) { }
        return VersionCatalog.Build(releases, config.DefaultBranch, branches, installedBranch);
    }
}
