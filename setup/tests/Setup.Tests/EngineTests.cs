using System.Net;

namespace QuickNotes.Setup.Tests;

public sealed class GitHubClientTests
{
    [Test]
    public async Task Lists_only_managed_published_releases()
    {
        var gh = new FakeGitHub();
        gh.Publish("main", 1, FakeGitHub.StandardPacks());
        gh.Publish("ui", 2, FakeGitHub.StandardPacks());
        gh.AddUnmanagedRelease("prebuilt-main");
        var list = await gh.Client().ListBuildsAsync();
        Check.Sequence(new[] { "build-main-1", "build-ui-2" }, list.Select(r => r.Tag));
        Check.Equal("ui", list[1].Branch);
        Check.True(list[0].Asset("manifest.json") is not null && list[0].Asset("core-1.zip") is not null);
    }

    [Test]
    public async Task Follows_pagination()
    {
        var gh = new FakeGitHub();
        for (var i = 1; i <= 130; i++) gh.Publish("main", i, FakeGitHub.StandardPacks().Take(1));
        Check.Equal(130, (await gh.Client().ListBuildsAsync()).Count);
        Check.Equal(2, gh.Requests.Count(r => r.Contains("/releases?")));
    }

    [Test]
    public async Task Anonymous_downloads_use_the_public_url_and_a_token_uses_the_api_url()
    {
        var gh = new FakeGitHub();
        var (rel, _) = gh.Publish("main", 1, FakeGitHub.StandardPacks());
        using var t = new TempDir();
        await gh.Client().DownloadAssetAsync(rel.Asset("core-1.zip")!, t.Combine("a.zip"), null);
        Check.True(gh.Requests.Last().StartsWith("https://github.com/o/r/releases/download/"), gh.Requests.Last());
        Check.True(gh.AuthHeaders.Last().EndsWith("(none)"));
        await gh.Client("secret").DownloadAssetAsync(rel.Asset("core-1.zip")!, t.Combine("b.zip"), null);
        Check.True(gh.Requests.Last().StartsWith("https://api.github.com/repos/o/r/releases/assets/"), gh.Requests.Last());
        Check.True(gh.AuthHeaders.Last().EndsWith("Bearer secret"));
        Check.True(File.ReadAllBytes(t.Combine("a.zip")).SequenceEqual(File.ReadAllBytes(t.Combine("b.zip"))));
        Check.True(!File.Exists(t.Combine("a.zip.part")), "no leftover .part");
    }

    [Test]
    public async Task Never_sends_the_token_to_a_non_api_host()
    {
        var gh = new FakeGitHub();
        var (rel, _) = gh.Publish("main", 1, FakeGitHub.StandardPacks().Take(1));
        rel.Asset("core-1.zip")!.ApiUrl = "";   // forces the browser URL
        using var t = new TempDir();
        await gh.Client("secret").DownloadAssetAsync(rel.Asset("core-1.zip")!, t.Combine("a.zip"), null);
        Check.True(gh.AuthHeaders.Last().EndsWith("(none)"), gh.AuthHeaders.Last());
    }

    [Test]
    public async Task Reports_progress_and_cleans_up_a_failed_download()
    {
        var gh = new FakeGitHub();
        var (rel, _) = gh.Publish("main", 1, FakeGitHub.StandardPacks().Take(1));
        using var t = new TempDir();
        long last = 0;
        await gh.Client().DownloadAssetAsync(rel.Asset("core-1.zip")!, t.Combine("a.zip"), new Progress<long>(b => last = b));
        await Task.Delay(50);
        Check.Equal(rel.Asset("core-1.zip")!.Size, last, "progress");

        gh.Override = _ => new HttpResponseMessage(HttpStatusCode.OK) { Content = new StreamContent(new ThrowingStream()) };
        await Check.ThrowsAsync(ErrorKind.Network, () => gh.Client().DownloadAssetAsync(rel.Asset("core-1.zip")!, t.Combine("c.zip"), null));
        Check.True(!File.Exists(t.Combine("c.zip")) && !File.Exists(t.Combine("c.zip.part")));
    }

