using System.Security.Cryptography;
using System.Text.Json;

namespace QuickNotes.Setup;

/// <summary>Where the work is: a stage name for the log, a message for people, and overall progress 0..1 (or -1 when unknown).</summary>
public sealed record SetupProgress(string Stage, string Message, double Fraction);

/// <summary>
/// Downloads, verifies and swaps in packs. Order of events, chosen so a failure at any point leaves the previous
/// working install behind:
/// <list type="number">
/// <item>download each pack to <c>.staging</c>, check size and SHA-256, unpack and check every entry;</item>
/// <item>only when everything is ready, run <paramref name="beforeSwap"/> (the updater closes Quick Notes here, so it is
/// closed for seconds, not for the length of the download);</item>
/// <item>swap packs in by rename, moving what was there to <c>.old</c>; on any failure undo in reverse order;</item>
/// <item>write <c>install-state.json</c> last. It is the commit point.</item>
/// </list>
/// </summary>
public sealed class InstallEngine
{
    private readonly GitHubClient _gh;
    public string InstallDir { get; }
    private string Staging => Path.Combine(InstallDir, ".staging");
    private string Old => Path.Combine(InstallDir, ".old");

    public InstallEngine(GitHubClient gh, string installDir)
    {
        _gh = gh;
        InstallDir = Path.GetFullPath(installDir);
    }

    public async Task<InstallState> ApplyAsync(UpdatePlan plan, ReleaseInfo release, InstallState? previous,
        IProgress<SetupProgress>? progress, CancellationToken ct, Func<CancellationToken, Task>? beforeSwap = null)
    {
        var manifest = plan.Manifest;
        var work = plan.Work.ToList();
        Directory.CreateDirectory(InstallDir);
        CleanLeftovers();
        var stage = Path.Combine(Staging, release.Tag);
        Directory.CreateDirectory(stage);
        var unpacked = new Dictionary<string, List<string>>();

        try
        {
            // 1. download + verify + unpack
            long totalBytes = Math.Max(1, work.Sum(i => i.Pack.Size));
            long doneBytes = 0;
            foreach (var item in work)
            {
                ct.ThrowIfCancellationRequested();
                var pack = item.Pack;
                var zip = Path.Combine(stage, pack.Url is null ? pack.File : pack.Id + ".zip");
                var baseBytes = doneBytes;
                var p = new Progress<long>(b => progress?.Report(new SetupProgress("download",
                    $"Downloading {pack.Title}  ({Format(baseBytes + b)} of {Format(totalBytes)})", 0.8 * (baseBytes + b) / totalBytes)));
                if (pack.Url is not null)
                    await _gh.DownloadUrlAsync(pack.Url, zip, p, ct).ConfigureAwait(false);
                else
                {
                    var asset = release.Asset(pack.File)
                        ?? throw new SetupException(ErrorKind.BadData, $"Release {release.Tag} has no file {pack.File}.");
                    await _gh.DownloadAssetAsync(asset, zip, p, ct).ConfigureAwait(false);
                }
                doneBytes += pack.Size;

                progress?.Report(new SetupProgress("verify", $"Checking {pack.Title}", 0.8 * doneBytes / totalBytes));
                Verify(zip, pack);
                unpacked[pack.Id] = ZipExtractor.Extract(zip, Path.Combine(stage, pack.Id), pack.InstalledSize, pack.Keep);
                File.Delete(zip);
            }

            // Packs this manifest no longer has (an older build shipped one big "core" that is now several packs).
            var retired = previous is null ? new List<string>()
                : previous.Packs.Keys.Where(id => manifest.Packs.All(p => p.Id != id)).ToList();

            // 2. close whatever uses the files, now that everything needed is on disk
            if (beforeSwap is not null && (work.Count > 0 || retired.Count > 0))
            {
                progress?.Report(new SetupProgress("close", "Closing Quick Notes", 0.85));
                await beforeSwap(ct).ConfigureAwait(false);
            }

            // 3. swap, undoing everything if any step fails
            progress?.Report(new SetupProgress("install", "Installing", 0.9));
            var journal = new List<Action>();
            var state = Clone(previous) ?? new InstallState();
            try
            {
                foreach (var item in work)
                {
                    var pack = item.Pack;
                    var files = pack.Mode == "folder"
                        ? SwapFolder(pack, Path.Combine(stage, pack.Id), unpacked[pack.Id], journal)
                        : SwapFiles(pack, Path.Combine(stage, pack.Id), unpacked[pack.Id],
                                    previous?.Packs.GetValueOrDefault(pack.Id), journal);
                    state.Packs[pack.Id] = new InstalledPack
                    {
                        Build = manifest.Build, InputsHash = pack.InputsHash, Sha256 = pack.Sha256,
                        InstallTo = pack.InstallTo, Mode = pack.Mode, Files = files,
                    };
                }
                RetirePacks(retired, previous!, state, journal);
                state.Repository = manifest.Repository;
                state.Branch = manifest.Branch;
                state.Build = manifest.Build;
                state.Commit = manifest.Commit;
                state.Label = manifest.Label;
                state.InstalledAt = DateTimeOffset.UtcNow.ToString("yyyy-MM-ddTHH:mm:ssZ");
                InstallStateStore.Save(InstallDir, state);   // commit point
            }
            catch (Exception e)
            {
                for (var i = journal.Count - 1; i >= 0; i--)
                {
                    try { journal[i](); } catch (Exception undo) when (undo is IOException or UnauthorizedAccessException) { }
                }
                if (e is IOException or UnauthorizedAccessException)
                    throw new SetupException(ErrorKind.FilesInUse,
                        "Some files could not be replaced because they are in use. Close Quick Notes and try again. " +
                        "Nothing was changed.", e);
                throw;
            }
            progress?.Report(new SetupProgress("done", "Done", 1));
            return state;
        }
        finally
        {
            TryDelete(Staging);
            TryDelete(Old);
        }
    }

