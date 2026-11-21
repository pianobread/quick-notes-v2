using System.IO.Compression;

namespace QuickNotes.Setup;

/// <summary>Unpacks a pack's zip. The archive is data from the network, so every entry is checked before it is written.</summary>
public static class ZipExtractor
{
    /// <summary>Extracts into <paramref name="destination"/> (which must be empty or absent). Returns the entry paths, forward slashes, sorted.</summary>
    /// <param name="maxTotalBytes">Refuse an archive that holds more than this once unpacked (the manifest declares the exact size).</param>
    /// <param name="keep">When given, only these entries are extracted, and every one of them must exist (a stale list is an error).</param>
    public static List<string> Extract(string zipPath, string destination, long maxTotalBytes,
        IReadOnlyCollection<string>? keep = null)
    {
        Directory.CreateDirectory(destination);
        var written = new List<string>();
        var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        long total = 0;
        try
        {
            using var zip = ZipFile.OpenRead(zipPath);
            var entries = zip.Entries.ToList();
            if (keep is not null)
            {
                var wanted = new HashSet<string>(keep.Select(PathSafety.Normalize), StringComparer.Ordinal);
                entries = entries.Where(e => wanted.Contains(PathSafety.Normalize(e.FullName))).ToList();
                var missing = wanted.Except(entries.Select(e => PathSafety.Normalize(e.FullName))).ToList();
                if (missing.Count > 0)
                    throw new SetupException(ErrorKind.BadData,
                        $"{Path.GetFileName(zipPath)} does not contain {missing.Count} expected file(s), for example \"{missing[0]}\".");
            }
            long declared = entries.Sum(e => e.Length);
            if (declared > maxTotalBytes)
                throw new SetupException(ErrorKind.BadData, $"{Path.GetFileName(zipPath)} unpacks to more than the manifest says ({declared} > {maxTotalBytes} bytes).");
            foreach (var entry in entries)
            {
                var name = PathSafety.Normalize(entry.FullName);
                if (name.EndsWith('/')) continue;                                  // directory entry
                PathSafety.CheckRelative(name, "An entry in " + Path.GetFileName(zipPath));
                if (((entry.ExternalAttributes >> 16) & 0xF000) == 0xA000)
                    throw new SetupException(ErrorKind.BadData, $"{Path.GetFileName(zipPath)} contains a symbolic link ({name}).");
                if (!seen.Add(name))
                    throw new SetupException(ErrorKind.BadData, $"{Path.GetFileName(zipPath)} contains \"{name}\" twice.");
                var target = PathSafety.Under(destination, name, "An entry in " + Path.GetFileName(zipPath));
                Directory.CreateDirectory(Path.GetDirectoryName(target)!);
                using var src = entry.Open();
                using var dst = new FileStream(target, FileMode.CreateNew, FileAccess.Write, FileShare.None);
                var buffer = new byte[81920];
                int n;
                while ((n = src.Read(buffer, 0, buffer.Length)) > 0)
                {
                    total += n;
                    if (total > maxTotalBytes)
                        throw new SetupException(ErrorKind.BadData, $"{Path.GetFileName(zipPath)} unpacks to more than it declared.");
                    dst.Write(buffer, 0, n);
                }
                written.Add(name);
            }
        }
        catch (InvalidDataException e)
        {
            throw new SetupException(ErrorKind.BadData, $"{Path.GetFileName(zipPath)} is damaged: {e.Message}", e);
        }
        written.Sort(StringComparer.Ordinal);
        return written;
    }
}
