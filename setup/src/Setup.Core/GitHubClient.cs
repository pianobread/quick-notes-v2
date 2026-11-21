using System.Net;
using System.Net.Http.Headers;
using System.Text.Json;

namespace QuickNotes.Setup;

/// <summary>
/// Reads releases, branches and files from one GitHub repository. Works anonymously for a public
/// repository; a private one needs a token (environment variable <c>QUICKNOTES_GITHUB_TOKEN</c> or
/// <c>GITHUB_TOKEN</c>, or one typed into the program, which keeps it in memory only).
/// </summary>
public sealed class GitHubClient
{
    public const string TokenEnvironmentVariable = "QUICKNOTES_GITHUB_TOKEN";

    private readonly HttpClient _http;
    private readonly string _api;
    public RepoRef Repo { get; }
    public string? Token { get; set; }

    public GitHubClient(HttpClient http, SetupConfig config, string? token = null)
    {
        _http = http;
        _api = config.ApiBaseUrl;
        Repo = config.Repo;
        Token = string.IsNullOrWhiteSpace(token) ? TokenFromEnvironment() : token;
    }

    public static string? TokenFromEnvironment()
    {
        foreach (var name in new[] { TokenEnvironmentVariable, "GITHUB_TOKEN" })
        {
            var v = Environment.GetEnvironmentVariable(name);
            if (!string.IsNullOrWhiteSpace(v)) return v.Trim();
        }
        return null;
    }

    public static HttpClient CreateHttpClient()
    {
        var http = new HttpClient(new SocketsHttpHandler { AutomaticDecompression = DecompressionMethods.All, AllowAutoRedirect = true })
        {
            Timeout = TimeSpan.FromMinutes(30),   // a whole pack download; reads are cancelled by the caller
        };
        return http;
    }

    private HttpRequestMessage Request(string url, string accept)
    {
        var req = new HttpRequestMessage(HttpMethod.Get, url);
        req.Headers.UserAgent.Add(new ProductInfoHeaderValue("QuickNotesSetup", "1"));
        req.Headers.Accept.ParseAdd(accept);
        req.Headers.TryAddWithoutValidation("X-GitHub-Api-Version", "2022-11-28");
        if (Token is not null && url.StartsWith(_api, StringComparison.OrdinalIgnoreCase))
            req.Headers.Authorization = new AuthenticationHeaderValue("Bearer", Token);
        return req;
    }

    private async Task<HttpResponseMessage> SendAsync(string url, string accept, CancellationToken ct)
    {
        HttpResponseMessage res;
        try
        {
            res = await _http.SendAsync(Request(url, accept), HttpCompletionOption.ResponseHeadersRead, ct).ConfigureAwait(false);
        }
        catch (HttpRequestException e)
        {
            throw new SetupException(ErrorKind.Network, "Could not reach GitHub. Check the internet connection and try again.", e);
        }
        catch (TaskCanceledException e) when (!ct.IsCancellationRequested)
        {
            throw new SetupException(ErrorKind.Network, "GitHub did not answer in time. Try again.", e);
        }
        if (res.IsSuccessStatusCode) return res;
        var status = res.StatusCode;
        var remaining = res.Headers.TryGetValues("x-ratelimit-remaining", out var r) ? r.FirstOrDefault() : null;
        var reset = res.Headers.TryGetValues("x-ratelimit-reset", out var rs) ? rs.FirstOrDefault() : null;
        res.Dispose();
        throw status switch
        {
            HttpStatusCode.Unauthorized => new SetupException(ErrorKind.Auth, "GitHub rejected the access token."),
            HttpStatusCode.Forbidden or (HttpStatusCode)429 when remaining == "0" => new SetupException(ErrorKind.RateLimit,
                "GitHub's limit for anonymous requests is used up" + ResetText(reset) +
                $". Set the {TokenEnvironmentVariable} environment variable to a GitHub token, or try again later."),
            HttpStatusCode.NotFound => new SetupException(ErrorKind.NotFound,
                $"GitHub has no {Repo.FullName} (or it is private). For a private repository set the " +
                $"{TokenEnvironmentVariable} environment variable to a token that can read it."),
            _ => new SetupException(ErrorKind.Network, $"GitHub answered {(int)status} {status}."),
        };
    }