    private sealed class ThrowingStream : Stream
    {
        public override bool CanRead => true; public override bool CanSeek => false; public override bool CanWrite => false;
        public override long Length => throw new NotSupportedException();
        public override long Position { get => 0; set => throw new NotSupportedException(); }
        public override void Flush() { }
        public override int Read(byte[] buffer, int offset, int count) => throw new HttpRequestException("reset");
        public override long Seek(long o, SeekOrigin s) => throw new NotSupportedException();
        public override void SetLength(long v) => throw new NotSupportedException();
        public override void Write(byte[] b, int o, int c) => throw new NotSupportedException();
    }

    [Test]
    public async Task Maps_http_failures_to_messages_a_person_can_act_on()
    {
        var gh = new FakeGitHub();
        gh.Override = _ => new HttpResponseMessage(HttpStatusCode.NotFound);
        await Check.ThrowsAsync(ErrorKind.NotFound, () => gh.Client().ListBuildsAsync(), "private");
        gh.Override = _ => new HttpResponseMessage(HttpStatusCode.Unauthorized);
        await Check.ThrowsAsync(ErrorKind.Auth, () => gh.Client("x").ListBuildsAsync(), "token");
        gh.Override = _ =>
        {
            var r = new HttpResponseMessage(HttpStatusCode.Forbidden);
            r.Headers.Add("x-ratelimit-remaining", "0");
            r.Headers.Add("x-ratelimit-reset", "1893456000");
            return r;
        };
        await Check.ThrowsAsync(ErrorKind.RateLimit, () => gh.Client().ListBuildsAsync(), "QUICKNOTES_GITHUB_TOKEN");
        gh.Override = _ => new HttpResponseMessage(HttpStatusCode.InternalServerError);
        await Check.ThrowsAsync(ErrorKind.Network, () => gh.Client().ListBuildsAsync(), "500");
        gh.Override = _ => throw new HttpRequestException("offline");
        await Check.ThrowsAsync(ErrorKind.Network, () => gh.Client().ListBuildsAsync(), "internet");
    }

    [Test]
    public async Task Manifest_must_agree_with_its_release_and_pass_the_signature_check()
    {
        var gh = new FakeGitHub();
        var (rel, _) = gh.Publish("main", 5, FakeGitHub.StandardPacks());
        var (m, raw) = await gh.Client().GetManifestAsync(rel, new ManifestVerifier(null));
        Check.Equal(5, m.Build);
        Check.True(raw.Length > 0);

        rel.Build = 6;   // the release claims another build than its manifest
        await Check.ThrowsAsync(ErrorKind.BadData, () => gh.Client().GetManifestAsync(rel, new ManifestVerifier(null)), "build 6");
        rel.Build = 5;
        var keyed = new ManifestVerifier(File.ReadAllText(Path.Combine(AppContext.BaseDirectory, "Fixtures", "signing.pub.pem")));
        await Check.ThrowsAsync(ErrorKind.Signature, () => gh.Client().GetManifestAsync(rel, keyed), "not signed");
    }
}

public sealed class EngineTests
{
    private static async Task<InstallState> Install(FakeGitHub gh, string dir, ReleaseInfo rel, Manifest m, params string[] extra)
    {
        var req = new InstallRequest { InstallDir = dir, Release = rel, Manifest = m, Selected = new HashSet<string>(extra), StartMenuShortcut = false };
        return await SetupFlows.InstallAsync(gh.Client(), new NullPlatform(), req, null, CancellationToken.None);
    }

    [Test]
    public async Task Fresh_install_lays_out_the_folders_the_app_expects_and_records_state()
    {
        using var t = new TempDir();
        var gh = new FakeGitHub();
        var (rel, m) = gh.Publish("main", 1, FakeGitHub.StandardPacks());
        var state = await Install(gh, t.Path, rel, m, "host", "web");

        Check.Equal("exe", File.ReadAllText(t.Combine("app", "QuickNotes.exe")));
        Check.Equal("lib", File.ReadAllText(t.Combine("app", "_internal", "lib.bin")));
        Check.Equal("dll", File.ReadAllText(t.Combine("resources", "native", "quick_notes_ratex_bridge.dll")));
        Check.Equal("host", File.ReadAllText(t.Combine("resources", "native", "QuickNotes.WebHost.exe")));
        Check.Equal("<html>", File.ReadAllText(t.Combine("resources", "web", "index.html")));
        Check.True(File.Exists(t.Combine("updater", "QuickNotesUpdater.exe")) && File.Exists(t.Combine("updater", "updater.config.json")));
        Check.Equal("main", state.Branch);
        Check.Equal(1, state.Build);
        Check.True(state.Packs["core"].Files.Contains("app/QuickNotes.exe") && state.Packs["equations"].Files.Contains("resources/native/quick_notes_ratex_bridge.dll"));
        Check.Equal("main", InstallStateStore.Load(t.Path)!.Branch);
        Check.True(!Directory.Exists(t.Combine(".staging")) && !Directory.Exists(t.Combine(".old")), "leftovers cleaned up");
    }

