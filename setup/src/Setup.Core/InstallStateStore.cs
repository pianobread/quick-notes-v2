using System.Text.Json;

namespace QuickNotes.Setup;

public static class InstallStateStore
{
    public static string PathFor(string installDir) => Path.Combine(installDir, InstallState.FileName);

    /// <summary>Null when nothing is installed there. A damaged file is treated as "unknown", not as an error: the install can be repaired.</summary>
    public static InstallState? Load(string installDir)
    {
        try
        {
            var text = File.ReadAllText(PathFor(installDir));
            var s = JsonSerializer.Deserialize<InstallState>(text, SetupConfig.Options);
            return s is { Format: 1 } ? s : null;
        }
        catch (Exception e) when (e is IOException or JsonException or UnauthorizedAccessException)
        {
            return null;
        }
    }

    public static void Save(string installDir, InstallState state)
    {
        var path = PathFor(installDir);
        var temp = path + ".tmp";
        Directory.CreateDirectory(installDir);
        // Write beside the target and move over it, so a crash leaves the old file or the new one, never half of one.
        File.WriteAllText(temp, JsonSerializer.Serialize(state, Json.Write), new System.Text.UTF8Encoding(false));
        File.Move(temp, path, overwrite: true);
    }

    public static bool FilesPresent(string installDir, InstalledPack pack)
    {
        foreach (var rel in pack.Files)
        {
            try
            {
                if (!File.Exists(PathSafety.Under(installDir, rel, "An installed file"))) return false;
            }
            catch (SetupException) { return false; }
        }
        return pack.Files.Count > 0;
    }
}
