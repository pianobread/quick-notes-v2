namespace QuickNotes.Setup.Ui;

/// <summary>One line in the version drop-down.</summary>
public sealed record BuildItem(ReleaseInfo Release, bool IsInstalled, bool IsNewest)
{
    public override string ToString()
    {
        var parts = new List<string> { $"Build {Release.Build}" };
        if (IsNewest) parts.Add("newest");
        if (IsInstalled) parts.Add("installed");
        var text = string.Join(", ", parts);
        var date = Release.PublishedAt?.ToLocalTime().ToString("d MMM yyyy");
        return $"{text}  ·  {(date is null ? "" : date + "  ·  ")}{Release.ShortCommit}";
    }
}

public static class ErrorText
{
    /// <summary>What to show for any exception; expected failures already carry a sentence fit for people.</summary>
    public static string For(Exception e) => e switch
    {
        SetupException s => s.Message,
        OperationCanceledException => "Cancelled.",
        UnauthorizedAccessException => "Windows did not allow access to a file or folder: " + e.Message,
        IOException => "A file operation failed: " + e.Message,
        _ => "Something unexpected went wrong: " + e.Message,
    };

    /// <summary>True when a GitHub token might fix it (private repository, rejected token, anonymous rate limit).</summary>
    public static bool TokenMayHelp(Exception e) => e is SetupException { Kind: ErrorKind.NotFound or ErrorKind.Auth or ErrorKind.RateLimit };
}