    [Test]
    public async Task Optional_packs_are_left_out_when_not_chosen()
    {
        using var t = new TempDir();
        var gh = new FakeGitHub();
        var (rel, m) = gh.Publish("main", 1, FakeGitHub.StandardPacks());
        await Install(gh, t.Path, rel, m);
        Check.True(!Directory.Exists(t.Combine("resources", "web")) && !File.Exists(t.Combine("resources", "native", "QuickNotes.WebHost.exe")));
        Check.Equal(0, gh.Downloads("web-1.zip") + gh.Downloads("host-1.zip"));
    }

    [Test]
    public async Task Update_downloads_only_the_changed_pack_and_keeps_the_others_untouched()
    {
        using var t = new TempDir();
        var gh = new FakeGitHub();
        var (r1, m1) = gh.Publish("main", 1, FakeGitHub.StandardPacks());
        await Install(gh, t.Path, r1, m1, "host", "web");
        var exeStamp = File.GetLastWriteTimeUtc(t.Combine("app", "QuickNotes.exe"));
        var (r2, m2) = gh.Publish("main", 2, FakeGitHub.StandardPacks(tweak: "v2", webHash: "web2"));
        gh.Requests.Clear();

        var state = await SetupFlows.UpdateAsync(gh.Client(), new NullPlatform(), t.Path, r2, m2, null, null, CancellationToken.None);
        Check.Sequence(new[] { "web-2.zip" }, gh.Requests.Where(r => r.EndsWith(".zip")).Select(r => r[(r.LastIndexOf('/') + 1)..]));
        Check.Equal("<html>v2", File.ReadAllText(t.Combine("resources", "web", "index.html")));
        Check.Equal("exe", File.ReadAllText(t.Combine("app", "QuickNotes.exe")));   // core's hash did not change, so it was not replaced
        Check.Equal(exeStamp, File.GetLastWriteTimeUtc(t.Combine("app", "QuickNotes.exe")));
        Check.Equal(2, state.Build);
        Check.Equal(2, state.Packs["web"].Build);
        Check.Equal(1, state.Packs["core"].Build);
    }

    [Test]
    public async Task Switching_to_another_branch_with_identical_sources_downloads_nothing()
    {
        using var t = new TempDir();
        var gh = new FakeGitHub();
        var (r1, m1) = gh.Publish("main", 1, FakeGitHub.StandardPacks());
        await Install(gh, t.Path, r1, m1);
        var (r2, m2) = gh.Publish("ui", 9, FakeGitHub.StandardPacks());
        gh.Requests.Clear();
        var state = await SetupFlows.UpdateAsync(gh.Client(), new NullPlatform(), t.Path, r2, m2, null, null, CancellationToken.None);
        Check.Equal(0, gh.Requests.Count(r => r.EndsWith(".zip")));
        Check.Equal("ui", state.Branch);
        Check.Equal(9, state.Build);
    }