    private static string ResetText(string? reset) =>
        long.TryParse(reset, out var secs)
            ? $" until {DateTimeOffset.FromUnixTimeSeconds(secs).ToLocalTime():HH:mm}"
            : "";

    private async Task<List<JsonElement>> PagesAsync(string path, CancellationToken ct)
    {
        var all = new List<JsonElement>();
        for (var page = 1; page <= 20; page++)
        {
            var sep = path.Contains('?') ? '&' : '?';
            using var res = await SendAsync($"{_api}{path}{sep}per_page=100&page={page}", "application/vnd.github+json", ct).ConfigureAwait(false);
            var text = await res.Content.ReadAsStringAsync(ct).ConfigureAwait(false);
            JsonDocument doc;
            try { doc = JsonDocument.Parse(text); }
            catch (JsonException e) { throw new SetupException(ErrorKind.BadData, "GitHub sent something that is not JSON.", e); }
            using (doc)
            {
                if (doc.RootElement.ValueKind != JsonValueKind.Array) break;
                var count = 0;
                foreach (var item in doc.RootElement.EnumerateArray()) { all.Add(item.Clone()); count++; }
                if (count < 100) break;
            }
        }
        return all;
    }

    public async Task<string> GetDefaultBranchAsync(CancellationToken ct = default)
    {
        using var res = await SendAsync($"{_api}/repos/{Repo.FullName}", "application/vnd.github+json", ct).ConfigureAwait(false);
        using var doc = JsonDocument.Parse(await res.Content.ReadAsStringAsync(ct).ConfigureAwait(false));
        return doc.RootElement.TryGetProperty("default_branch", out var b) ? b.GetString() ?? "main" : "main";
    }

    public async Task<IReadOnlyList<string>> ListBranchesAsync(CancellationToken ct = default)
    {
        var items = await PagesAsync($"/repos/{Repo.FullName}/branches", ct).ConfigureAwait(false);
        return items.Select(i => i.GetProperty("name").GetString()!).ToList();
    }

    /// <summary>Every release this program's pipeline published, newest build first within each branch.</summary>
    public async Task<IReadOnlyList<ReleaseInfo>> ListBuildsAsync(CancellationToken ct = default)
    {
        var items = await PagesAsync($"/repos/{Repo.FullName}/releases", ct).ConfigureAwait(false);
        return ParseReleases(items);
    }

    internal static IReadOnlyList<ReleaseInfo> ParseReleases(IEnumerable<JsonElement> items)
    {
        var list = new List<ReleaseInfo>();
        foreach (var item in items)
        {
            if (item.TryGetProperty("draft", out var d) && d.ValueKind == JsonValueKind.True) continue;
            var body = item.TryGetProperty("body", out var bd) && bd.ValueKind == JsonValueKind.String ? bd.GetString() : null;
            var marker = ReleaseMarker.Parse(body);
            if (marker is null) continue;
            var release = new ReleaseInfo
            {
                Tag = item.GetProperty("tag_name").GetString() ?? "",
                Branch = marker.Value.Branch,
                Build = marker.Value.Build,
                Commit = marker.Value.Commit,
                PublishedAt = item.TryGetProperty("published_at", out var p) && p.ValueKind == JsonValueKind.String &&
                              DateTimeOffset.TryParse(p.GetString(), out var when) ? when : null,
            };
            if (item.TryGetProperty("assets", out var assets) && assets.ValueKind == JsonValueKind.Array)
            {
                foreach (var a in assets.EnumerateArray())
                {
                    release.Assets.Add(new AssetInfo
                    {
                        Id = a.TryGetProperty("id", out var id) ? id.GetInt64() : 0,
                        Name = a.GetProperty("name").GetString() ?? "",
                        Size = a.TryGetProperty("size", out var sz) ? sz.GetInt64() : 0,
                        ApiUrl = a.TryGetProperty("url", out var u) ? u.GetString() ?? "" : "",
                        BrowserUrl = a.TryGetProperty("browser_download_url", out var bu) ? bu.GetString() ?? "" : "",
                    });
                }
            }
            if (release.Tag.Length > 0) list.Add(release);
        }
        return list;
    }

