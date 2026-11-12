using System.Text.RegularExpressions;

namespace QuickNotes.Setup;

/// <summary>A GitHub repository, parsed from whatever form a person would paste into a config file.</summary>
public sealed record RepoRef(string Owner, string Name)
{
    private static readonly Regex Pattern = new(
        @"^(?:(?:https?|ssh)://(?:git@)?(?:www\.)?github\.com[/:]|git@github\.com:|(?:www\.)?github\.com/)?" +
        @"(?<owner>[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)/(?<name>[A-Za-z0-9_.-]+?)(?:\.git)?/?(?:[/?#].*)?$",
        RegexOptions.Compiled | RegexOptions.CultureInvariant);

    public string FullName => $"{Owner}/{Name}";
    public string WebUrl => $"https://github.com/{Owner}/{Name}";

    public static RepoRef Parse(string? text)
    {
        var m = Pattern.Match((text ?? "").Trim());
        if (!m.Success)
            throw new SetupException(ErrorKind.Config,
                $"\"{text}\" is not a GitHub repository. Use a URL such as https://github.com/owner/name.");
        return new RepoRef(m.Groups["owner"].Value, m.Groups["name"].Value);
    }

    public override string ToString() => FullName;
}