    [Test]
    public async Task Update_can_add_an_optional_pack_and_removes_files_a_newer_build_dropped()
    {
        using var t = new TempDir();
        var gh = new FakeGitHub();
        var (r1, m1) = gh.Publish("main", 1, FakeGitHub.StandardPacks());
        await Install(gh, t.Path, r1, m1);
        var packs = FakeGitHub.StandardPacks();
        packs[1].Files.Clear(); packs[1].Files["quick_notes_ratex_bridge.dll"] = "dll2"; packs[1].Files["extra.dat"] = "x"; packs[1].InputsHash = "eq2";
        var (r2, m2) = gh.Publish("main", 2, packs);
        await SetupFlows.UpdateAsync(gh.Client(), new NullPlatform(), t.Path, r2, m2, new[] { "host" }, null, CancellationToken.None);
        Check.Equal("dll2", File.ReadAllText(t.Combine("resources", "native", "quick_notes_ratex_bridge.dll")));
        Check.True(File.Exists(t.Combine("resources", "native", "extra.dat")) && File.Exists(t.Combine("resources", "native", "QuickNotes.WebHost.exe")));

        packs[1].Files.Remove("extra.dat"); packs[1].InputsHash = "eq3";
        var (r3, m3) = gh.Publish("main", 3, packs);
        await SetupFlows.UpdateAsync(gh.Client(), new NullPlatform(), t.Path, r3, m3, null, null, CancellationToken.None);
        Check.True(!File.Exists(t.Combine("resources", "native", "extra.dat")), "stale file removed");
        Check.True(File.Exists(t.Combine("resources", "native", "QuickNotes.WebHost.exe")), "another pack's file in the same folder is left alone");
    }

    /// <summary>What a build that splits the old "core" looks like: the exe apart from the libraries it rarely changes.</summary>
    private static List<FakePack> SplitPacks(string exe = "exe", string runtimeHash = "rt1", string host = "host", string hostRuntimeHash = "hrt1")
    {
        var packs = FakeGitHub.StandardPacks();
        packs.RemoveAt(0);   // the monolithic core
        packs.Insert(0, new FakePack { Id = "app", Title = "Quick Notes", InstallTo = "app", Mode = "files", InputsHash = "app-" + exe,
            Files = { ["QuickNotes.exe"] = exe, ["_internal/build_info.json"] = "stamp-" + exe } });
        packs.Insert(1, new FakePack { Id = "runtime", Title = "Libraries", InstallTo = "app", Mode = "files", InputsHash = runtimeHash,
            Files = { ["_internal/lib.bin"] = "lib", ["_internal/Qt/q.dll"] = "qt-" + runtimeHash } });
        packs.First(p => p.Id == "host").Files["QuickNotes.WebHost.exe"] = host;
        packs.Add(new FakePack { Id = "host-runtime", InstallTo = "resources/native/webhost", Mode = "files", Required = false, Group = "editors",
            InputsHash = hostRuntimeHash, Files = { ["Microsoft.Web.WebView2.Core.dll"] = "wv2" } });
        return packs;
    }

    private const string WheelUrl = "https://files.pythonhosted.org/packages/x/typst-0.15.2-cp39-abi3-win_amd64.whl";

    private static FakePack Wheel(bool corrupt = false, string hash = "w1") => new()
    {
        Id = "typst", InstallTo = "app/site-packages", Mode = "files", InputsHash = hash, Upstream = WheelUrl, Corrupt = corrupt,
        Keep = new[] { "typst/__init__.py", "typst/_typst.pyd" },
        Files = { ["typst/__init__.py"] = "init", ["typst/_typst.pyd"] = "pyd", ["typst/huge-unused.dll"] = "unused", ["typst-0.15.2.dist-info/METADATA"] = "m" },
    };