    /// <summary>Anonymous downloads use the public URL (no API quota); with a token the API URL is the only one that works for a private repository.</summary>
    private string DownloadUrl(AssetInfo asset) =>
        Token is not null && asset.ApiUrl.Length > 0 ? asset.ApiUrl
        : asset.BrowserUrl.Length > 0 ? asset.BrowserUrl
        : asset.ApiUrl;

    public async Task<byte[]> ReadAssetAsync(AssetInfo asset, CancellationToken ct = default)
    {
        using var res = await SendAsync(DownloadUrl(asset), "application/octet-stream", ct).ConfigureAwait(false);
        return await res.Content.ReadAsByteArrayAsync(ct).ConfigureAwait(false);
    }

    public Task DownloadAssetAsync(AssetInfo asset, string destination, IProgress<long>? bytes, CancellationToken ct = default) =>
        DownloadUrlAsync(DownloadUrl(asset), destination, bytes, ct);

    /// <summary>Downloads any address to a file. The token is only ever attached to requests to the GitHub API host (see <c>Request</c>).</summary>
    public async Task DownloadUrlAsync(string url, string destination, IProgress<long>? bytes, CancellationToken ct = default)
    {
        using var res = await SendAsync(url, "application/octet-stream", ct).ConfigureAwait(false);
        Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(destination))!);
        var part = destination + ".part";
        try
        {
            await using (var src = await res.Content.ReadAsStreamAsync(ct).ConfigureAwait(false))
            await using (var dst = new FileStream(part, FileMode.Create, FileAccess.Write, FileShare.None, 81920, useAsync: true))
            {
                var buffer = new byte[81920];
                long total = 0;
                int n;
                while ((n = await src.ReadAsync(buffer, ct).ConfigureAwait(false)) > 0)
                {
                    await dst.WriteAsync(buffer.AsMemory(0, n), ct).ConfigureAwait(false);
                    total += n;
                    bytes?.Report(total);
                }
            }
            File.Move(part, destination, overwrite: true);
        }
        catch (HttpRequestException e)
        {
            throw new SetupException(ErrorKind.Network, "The download was interrupted. Check the connection and try again.", e);
        }
        catch (IOException e) when (e.InnerException is System.Net.Sockets.SocketException)
        {
            throw new SetupException(ErrorKind.Network, "The download was interrupted. Check the connection and try again.", e);
        }
        finally
        {
            try { if (File.Exists(part)) File.Delete(part); } catch (IOException) { }
        }
    }

    public async Task<(Manifest Manifest, byte[] Raw)> GetManifestAsync(ReleaseInfo release, ManifestVerifier verifier, CancellationToken ct = default)
    {
        var asset = release.Asset("manifest.json")
            ?? throw new SetupException(ErrorKind.BadData, $"Release {release.Tag} has no manifest.json.");
        var raw = await ReadAssetAsync(asset, ct).ConfigureAwait(false);
        byte[]? sig = null;
        if (release.Asset("manifest.json.sig") is { } sigAsset)
            sig = await ReadAssetAsync(sigAsset, ct).ConfigureAwait(false);
        verifier.Verify(raw, sig, release.Tag);
        var manifest = Manifest.Parse(System.Text.Encoding.UTF8.GetString(raw));
        if (manifest.Build != release.Build || !string.Equals(manifest.Branch, release.Branch, StringComparison.Ordinal))
            throw new SetupException(ErrorKind.BadData,
                $"Release {release.Tag} says build {release.Build} on {release.Branch}, but its manifest says build {manifest.Build} on {manifest.Branch}.");
        return (manifest, raw);
    }
}
