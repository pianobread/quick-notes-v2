using System.Text.Json;
using System.Text.RegularExpressions;

namespace QuickNotes.Setup;

/// <summary>
/// The first line of a managed release's body, written by make_release.py:
/// <c>&lt;!-- quicknotes-release: {"format":1,"branch":"main","build":42,"commit":"..."} --&gt;</c>.
/// Releases without it (the old rolling prebuilt-* ones, anything made by hand) are not ours.
/// </summary>
public static class ReleaseMarker
{
    private static readonly Regex Line = new(@"^<!-- quicknotes-release: (\{.*\}) -->$", RegexOptions.Compiled);

    public static (string Branch, int Build, string Commit)? Parse(string? body)
    {
        if (string.IsNullOrWhiteSpace(body)) return null;
        var first = body.TrimStart('﻿').Split('\n')[0].Trim();
        var m = Line.Match(first);
        if (!m.Success) return null;
        try
        {
            using var doc = JsonDocument.Parse(m.Groups[1].Value);
            var root = doc.RootElement;
            if (root.ValueKind != JsonValueKind.Object) return null;
            if (!root.TryGetProperty("branch", out var b) || b.ValueKind != JsonValueKind.String) return null;
            if (!root.TryGetProperty("build", out var n) || n.ValueKind != JsonValueKind.Number || !n.TryGetInt32(out var build)) return null;
            var commit = root.TryGetProperty("commit", out var c) && c.ValueKind == JsonValueKind.String ? c.GetString()! : "";
            return (b.GetString()!, build, commit);
        }
        catch (JsonException)
        {
            return null;
        }
    }
}