    [Test]
    public async Task An_upstream_pack_is_downloaded_from_its_own_address_and_only_the_listed_files_are_installed()
    {
        using var t = new TempDir();
        var gh = new FakeGitHub();
        var packs = FakeGitHub.StandardPacks(); packs.Add(Wheel());
        var (r1, m1) = gh.Publish("main", 1, packs);
        var req = new InstallRequest { InstallDir = t.Path, Release = r1, Manifest = m1, Selected = new HashSet<string>(), StartMenuShortcut = false };
        await SetupFlows.InstallAsync(gh.Client("secret-token"), new NullPlatform(), req, null, CancellationToken.None);
        Check.Equal("init", File.ReadAllText(t.Combine("app", "site-packages", "typst", "__init__.py")));
        Check.Equal("pyd", File.ReadAllText(t.Combine("app", "site-packages", "typst", "_typst.pyd")));
        Check.True(!File.Exists(t.Combine("app", "site-packages", "typst", "huge-unused.dll")), "an unlisted file was installed");
        Check.True(!Directory.Exists(t.Combine("app", "site-packages", "typst-0.15.2.dist-info")), "metadata was installed");
        Check.Equal(1, gh.Requests.Count(r => r == WheelUrl));
        Check.True(gh.AuthHeaders.Single(h => h.StartsWith(WheelUrl)).EndsWith("(none)"), "the GitHub token was sent to another host");

        // a later build with an unchanged dependency downloads nothing from upstream
        var packs2 = FakeGitHub.StandardPacks(tweak: "2"); packs2.Add(Wheel());
        var (r2, m2) = gh.Publish("main", 2, packs2);
        gh.Requests.Clear();
        await SetupFlows.UpdateAsync(gh.Client(), new NullPlatform(), t.Path, r2, m2, null, null, CancellationToken.None);
        Check.Equal(0, gh.Requests.Count(r => r == WheelUrl));
    }

    [Test]
    public async Task An_upstream_download_that_does_not_match_the_signed_hash_installs_nothing()
    {
        using var t = new TempDir();
        var gh = new FakeGitHub();
        var packs = FakeGitHub.StandardPacks(); packs.Add(Wheel(corrupt: true));
        var (r1, m1) = gh.Publish("main", 1, packs);
        await Check.ThrowsAsync(ErrorKind.BadData, () => Install(gh, t.Path, r1, m1), "checksum");
        Check.True(!Directory.Exists(t.Combine("app", "site-packages")), "a file from a bad download was installed");
    }

    [Test]
    public async Task A_new_exe_downloads_only_the_small_app_pack_when_the_libraries_are_unchanged()
    {
        using var t = new TempDir();
        var gh = new FakeGitHub();
        var (r1, m1) = gh.Publish("main", 1, SplitPacks());
        await Install(gh, t.Path, r1, m1, "host", "web");
        var (r2, m2) = gh.Publish("main", 2, SplitPacks(exe: "exe2"));
        gh.Requests.Clear();
        await SetupFlows.UpdateAsync(gh.Client(), new NullPlatform(), t.Path, r2, m2, null, null, CancellationToken.None);
        Check.Sequence(new[] { "app-2.zip" }, gh.Requests.Where(r => r.EndsWith(".zip")).Select(r => r[(r.LastIndexOf('/') + 1)..]));
        Check.Equal("exe2", File.ReadAllText(t.Combine("app", "QuickNotes.exe")));
        Check.Equal("lib", File.ReadAllText(t.Combine("app", "_internal", "lib.bin")));
        Check.Equal(1, InstallStateStore.Load(t.Path)!.Packs["runtime"].Build);
    }

    [Test]
    public async Task An_install_made_with_the_single_core_pack_migrates_to_the_split_packs_without_leaving_junk()
    {
        using var t = new TempDir();
        var gh = new FakeGitHub();
        var (r1, m1) = gh.Publish("main", 1, FakeGitHub.StandardPacks());
        await Install(gh, t.Path, r1, m1, "host", "web");
        File.WriteAllText(t.Combine("app", "_internal", "dropped-by-new-build.dll"), "x");   // not in core's zip: not ours to touch
        var oldCore = InstallStateStore.Load(t.Path)!.Packs["core"].Files;
        Check.True(oldCore.Contains("app/_internal/lib.bin"));

        var (r2, m2) = gh.Publish("main", 2, SplitPacks());
        await SetupFlows.UpdateAsync(gh.Client(), new NullPlatform(), t.Path, r2, m2, null, null, CancellationToken.None);

        var state = InstallStateStore.Load(t.Path)!;
        Check.True(!state.Packs.ContainsKey("core"), "core retired");
        Check.True(state.Packs.ContainsKey("app") && state.Packs.ContainsKey("runtime") && state.Packs.ContainsKey("host-runtime"));
        Check.Equal("exe", File.ReadAllText(t.Combine("app", "QuickNotes.exe")));
        Check.Equal("lib", File.ReadAllText(t.Combine("app", "_internal", "lib.bin")));
        Check.Equal("wv2", File.ReadAllText(t.Combine("resources", "native", "webhost", "Microsoft.Web.WebView2.Core.dll")));
        Check.True(File.Exists(t.Combine("app", "_internal", "dropped-by-new-build.dll")), "files the old pack never recorded are left alone");
        // the old single-file host is no longer shipped by the same pack layout, but its pack is unchanged here, so it stays
        Check.True(File.Exists(t.Combine("resources", "native", "QuickNotes.WebHost.exe")));
    }

