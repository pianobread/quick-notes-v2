using System.Diagnostics;
using System.Windows;
using System.Windows.Controls;
using Microsoft.Win32;
using QuickNotes.Setup.Ui;
using QuickNotes.Setup.Windows;

namespace QuickNotes.Setup.Installer;

/// <summary>
/// The wizard. All decisions live in Setup.Core (<see cref="CatalogLoader"/>, <see cref="UpdatePlanner"/>,
/// <see cref="SetupFlows"/>); this file only moves values between those and the controls.
/// </summary>
public partial class MainWindow : Window
{
    private enum Page { Welcome, Options, Progress, Done }

    private readonly IPlatform _platform = new WindowsPlatform();
    private readonly ManifestVerifier _verifier = ManifestVerifier.FromEmbeddedKey();
    private SetupConfig? _cfg;
    private GitHubClient? _gh;
    private IReadOnlyList<BranchChoice> _choices = Array.Empty<BranchChoice>();
    private ReleaseInfo? _release;
    private Manifest? _manifest;
    private Page _page = Page.Welcome;
    private bool _retry;
    private int _manifestRequest;
    private CancellationTokenSource? _cts;
    private string? _launchExe;

    public MainWindow()
    {
        InitializeComponent();
        Loaded += async (_, _) => await StartAsync();
        Closing += (_, _) => _cts?.Cancel();
        _verifier.Warning += _ => { /* unsigned builds are allowed until a key is built in; setup/README.md explains */ };
    }

    // -- page 1: find versions ------------------------------------------------------------------------------

    private async Task StartAsync()
    {
        try
        {
            _cfg ??= SetupConfig.LoadFor("installer.config.json", typeof(App).Assembly);
            _gh ??= new GitHubClient(GitHubClient.CreateHttpClient(), _cfg);
        }
        catch (SetupException e)
        {
            ShowError(e, canRetry: false);
            return;
        }
        // A typed token wins, then the environment (read by GitHubClient), then the one remembered in Credential Manager.
        var typed = TokenBox.Password.Trim();
        if (typed.Length > 0) _gh.Token = typed;
        else _gh.Token ??= _platform.LoadToken();
        FolderBox.Text = _platform.DefaultInstallDir;
        SubtitleText.Text = _cfg.Repo.FullName;
        RepoText.Text = "Repository: " + _cfg.Repo.WebUrl;
        ErrorBlock.Visibility = TokenPanel.Visibility = Visibility.Collapsed;
        StatusText.Text = "Looking for versions…";
        NextButton.IsEnabled = false;
        _retry = false;
        NextButton.Content = "Next";
        try
        {
            _choices = await CatalogLoader.LoadAsync(_gh, _cfg, null);
        }
        catch (Exception e) when (e is SetupException or OperationCanceledException)
        {
            ShowError(e, canRetry: true);
            return;
        }
        if (typed.Length > 0 && RememberBox.IsChecked == true) _platform.SaveToken(typed);   // only once GitHub accepted it
        var pick = VersionCatalog.Pick(_choices, null, _cfg.DefaultBranch);
        BranchBox.ItemsSource = _choices;
        AdvancedExpander.IsEnabled = _choices.Count > 0;
        BranchBox.SelectedItem = pick;   // fires SelectionChanged, which fills the versions and reads the newest build
        if (pick?.Newest is null)
        {
            StatusText.Text = "No Quick Notes build has been published yet on this repository.";
            SummaryText.Text = "";
        }
    }

    private void ShowError(Exception e, bool canRetry)
    {
        StatusText.Text = "";
        ErrorBlock.Text = Ui.ErrorText.For(e);
        ErrorBlock.Visibility = Visibility.Visible;
        TokenPanel.Visibility = Ui.ErrorText.TokenMayHelp(e) ? Visibility.Visible : Visibility.Collapsed;
        _retry = canRetry;
        NextButton.Content = canRetry ? "Try again" : "Next";
        NextButton.IsEnabled = canRetry;
    }

    private void BranchBox_SelectionChanged(object sender, SelectionChangedEventArgs e)
    {
        if (BranchBox.SelectedItem is not BranchChoice branch) return;
        var newest = branch.Newest;
        VersionBox.ItemsSource = branch.Builds.Select(b => new BuildItem(b, false, b == newest)).ToList();
        VersionBox.SelectedIndex = branch.Builds.Count > 0 ? 0 : -1;
        if (branch.Builds.Count == 0)
        {
            _release = null;
            _manifest = null;
            NextButton.IsEnabled = false;
            StatusText.Text = $"No builds have been published on \"{branch.Name}\" yet.";
        }
    }

