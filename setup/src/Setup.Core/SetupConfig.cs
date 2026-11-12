using System.Reflection;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace QuickNotes.Setup;

/// <summary>
/// The JSON file that tells the installer (<c>installer.config.json</c>) or the updater
/// (<c>updater.config.json</c>) which repository to use:
/// <code>
/// { "repository": "https://github.com/owner/name", "defaultBranch": "main" }
/// </code>
/// Comments and trailing commas are accepted so a person can annotate it.
/// </summary>
public sealed class SetupConfig
{
    public string Repository { get; set; } = "";
    public string DefaultBranch { get; set; } = "main";
    public string ApiBaseUrl { get; set; } = "https://api.github.com";
    public string AppName { get; set; } = "Quick Notes";

    [JsonIgnore] public RepoRef Repo => RepoRef.Parse(Repository);

    internal static readonly JsonSerializerOptions Options = new()
    {
        PropertyNameCaseInsensitive = true,
        ReadCommentHandling = JsonCommentHandling.Skip,
        AllowTrailingCommas = true,
    };

    public static SetupConfig Parse(string json, string source)
    {
        SetupConfig? cfg;
        try
        {
            cfg = JsonSerializer.Deserialize<SetupConfig>(json, Options);
        }
        catch (JsonException e)
        {
            throw new SetupException(ErrorKind.Config, $"{source} is not valid JSON: {e.Message}", e);
        }
        if (cfg is null)
            throw new SetupException(ErrorKind.Config, $"{source} is empty.");
        if (string.IsNullOrWhiteSpace(cfg.Repository))
            throw new SetupException(ErrorKind.Config, $"{source} has no \"repository\" (a GitHub URL).");
        try { _ = cfg.Repo; }
        catch (SetupException e) { throw new SetupException(ErrorKind.Config, $"{source}: {e.Message}", e); }
        if (string.IsNullOrWhiteSpace(cfg.DefaultBranch))
            throw new SetupException(ErrorKind.Config, $"{source} has an empty \"defaultBranch\".");
        if (!Uri.TryCreate(cfg.ApiBaseUrl, UriKind.Absolute, out var api) || api.Scheme != Uri.UriSchemeHttps)
            throw new SetupException(ErrorKind.Config, $"{source}: \"apiBaseUrl\" must be an https URL.");
        cfg.ApiBaseUrl = cfg.ApiBaseUrl.TrimEnd('/');
        return cfg;
    }

    public static SetupConfig Load(string path)
    {
        string text;
        try { text = File.ReadAllText(path); }
        catch (IOException e) { throw new SetupException(ErrorKind.Config, $"Cannot read {path}: {e.Message}", e); }
        catch (UnauthorizedAccessException e) { throw new SetupException(ErrorKind.Config, $"Cannot read {path}: {e.Message}", e); }
        return Parse(text, Path.GetFileName(path));
    }

    /// <summary>The file next to the running exe wins (so it can be edited); else the copy built into it.</summary>
    public static SetupConfig LoadFor(string fileName, Assembly embeddedIn)
    {
        var dir = Path.GetDirectoryName(Environment.ProcessPath) ?? AppContext.BaseDirectory;
        var beside = Path.Combine(dir, fileName);
        if (File.Exists(beside)) return Load(beside);
        using var stream = embeddedIn.GetManifestResourceStream(fileName);
        if (stream is null)
            throw new SetupException(ErrorKind.Config,
                $"{fileName} was not found next to the program, and none is built in.");
        using var reader = new StreamReader(stream);
        return Parse(reader.ReadToEnd(), fileName + " (built in)");
    }
}