    [Test]
    public async Task Retiring_a_pack_deletes_the_files_nothing_else_owns_and_rolls_back_with_the_swap()
    {
        using var t = new TempDir();
        var gh = new FakeGitHub();
        var old = FakeGitHub.StandardPacks();
        old[0].Files["_internal/only-in-old.dll"] = "gone";
        var (r1, m1) = gh.Publish("main", 1, old);
        await Install(gh, t.Path, r1, m1);

        var (r2, m2) = gh.Publish("main", 2, SplitPacks());
        await SetupFlows.UpdateAsync(gh.Client(), new NullPlatform(), t.Path, r2, m2, null, null, CancellationToken.None);
        Check.True(!File.Exists(t.Combine("app", "_internal", "only-in-old.dll")), "a file no new pack ships is removed");

        // same migration, but the swap fails after the retire step ran: the old file must come back
        using var t2 = new TempDir();
        var (r3, m3) = gh.Publish("main", 3, old);
        await Install(gh, t2.Path, r3, m3);
        var broken = SplitPacks();
        broken.First(p => p.Id == "equations").Files.Clear();
        broken.First(p => p.Id == "equations").Files["blocked.dll"] = "n";
        broken.First(p => p.Id == "equations").InputsHash = "eq-new";
        Directory.CreateDirectory(t2.Combine("resources", "native", "blocked.dll", "blocker"));
        var (r4, m4) = gh.Publish("main", 4, broken);
        await Check.ThrowsAsync(ErrorKind.FilesInUse, () => SetupFlows.UpdateAsync(gh.Client(), new NullPlatform(), t2.Path, r4, m4, null, null, CancellationToken.None), "Nothing was changed");
        Check.Equal("gone", File.ReadAllText(t2.Combine("app", "_internal", "only-in-old.dll")));
        Check.True(InstallStateStore.Load(t2.Path)!.Packs.ContainsKey("core"), "state still describes the old install");
    }

    [Test]
    public async Task A_pack_added_to_a_group_the_user_already_has_comes_along_automatically()
    {
        using var t = new TempDir();
        var gh = new FakeGitHub();
        var (r1, m1) = gh.Publish("main", 1, FakeGitHub.StandardPacks());
        await Install(gh, t.Path, r1, m1, "host", "web");
        var (r2, m2) = gh.Publish("main", 2, SplitPacks());
        var sel = UpdatePlanner.Selection(m2, InstallStateStore.Load(t.Path));
        Check.True(sel.Contains("host-runtime"), "new member of the installed editors group");

        // and a user who never chose the editors does not get them pushed on them
        using var t2 = new TempDir();
        await Install(gh, t2.Path, r1, m1);
        Check.True(!UpdatePlanner.Selection(m2, InstallStateStore.Load(t2.Path)).Contains("host-runtime"));
    }

    [Test]
    public async Task User_edited_config_files_survive_an_update_of_their_pack()
    {
        using var t = new TempDir();
        var gh = new FakeGitHub();
        var (r1, m1) = gh.Publish("main", 1, FakeGitHub.StandardPacks());
        await Install(gh, t.Path, r1, m1);
        File.WriteAllText(t.Combine("updater", "updater.config.json"), "{\"repository\":\"https://github.com/me/fork\"}");
        var packs = FakeGitHub.StandardPacks();
        packs[4].Files["QuickNotesUpdater.exe"] = "upd2"; packs[4].InputsHash = "upd2";
        var (r2, m2) = gh.Publish("main", 2, packs);
        await SetupFlows.UpdateAsync(gh.Client(), new NullPlatform(), t.Path, r2, m2, null, null, CancellationToken.None);
        Check.Equal("upd2", File.ReadAllText(t.Combine("updater", "QuickNotesUpdater.exe")));
        Check.True(File.ReadAllText(t.Combine("updater", "updater.config.json")).Contains("me/fork"));
    }

