using System.IO.Compression;
using System.Net;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

namespace QuickNotes.Setup.Tests;

public sealed class TempDir : IDisposable
{
    public string Path { get; } = System.IO.Path.Combine(System.IO.Path.GetTempPath(), "qn-setup-test-" + Guid.NewGuid().ToString("N")[..10]);
    public TempDir() => Directory.CreateDirectory(Path);
    public string Combine(params string[] parts) => System.IO.Path.Combine(new[] { Path }.Concat(parts).ToArray());
    public void Dispose() { try { Directory.Delete(Path, true); } catch (IOException) { } }
}

/// <summary>A pack as the fake release serves it.</summary>
public sealed class FakePack
{
    public string Id = "";
    public string Title = "";
    public string InstallTo = "";
    public string Mode = "folder";
    public bool Required = true;
    public string? Group;
    public string InputsHash = "";
    public Dictionary<string, string> Files = new();   // path in zip -> text content
    public bool Corrupt;                               // serve different bytes than the manifest's sha256 says
    public string? Upstream;                           // set: served from this address, not attached to the release
    public string[] Keep = new string[0];              // with Upstream: the manifest's keep list
}

/// <summary>An in-memory GitHub: releases, assets and the API around them, behind an HttpMessageHandler.</summary>
public sealed class FakeGitHub : HttpMessageHandler
{
    public const string Owner = "o", Repo = "r";
    private readonly Dictionary<string, byte[]> _assetsByUrl = new();
    private readonly List<object> _releases = new();
    public List<string> Requests { get; } = new();
    public List<string> AuthHeaders { get; } = new();
    public List<string> Branches { get; } = new() { "main" };
    public Func<HttpRequestMessage, HttpResponseMessage?>? Override { get; set; }

    public SetupConfig Config => SetupConfig.Parse($"{{\"repository\":\"https://github.com/{Owner}/{Repo}\",\"defaultBranch\":\"main\"}}", "test");
    public GitHubClient Client(string? token = null)
    {
        var c = new GitHubClient(new HttpClient(this), Config);
        c.Token = token;   // explicit, so a GITHUB_TOKEN in the environment never leaks into a test
        return c;
    }

    public int Downloads(string file) => Requests.Count(r => r.EndsWith("/" + file));

    public (ReleaseInfo Release, Manifest Manifest) Publish(string branch, int build, IEnumerable<FakePack> packs, bool sign = false)
    {
        var tag = $"build-{branch}-{build}";
        var packList = packs.ToList();
        var manifestPacks = new List<object>();
        long idCounter = _releases.Count * 100 + 1;
        var assets = new List<object>();

        foreach (var p in packList)
        {
            var zip = MakeZip(p.Files);
            var sha = Convert.ToHexString(SHA256.HashData(zip)).ToLowerInvariant();
            var file = $"{p.Id}-{build}.zip";
            var item = new Dictionary<string, object?>
            {
                ["id"] = p.Id, ["title"] = p.Title.Length > 0 ? p.Title : p.Id, ["file"] = file, ["size"] = zip.Length, ["sha256"] = sha,
                ["installedSize"] = p.Files.Sum(f => Encoding.UTF8.GetByteCount(f.Value)), ["inputsHash"] = p.InputsHash.PadRight(64, '0'),
                ["installTo"] = p.InstallTo, ["mode"] = p.Mode, ["required"] = p.Required, ["group"] = p.Group,
            };
            if (p.Upstream is not null)
            {
                item.Remove("file");
                item["url"] = p.Upstream;
                item["keep"] = p.Keep;
                _assetsByUrl[p.Upstream] = p.Corrupt ? Flip(zip) : zip;
            }
            else AddAsset(assets, tag, file, p.Corrupt ? Flip(zip) : zip, ref idCounter);
            manifestPacks.Add(item);
        }
        var manifest = new Dictionary<string, object>
        {
            ["format"] = 1, ["repository"] = $"{Owner}/{Repo}", ["branch"] = branch, ["build"] = build, ["commit"] = new string('c', 40),
            ["builtAt"] = "2026-11-10T19:00:00Z", ["label"] = $"{branch} build {build}",
            ["groups"] = new Dictionary<string, object> { ["editors"] = new { title = "Editors", @default = true } },
            ["packs"] = manifestPacks, ["requirements"] = new[] { new { id = "webview2", needs = new[] { "host" } } },
        };
        var manifestBytes = Encoding.UTF8.GetBytes(JsonSerializer.Serialize(manifest));
        AddAsset(assets, tag, "manifest.json", manifestBytes, ref idCounter);
        ManifestBytes[tag] = manifestBytes;
        var marker = "<!-- quicknotes-release: " + JsonSerializer.Serialize(new Dictionary<string, object>
            { ["format"] = 1, ["branch"] = branch, ["build"] = build, ["commit"] = new string('c', 40) }) + " -->";
        _releases.Add(new Dictionary<string, object>
        {
            ["tag_name"] = tag, ["draft"] = false, ["prerelease"] = branch != "main", ["body"] = marker + "\n\nnotes",
            ["published_at"] = $"2026-11-{Math.Min(28, build):00}T10:00:00Z", ["assets"] = assets,
        });
        if (!Branches.Contains(branch)) Branches.Add(branch);
        var release = GitHubClient.ParseReleases(JsonDocument.Parse(JsonSerializer.Serialize(new[] { _releases[^1] })).RootElement.EnumerateArray()).Single();
        return (release, Manifest.Parse(Encoding.UTF8.GetString(manifestBytes)));
    }

