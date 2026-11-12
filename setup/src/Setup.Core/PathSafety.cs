namespace QuickNotes.Setup;

/// <summary>Paths that came from a manifest or an archive must stay inside the folder they are meant for.</summary>
public static class PathSafety
{
    private static readonly string[] Reserved =
        { "CON", "PRN", "AUX", "NUL", "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
          "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9" };

    /// <summary>Throws unless <paramref name="rel"/> is a plain relative path (no drive, no "..", no odd names).</summary>
    public static void CheckRelative(string rel, string what)
    {
        if (string.IsNullOrWhiteSpace(rel) || rel.StartsWith('/') || rel.StartsWith('\\') || rel.Contains(':') ||
            rel.Contains('\0'))
            throw new SetupException(ErrorKind.BadData, $"{what} is not a safe relative path: \"{rel}\".");
        foreach (var part in rel.Split('/', '\\'))
        {
            if (part.Length == 0 || part == "." || part == ".." || part.EndsWith('.') || part.EndsWith(' '))
                throw new SetupException(ErrorKind.BadData, $"{what} is not a safe relative path: \"{rel}\".");
            var stem = part.Split('.')[0].ToUpperInvariant();
            if (Array.IndexOf(Reserved, stem) >= 0)
                throw new SetupException(ErrorKind.BadData, $"{what} uses a reserved name: \"{rel}\".");
        }
    }

    /// <summary>The absolute path of <paramref name="rel"/> under <paramref name="root"/>, after <see cref="CheckRelative"/>.</summary>
    public static string Under(string root, string rel, string what = "path")
    {
        CheckRelative(rel, what);
        var full = Path.GetFullPath(Path.Combine(root, rel.Replace('/', Path.DirectorySeparatorChar)));
        var rootFull = Path.GetFullPath(root).TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar;
        if (!full.StartsWith(rootFull, OperatingSystem.IsWindows() ? StringComparison.OrdinalIgnoreCase : StringComparison.Ordinal))
            throw new SetupException(ErrorKind.BadData, $"{what} escapes its folder: \"{rel}\".");
        return full;
    }

    public static string Normalize(string rel) => rel.Replace('\\', '/');
}
