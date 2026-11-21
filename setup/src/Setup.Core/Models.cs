using System.Text.Json;
using System.Text.Json.Serialization;

namespace QuickNotes.Setup;

/// <summary>One downloadable part of the program ("pack" in docs/plans/build-packs-and-updates.md).</summary>
public sealed class PackInfo
{
    public string Id { get; set; } = "";
    public string Title { get; set; } = "";
    public string File { get; set; } = "";
    public long Size { get; set; }
    public string Sha256 { get; set; } = "";
    public long InstalledSize { get; set; }
    public string InputsHash { get; set; } = "";
    public string InstallTo { get; set; } = "";
    public string Mode { get; set; } = "folder";   // "folder": the target folder is replaced; "files": files are merged in
    public bool Required { get; set; }
    public string? Group { get; set; }
    /// <summary>
    /// Set for a third-party pack: the file is downloaded from this upstream address (a PyPI wheel, the Python
    /// embeddable zip) instead of being attached to the release. <see cref="Size"/> and <see cref="Sha256"/> describe
    /// that download, so the signed manifest decides which bytes are accepted. <see cref="File"/> is empty then.
    /// </summary>
    public string? Url { get; set; }
    /// <summary>With <see cref="Url"/>: the only entries of the download that are installed (a wheel holds far more than the app uses).</summary>
    public List<string>? Keep { get; set; }
}

public sealed class GroupInfo
{
    public string Title { get; set; } = "";
    public bool Default { get; set; }
}

public sealed class RequirementInfo
{
    public string Id { get; set; } = "";
    public List<string> Needs { get; set; } = new();
}

/// <summary>manifest.json, written by dev_tools/make_release.py (format 1).</summary>
public sealed class Manifest
{
    public const int SupportedFormat = 1;

    /// <summary>The only hosts a pack's <c>url</c> may point at. Even then the SHA-256 in the signed manifest must match.</summary>
    public static readonly string[] UpstreamHosts = { "files.pythonhosted.org", "www.python.org" };

    public int Format { get; set; }
    public string Repository { get; set; } = "";
    public string Branch { get; set; } = "";
    public int Build { get; set; }
    public string Commit { get; set; } = "";
    public string BuiltAt { get; set; } = "";
    public string Label { get; set; } = "";
    public Dictionary<string, GroupInfo> Groups { get; set; } = new();
    public List<PackInfo> Packs { get; set; } = new();
    public List<RequirementInfo> Requirements { get; set; } = new();

    public static Manifest Parse(string json)
    {
        Manifest? m;
        try { m = JsonSerializer.Deserialize<Manifest>(json, SetupConfig.Options); }
        catch (JsonException e) { throw new SetupException(ErrorKind.BadData, $"manifest.json is not valid: {e.Message}", e); }
        if (m is null) throw new SetupException(ErrorKind.BadData, "manifest.json is empty.");
        if (m.Format != SupportedFormat)
            throw new SetupException(ErrorKind.BadData,
                $"This release uses manifest format {m.Format}; this program understands {SupportedFormat}. " +
                "Download a newer installer or updater.");
        m.Validate();
        return m;
    }

    /// <summary>The manifest comes off the network, so nothing in it is trusted to be a safe path or name.</summary>
    internal void Validate()
    {
        if (Packs.Count == 0) throw new SetupException(ErrorKind.BadData, "manifest.json lists no packs.");
        var ids = new HashSet<string>();
        foreach (var p in Packs)
        {
            if (!System.Text.RegularExpressions.Regex.IsMatch(p.Id, "^[a-z0-9-]{1,40}$") || !ids.Add(p.Id))
                throw new SetupException(ErrorKind.BadData, $"manifest.json has a bad or repeated pack id \"{p.Id}\".");
            if (p.Mode is not ("folder" or "files"))
                throw new SetupException(ErrorKind.BadData, $"Pack {p.Id}: unknown mode \"{p.Mode}\".");
            if (p.Url is null)
            {
                if (p.File.Length == 0 || p.File.IndexOfAny(new[] { '/', '\\', ':' }) >= 0 || p.File.Contains(".."))
                    throw new SetupException(ErrorKind.BadData, $"Pack {p.Id}: unsafe file name \"{p.File}\".");
            }
            else
            {
                if (!Uri.TryCreate(p.Url, UriKind.Absolute, out var uri) || uri.Scheme != Uri.UriSchemeHttps ||
                    Array.IndexOf(UpstreamHosts, uri.Host.ToLowerInvariant()) < 0)
                    throw new SetupException(ErrorKind.BadData, $"Pack {p.Id}: \"{p.Url}\" is not an https address on a host this program downloads from.");
                if (p.Keep is null || p.Keep.Count == 0)
                    throw new SetupException(ErrorKind.BadData, $"Pack {p.Id}: an upstream download must list the files to install.");
                foreach (var k in p.Keep) PathSafety.CheckRelative(k, $"Pack {p.Id} keep entry");
            }
            if (p.Sha256.Length != 64 || !p.Sha256.All(Uri.IsHexDigit))
                throw new SetupException(ErrorKind.BadData, $"Pack {p.Id}: bad sha256.");
            if (p.Size <= 0 || p.InstalledSize < 0)
                throw new SetupException(ErrorKind.BadData, $"Pack {p.Id}: bad size.");
            PathSafety.CheckRelative(p.InstallTo, $"Pack {p.Id} installTo");
            if (p.Group is not null && !Groups.ContainsKey(p.Group))
                throw new SetupException(ErrorKind.BadData, $"Pack {p.Id}: unknown group \"{p.Group}\".");
        }
    }
}

public sealed class AssetInfo
{
    public long Id { get; set; }
    public string Name { get; set; } = "";
    public long Size { get; set; }
    public string ApiUrl { get; set; } = "";
    public string BrowserUrl { get; set; } = "";
}

/// <summary>A GitHub release that make_release.py published (it carries the marker line).</summary>
public sealed class ReleaseInfo
{
    public string Tag { get; set; } = "";
    public string Branch { get; set; } = "";
    public int Build { get; set; }
    public string Commit { get; set; } = "";
    public DateTimeOffset? PublishedAt { get; set; }
    public List<AssetInfo> Assets { get; set; } = new();

    public AssetInfo? Asset(string name) => Assets.FirstOrDefault(a => a.Name == name);
    public string ShortCommit => Commit.Length > 7 ? Commit[..7] : Commit;
}

/// <summary>What is installed, kept in install-state.json in the install folder.</summary>
public sealed class InstallState
{
    public const string FileName = "install-state.json";

    public int Format { get; set; } = 1;
    public string Repository { get; set; } = "";
    public string Branch { get; set; } = "";
    public int Build { get; set; }
    public string Commit { get; set; } = "";
    public string Label { get; set; } = "";
    public string InstalledAt { get; set; } = "";
    public Dictionary<string, InstalledPack> Packs { get; set; } = new();
}

public sealed class InstalledPack
{
    public int Build { get; set; }
    public string InputsHash { get; set; } = "";
    public string Sha256 { get; set; } = "";
    public string InstallTo { get; set; } = "";
    public string Mode { get; set; } = "folder";
    /// <summary>Install-folder-relative paths, forward slashes. Used to remove stale files and to check for damage.</summary>
    public List<string> Files { get; set; } = new();
}

internal static class Json
{
    public static readonly JsonSerializerOptions Write = new()
    {
        WriteIndented = true,
        PropertyNamingPolicy = JsonNamingPolicy.CamelCase,
        PropertyNameCaseInsensitive = true,
        DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull,
    };
}