    public Dictionary<string, byte[]> ManifestBytes { get; } = new();

    public void AddUnmanagedRelease(string tag) =>
        _releases.Add(new Dictionary<string, object> { ["tag_name"] = tag, ["draft"] = false, ["body"] = "Built from abc", ["assets"] = new object[0] });

    private void AddAsset(List<object> assets, string tag, string name, byte[] bytes, ref long id)
    {
        var browser = $"https://github.com/{Owner}/{Repo}/releases/download/{tag}/{name}";
        var api = $"https://api.github.com/repos/{Owner}/{Repo}/releases/assets/{id}";
        _assetsByUrl[browser] = bytes;
        _assetsByUrl[api] = bytes;
        assets.Add(new Dictionary<string, object> { ["id"] = id, ["name"] = name, ["size"] = bytes.Length, ["url"] = api, ["browser_download_url"] = browser });
        id++;
    }

    /// <summary>Same length, different bytes: only the checksum can tell.</summary>
    private static byte[] Flip(byte[] zip) { var c = (byte[])zip.Clone(); c[c.Length / 2] ^= 0x55; return c; }

    public static byte[] MakeZip(Dictionary<string, string> files)
    {
        using var ms = new MemoryStream();
        using (var zip = new ZipArchive(ms, ZipArchiveMode.Create, true))
            foreach (var (path, text) in files.OrderBy(f => f.Key, StringComparer.Ordinal))
            {
                var e = zip.CreateEntry(path);
                using var w = new StreamWriter(e.Open(), new UTF8Encoding(false));
                w.Write(text);
            }
        return ms.ToArray();
    }

    protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken ct)
    {
        var url = request.RequestUri!.ToString();
        Requests.Add(url);
        AuthHeaders.Add($"{url} -> {request.Headers.Authorization?.ToString() ?? "(none)"}");
        if (Override?.Invoke(request) is { } custom) return Task.FromResult(custom);
        if (_assetsByUrl.TryGetValue(url, out var bytes))
            return Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK) { Content = new ByteArrayContent(bytes) });
        var path = request.RequestUri.AbsolutePath;
        if (path == $"/repos/{Owner}/{Repo}")
            return Task.FromResult(Json(new { default_branch = "main" }));
        if (path == $"/repos/{Owner}/{Repo}/branches")
            return Task.FromResult(Json(Branches.Select(b => new { name = b }).ToArray()));
        if (path == $"/repos/{Owner}/{Repo}/releases")
        {
            var page = int.Parse(System.Web.HttpUtility.ParseQueryString(request.RequestUri.Query)["page"] ?? "1");
            var perPage = int.Parse(System.Web.HttpUtility.ParseQueryString(request.RequestUri.Query)["per_page"] ?? "30");
            return Task.FromResult(Json(_releases.Skip((page - 1) * perPage).Take(perPage).ToArray()));
        }
        return Task.FromResult(new HttpResponseMessage(HttpStatusCode.NotFound));
    }

    private static HttpResponseMessage Json(object o) =>
        new(HttpStatusCode.OK) { Content = new StringContent(JsonSerializer.Serialize(o), Encoding.UTF8, "application/json") };

    // -- a realistic release -----------------------------------------------------------------------------

    public static List<FakePack> StandardPacks(string tweak = "", string? webHash = null, string? coreHash = null) => new()
    {
        new FakePack { Id = "core", Title = "Quick Notes", InstallTo = "app", Mode = "folder", InputsHash = coreHash ?? "core1",
            Files = { ["QuickNotes.exe"] = "exe" + tweak, ["_internal/lib.bin"] = "lib" } },
        new FakePack { Id = "equations", InstallTo = "resources/native", Mode = "files", InputsHash = "eq1",
            Files = { ["quick_notes_ratex_bridge.dll"] = "dll" } },
        new FakePack { Id = "host", InstallTo = "resources/native", Mode = "files", Required = false, Group = "editors", InputsHash = "host1",
            Files = { ["QuickNotes.WebHost.exe"] = "host" } },
        new FakePack { Id = "web", InstallTo = "resources/web", Mode = "folder", Required = false, Group = "editors", InputsHash = webHash ?? "web1",
            Files = { ["index.html"] = "<html>" + tweak, ["assets/x.js"] = "js" } },
        new FakePack { Id = "updater", InstallTo = "updater", Mode = "files", InputsHash = "upd1",
            Files = { ["QuickNotesUpdater.exe"] = "upd", ["updater.config.json"] = "{\"repository\":\"https://github.com/o/r\"}" } },
    };
}