    private static void Verify(string zip, PackInfo pack)
    {
        var info = new FileInfo(zip);
        if (info.Length != pack.Size)
            throw new SetupException(ErrorKind.BadData, $"{pack.Title}: downloaded {info.Length} bytes, expected {pack.Size}.");
        using var f = File.OpenRead(zip);
        var hash = Convert.ToHexString(SHA256.HashData(f)).ToLowerInvariant();
        if (!string.Equals(hash, pack.Sha256, StringComparison.OrdinalIgnoreCase))
            throw new SetupException(ErrorKind.BadData, $"{pack.Title}: the download is corrupt (checksum does not match).");
    }

    private List<string> SwapFolder(PackInfo pack, string staged, List<string> entries, List<Action> journal)
    {
        var target = PathSafety.Under(InstallDir, pack.InstallTo, $"Pack {pack.Id} installTo");
        var backup = Path.Combine(Old, pack.Id);
        var movedAway = false;
        if (Directory.Exists(target))
        {
            Directory.CreateDirectory(Old);
            Directory.Move(target, backup);
            movedAway = true;
        }
        journal.Add(() =>
        {
            if (Directory.Exists(target)) Directory.Delete(target, true);
            if (movedAway && Directory.Exists(backup)) Directory.Move(backup, target);
        });
        Directory.CreateDirectory(Path.GetDirectoryName(target)!);
        Directory.Move(staged, target);
        return entries.Select(e => PathSafety.Normalize(pack.InstallTo.TrimEnd('/', '\\')) + "/" + e).ToList();
    }