    private async void VersionBox_SelectionChanged(object sender, SelectionChangedEventArgs e)
    {
        if (VersionBox.SelectedItem is not BuildItem item || _gh is null) return;
        var request = ++_manifestRequest;
        NextButton.IsEnabled = false;
        _manifest = null;
        StatusText.Text = $"Reading build {item.Release.Build}…";
        ErrorBlock.Visibility = Visibility.Collapsed;
        try
        {
            var (manifest, _) = await _gh.GetManifestAsync(item.Release, _verifier);
            if (request != _manifestRequest) return;   // another version was picked meanwhile
            _release = item.Release;
            _manifest = manifest;
            var total = manifest.Packs.Where(p => p.Required || (p.Group is not null && manifest.Groups[p.Group].Default)).Sum(p => p.Size);
            StatusText.Text = "";
            SummaryText.Text = $"Quick Notes — {manifest.Label}\nDownload about {InstallEngine.Format(total)}. The files come from {_cfg!.Repo.WebUrl}.";
            NextButton.IsEnabled = true;
        }
        catch (Exception ex) when (ex is SetupException or OperationCanceledException)
        {
            if (request == _manifestRequest) ShowError(ex, canRetry: true);
        }
    }

    // -- page 2: options ----------------------------------------------------------------------------------------

    private void BuildOptions()
    {
        PackList.Children.Clear();
        var m = _manifest!;
        foreach (var group in m.Packs.Where(p => !p.Required).GroupBy(p => p.Group ?? "pack:" + p.Id))
        {
            var packs = group.ToList();
            var title = packs[0].Group is { } g ? m.Groups[g].Title : packs[0].Title;
            var isDefault = packs[0].Group is { } gg && m.Groups[gg].Default;
            var box = new CheckBox
            {
                Content = $"{title}  ({InstallEngine.Format(packs.Sum(p => p.Size))})",
                IsChecked = isDefault,
                Tag = packs.Select(p => p.Id).ToArray(),
            };
            box.Checked += (_, _) => UpdateSize();
            box.Unchecked += (_, _) => UpdateSize();
            PackList.Children.Add(box);
        }
        if (PackList.Children.Count == 0)
            PackList.Children.Add(new TextBlock { Text = "Everything is included.", Style = (Style)FindResource("Muted") });
        UpdateSize();
    }

    private HashSet<string> ChosenOptionalPacks() =>
        PackList.Children.OfType<CheckBox>().Where(c => c.IsChecked == true).SelectMany(c => (string[])c.Tag).ToHashSet();

    private void UpdateSize()
    {
        if (_manifest is null) return;
        var plan = UpdatePlanner.Plan(_manifest, null, UpdatePlanner.Selection(_manifest, null, ChosenOptionalPacks()));
        var disk = plan.Work.Sum(i => i.Pack.InstalledSize);
        var existing = Directory.Exists(FolderBox.Text) && InstallStateStore.Load(FolderBox.Text) is not null
            ? "\nQuick Notes is already installed in this folder; it will be updated." : "";
        SizeText.Text = $"Download {InstallEngine.Format(plan.DownloadBytes)}, needs about {InstallEngine.Format(disk)} on disk.{existing}";
    }

    private void FolderBox_TextChanged(object sender, TextChangedEventArgs e)
    {
        OptionsError.Text = "";
        if (_page == Page.Options) UpdateSize();
    }

    private void Browse_Click(object sender, RoutedEventArgs e)
    {
        var dialog = new OpenFolderDialog { Title = "Choose the install folder" };
        if (Directory.Exists(FolderBox.Text)) dialog.InitialDirectory = FolderBox.Text;
        if (dialog.ShowDialog(this) == true) FolderBox.Text = dialog.FolderName;
    }

    // -- navigation ------------------------------------------------------------------------------------------------