    [Test]
    public async Task A_missing_file_is_repaired_even_though_nothing_changed()
    {
        using var t = new TempDir();
        var gh = new FakeGitHub();
        var (r1, m1) = gh.Publish("main", 1, FakeGitHub.StandardPacks());
        await Install(gh, t.Path, r1, m1);
        File.Delete(t.Combine("resources", "native", "quick_notes_ratex_bridge.dll"));
        gh.Requests.Clear();
        await SetupFlows.UpdateAsync(gh.Client(), new NullPlatform(), t.Path, r1, m1, null, null, CancellationToken.None);
        Check.Equal("dll", File.ReadAllText(t.Combine("resources", "native", "quick_notes_ratex_bridge.dll")));
        Check.Equal(1, gh.Downloads("equations-1.zip"));
    }

    [Test]
    public async Task A_corrupt_download_changes_nothing_on_disk()
    {
        using var t = new TempDir();
        var gh = new FakeGitHub();
        var (r1, m1) = gh.Publish("main", 1, FakeGitHub.StandardPacks());
        await Install(gh, t.Path, r1, m1, "web");
        var packs = FakeGitHub.StandardPacks(tweak: "v2", webHash: "web2");
        packs[0].InputsHash = "core2";
        packs[3].Corrupt = true;           // core is fine, web arrives with the wrong bytes
        var (r2, m2) = gh.Publish("main", 2, packs);
        await Check.ThrowsAsync(ErrorKind.BadData, () => SetupFlows.UpdateAsync(gh.Client(), new NullPlatform(), t.Path, r2, m2, null, null, CancellationToken.None), "checksum");
        Check.Equal("exe", File.ReadAllText(t.Combine("app", "QuickNotes.exe")));
        Check.Equal("<html>", File.ReadAllText(t.Combine("resources", "web", "index.html")));
        Check.Equal(1, InstallStateStore.Load(t.Path)!.Build);
        Check.True(!Directory.Exists(t.Combine(".staging")), "staging cleaned");
    }

    [Test]
    public async Task A_failure_in_the_middle_of_the_swap_restores_everything_already_swapped()
    {
        using var t = new TempDir();
        var gh = new FakeGitHub();
        var (r1, m1) = gh.Publish("main", 1, FakeGitHub.StandardPacks());
        await Install(gh, t.Path, r1, m1);
        // core and equations both change; a DIRECTORY sits where equations' new file must go, so that move fails after core was swapped
        var packs = FakeGitHub.StandardPacks(tweak: "v2");
        packs[0].InputsHash = "core2";
        packs[1].InputsHash = "eq2"; packs[1].Files.Clear(); packs[1].Files["new.dll"] = "n";
        Directory.CreateDirectory(t.Combine("resources", "native", "new.dll", "blocker"));
        var (r2, m2) = gh.Publish("main", 2, packs);
        var e = await Check.ThrowsAsync(ErrorKind.FilesInUse, () => SetupFlows.UpdateAsync(gh.Client(), new NullPlatform(), t.Path, r2, m2, null, null, CancellationToken.None), "Nothing was changed");
        Check.Equal("exe", File.ReadAllText(t.Combine("app", "QuickNotes.exe")), "core rolled back");
        Check.Equal("dll", File.ReadAllText(t.Combine("resources", "native", "quick_notes_ratex_bridge.dll")), "equations rolled back");
        Check.Equal(1, InstallStateStore.Load(t.Path)!.Build);
    }

    [Test]
    public async Task Prerequisites_are_installed_only_when_a_selected_pack_needs_them()
    {
        using var t = new TempDir();
        var gh = new FakeGitHub();
        var (rel, m) = gh.Publish("main", 1, FakeGitHub.StandardPacks());
        var platform = new NullPlatform();
        platform.Missing.Add("webview2");
        var req = new InstallRequest { InstallDir = t.Path, Release = rel, Manifest = m, Selected = new HashSet<string>() };
        await SetupFlows.InstallAsync(gh.Client(), platform, req, null, CancellationToken.None);
        Check.Equal(0, platform.Installed.Count);    // the host (the only pack that needs WebView2) was not chosen

        using var t2 = new TempDir();
        req = new InstallRequest { InstallDir = t2.Path, Release = rel, Manifest = m, Selected = new HashSet<string> { "host" } };
        await SetupFlows.InstallAsync(gh.Client(), platform, req, null, CancellationToken.None);
        Check.Sequence(new[] { "webview2" }, platform.Installed);
    }