    /// <summary>
    /// Drops packs the new manifest does not list. Their files are removed unless a pack that stays owns them too
    /// (the files of the old single "core" pack are mostly re-supplied by its successors), so nothing is deleted
    /// and then downloaded again, and nothing the new build needs is lost. Undone with the rest if the swap fails.
    /// </summary>
    private void RetirePacks(List<string> retired, InstallState previous, InstallState state, List<Action> journal)
    {
        foreach (var id in retired)
        {
            var owned = state.Packs.Where(kv => kv.Key != id).SelectMany(kv => kv.Value.Files)
                             .ToHashSet(StringComparer.OrdinalIgnoreCase);
            foreach (var rel in previous.Packs[id].Files.Where(f => !owned.Contains(f)))
            {
                string path;
                try { path = PathSafety.Under(InstallDir, rel, "An installed file"); } catch (SetupException) { continue; }
                if (!File.Exists(path)) continue;
                var backup = Path.Combine(Old, id, "retired", rel.Replace('/', Path.DirectorySeparatorChar));
                Directory.CreateDirectory(Path.GetDirectoryName(backup)!);
                File.Move(path, backup, overwrite: true);
                journal.Add(() => { if (File.Exists(backup)) File.Move(backup, path, overwrite: true); });
            }
            state.Packs.Remove(id);
        }
    }

    /// <summary>Files named *.config.json are the user's to edit: an existing one is kept and the new one is not written.</summary>
    private List<string> SwapFiles(PackInfo pack, string staged, List<string> entries, InstalledPack? before, List<Action> journal)
    {
        var prefix = PathSafety.Normalize(pack.InstallTo.TrimEnd('/', '\\')) + "/";
        var recorded = new List<string>();
        foreach (var entry in entries)
        {
            var rel = prefix + entry;
            var dest = PathSafety.Under(InstallDir, rel, $"Pack {pack.Id} file");
            recorded.Add(rel);
            if (entry.EndsWith(".config.json", StringComparison.OrdinalIgnoreCase) && File.Exists(dest)) continue;
            var backup = Path.Combine(Old, pack.Id, entry.Replace('/', Path.DirectorySeparatorChar));
            var movedAway = false;
            Directory.CreateDirectory(Path.GetDirectoryName(dest)!);
            if (File.Exists(dest))
            {
                Directory.CreateDirectory(Path.GetDirectoryName(backup)!);
                File.Move(dest, backup, overwrite: true);   // a running exe can be renamed on Windows, not overwritten
                movedAway = true;
            }
            journal.Add(() =>
            {
                if (File.Exists(dest)) File.Delete(dest);
                if (movedAway && File.Exists(backup)) File.Move(backup, dest);
            });
            File.Move(Path.Combine(staged, entry.Replace('/', Path.DirectorySeparatorChar)), dest);
        }
        // Files an earlier build of this pack had and this one does not.
        if (before is not null)
        {
            var keep = recorded.ToHashSet(StringComparer.OrdinalIgnoreCase);
            foreach (var old in before.Files.Where(f => !keep.Contains(f)))
            {
                string path;
                try { path = PathSafety.Under(InstallDir, old, "An installed file"); } catch (SetupException) { continue; }
                if (!File.Exists(path)) continue;
                var backup = Path.Combine(Old, pack.Id, "stale", old.Replace('/', Path.DirectorySeparatorChar));
                Directory.CreateDirectory(Path.GetDirectoryName(backup)!);
                File.Move(path, backup, overwrite: true);
                journal.Add(() => { if (File.Exists(backup)) File.Move(backup, path, overwrite: true); });
            }
        }
        return recorded;
    }

    /// <summary>Remove what an earlier, interrupted run left behind. Best effort: a file may still be locked.</summary>
    public void CleanLeftovers()
    {
        TryDelete(Staging);
        TryDelete(Old);
    }

    internal static void TryDelete(string dir)
    {
        try { if (Directory.Exists(dir)) Directory.Delete(dir, true); }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException) { }
    }

    private static InstallState? Clone(InstallState? s) =>
        s is null ? null : JsonSerializer.Deserialize<InstallState>(JsonSerializer.Serialize(s, Json.Write), SetupConfig.Options);

    public static string Format(long bytes) =>
        bytes >= 1L << 30 ? $"{bytes / (double)(1L << 30):0.0} GB" :
        bytes >= 1L << 20 ? $"{bytes / (double)(1L << 20):0.0} MB" :
        $"{Math.Max(1, bytes / 1024)} KB";
}