    private void Show(Page page)
    {
        _page = page;
        WelcomePage.Visibility = page == Page.Welcome ? Visibility.Visible : Visibility.Collapsed;
        OptionsPage.Visibility = page == Page.Options ? Visibility.Visible : Visibility.Collapsed;
        ProgressPage.Visibility = page == Page.Progress ? Visibility.Visible : Visibility.Collapsed;
        DonePage.Visibility = page == Page.Done ? Visibility.Visible : Visibility.Collapsed;
        BackButton.Visibility = page == Page.Options ? Visibility.Visible : Visibility.Collapsed;
        CancelButton.Visibility = page == Page.Done ? Visibility.Collapsed : Visibility.Visible;
        NextButton.Content = page switch { Page.Options => "Install", Page.Done => "Finish", _ => "Next" };
        NextButton.IsEnabled = page != Page.Progress;
        BackButton.IsEnabled = page == Page.Options;
        TitleText.Text = page switch
        {
            Page.Options => "Choose what to install",
            Page.Progress => "Installing…",
            Page.Done => "Quick Notes setup",
            _ => "Install Quick Notes",
        };
    }

    private async void Next_Click(object sender, RoutedEventArgs e)
    {
        if (_retry)
        {
            await StartAsync();
            return;
        }
        switch (_page)
        {
            case Page.Welcome:
                if (_manifest is null) return;
                BuildOptions();
                Show(Page.Options);
                break;
            case Page.Options:
                await InstallAsync();
                break;
            case Page.Done:
                if (LaunchBox.IsChecked == true && LaunchBox.Visibility == Visibility.Visible && _launchExe is not null)
                {
                    try { Process.Start(new ProcessStartInfo(_launchExe) { UseShellExecute = true, WorkingDirectory = Path.GetDirectoryName(_launchExe)! }); }
                    catch (Exception ex) when (ex is System.ComponentModel.Win32Exception or InvalidOperationException) { }
                }
                Close();
                break;
        }
    }

    private void Back_Click(object sender, RoutedEventArgs e) => Show(Page.Welcome);

    private void Cancel_Click(object sender, RoutedEventArgs e)
    {
        if (_page == Page.Progress) { _cts?.Cancel(); CancelButton.IsEnabled = false; }
        else Close();
    }

    // -- install ----------------------------------------------------------------------------------------------------

    private async Task InstallAsync()
    {
        var folder = FolderBox.Text.Trim();
        try { SetupFlows.CheckInstallDir(folder); }
        catch (SetupException ex) { OptionsError.Text = ex.Message; return; }

        Show(Page.Progress);
        CancelButton.IsEnabled = true;
        ProgressText.Text = "Starting…";
        Bar.IsIndeterminate = true;
        _cts = new CancellationTokenSource();
        var progress = new Progress<SetupProgress>(p =>
        {
            ProgressText.Text = p.Message;
            Bar.IsIndeterminate = p.Fraction < 0;
            if (p.Fraction >= 0) Bar.Value = p.Fraction;
        });
        var request = new InstallRequest
        {
            InstallDir = folder, Release = _release!, Manifest = _manifest!, Selected = ChosenOptionalPacks(),
            DesktopShortcut = DesktopBox.IsChecked == true, StartMenuShortcut = StartMenuBox.IsChecked == true,
        };

        Exception? failure = null;
        while (true)
        {
            try
            {
                await SetupFlows.InstallAsync(_gh!, _platform, request, progress, _cts.Token);
                break;
            }
            catch (SetupException ex) when (ex.Kind == ErrorKind.AppRunning &&
                MessageBox.Show(this, ex.Message, "Quick Notes is running", MessageBoxButton.OKCancel, MessageBoxImage.Information) == MessageBoxResult.OK)
            {
                continue;   // the person closed it (or not); try again
            }
            catch (Exception ex) when (ex is SetupException or OperationCanceledException or IOException or UnauthorizedAccessException)
            {
                failure = ex;
                break;
            }
        }

        Show(Page.Done);
        if (failure is null)
        {
            TitleText.Text = "Quick Notes is installed";
            DoneText.Text = $"Installed {_manifest!.Label} in {folder}.";
            DoneError.Text = "";
            _launchExe = Path.Combine(folder, "app", "QuickNotes.exe");
            LaunchBox.Visibility = Visibility.Visible;
        }
        else
        {
            TitleText.Text = failure is OperationCanceledException ? "Setup was cancelled" : "Setup did not finish";
            DoneText.Text = "Nothing that was already working has been changed.";
            DoneError.Text = Ui.ErrorText.For(failure);
            LaunchBox.Visibility = Visibility.Collapsed;
        }
        NextButton.Content = "Finish";
    }
}