    [Test]
    public async Task Install_folder_checks()
    {
        using var t = new TempDir();
        File.WriteAllText(t.Combine("someone-elses-file.txt"), "x");
        await Check.ThrowsAsync(ErrorKind.Config, () => SetupFlows.CheckInstallDir(t.Path), "not empty");
        await Check.ThrowsAsync(ErrorKind.Config, () => SetupFlows.CheckInstallDir("relative/dir"), "full folder path");
        await Check.ThrowsAsync(ErrorKind.Config, () => SetupFlows.CheckInstallDir(Path.GetPathRoot(t.Path)!), "root");
        SetupFlows.CheckInstallDir(t.Combine("new-subfolder"));
    }

    [Test]
    public async Task Update_without_an_install_says_so()
    {
        using var t = new TempDir();
        var gh = new FakeGitHub();
        var (rel, m) = gh.Publish("main", 1, FakeGitHub.StandardPacks());
        await Check.ThrowsAsync(ErrorKind.Config, () => SetupFlows.UpdateAsync(gh.Client(), new NullPlatform(), t.Path, rel, m, null, null, CancellationToken.None), "not installed");
    }

    [Test]
    public async Task Uninstall_removes_the_install_and_only_removes_user_data_when_asked()
    {
        using var t = new TempDir();
        var gh = new FakeGitHub();
        var (rel, m) = gh.Publish("main", 1, FakeGitHub.StandardPacks());
        var install = t.Combine("install");
        await Install(gh, install, rel, m);
        var data = new NullPlatform().UserDataDir;
        Directory.CreateDirectory(data); File.WriteAllText(Path.Combine(data, "note.db"), "n");
        try
        {
            Check.Equal(0, SetupFlows.Uninstall(new NullPlatform(), install, false).Count);
            Check.True(!Directory.Exists(install) && File.Exists(Path.Combine(data, "note.db")), "notes are kept by default");
            SetupFlows.Uninstall(new NullPlatform(), install, true);
            Check.True(!Directory.Exists(data));
        }
        finally { try { Directory.Delete(data, true); } catch (IOException) { } }
    }
}

public sealed class CatalogLoaderTests
{
    [Test]
    public async Task Loads_branches_with_the_default_first_and_newest_build_first()
    {
        var gh = new FakeGitHub();
        gh.Publish("main", 1, FakeGitHub.StandardPacks().Take(1));
        gh.Publish("main", 3, FakeGitHub.StandardPacks().Take(1));
        gh.Publish("ui", 2, FakeGitHub.StandardPacks().Take(1));
        var c = await CatalogLoader.LoadAsync(gh.Client(), gh.Config, null);
        Check.Sequence(new[] { "main", "ui" }, c.Select(b => b.Name));
        Check.Equal(3, c[0].Newest!.Build);
    }

    [Test]
    public async Task Still_works_when_the_branch_list_cannot_be_read()
    {
        var gh = new FakeGitHub();
        gh.Publish("gone", 1, FakeGitHub.StandardPacks().Take(1));
        gh.Override = r => r.RequestUri!.AbsolutePath.EndsWith("/branches")
            ? new System.Net.Http.HttpResponseMessage(System.Net.HttpStatusCode.InternalServerError) : null;
        var c = await CatalogLoader.LoadAsync(gh.Client(), gh.Config, null);
        Check.True(c.Any(b => b.Name == "gone"), "builds are kept when branches are unknown");
    }

    [Test]
    public async Task A_failure_to_list_releases_is_reported()
    {
        var gh = new FakeGitHub();
        gh.Override = _ => new System.Net.Http.HttpResponseMessage(System.Net.HttpStatusCode.NotFound);
        await Check.ThrowsAsync(ErrorKind.NotFound, () => CatalogLoader.LoadAsync(gh.Client(), gh.Config, null));
    }
}
