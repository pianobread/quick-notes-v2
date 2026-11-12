using System.Diagnostics;
using System.Windows;
using System.Windows.Controls;
using QuickNotes.Setup.Ui;
using QuickNotes.Setup.Windows;

namespace QuickNotes.Setup.Updater;

/// <summary>Pick a branch and a build of it, see what would change, apply it. Logic is in Setup.Core.</summary>
public partial class MainWindow : Window
{
    private readonly string _installDir;
    private readonly IPlatform _platform = new WindowsPlatform();
    private readonly ManifestVerifier _verifier = ManifestVerifier.FromEmbeddedKey();
    private SetupConfig? _cfg;
    private GitHubClient? _gh;
    private InstallState? _state;
    private IReadOnlyList<BranchChoice> _choices = Array.Empty<BranchChoice>();
    private ReleaseInfo? _release;
    private Manifest? _manifest;
    private UpdatePlan? _plan;
    private bool _retry;
    private bool _busy;
    private int _manifestRequest;
    private CancellationTokenSource? _cts;

    public MainWindow(string installDir)
    {
        _installDir = installDir;
        InitializeComponent();
        Loaded += async (_, _) => await StartAsync();
        Closing += (_, e) =>
        {
            if (_busy && MessageBox.Show(this, "An update is in progress. Cancel it?", "Quick Notes Updater",
                    MessageBoxButton.YesNo, MessageBoxImage.Question) != MessageBoxResult.Yes) { e.Cancel = true; return; }
            _cts?.Cancel();
        };
    }

    private async Task StartAsync()
    {
        ErrorBlock.Visibility = TokenPanel.Visibility = Visibility.Collapsed;
        ActionButton.Content = "Update";
        ActionButton.IsEnabled = false;
        PickerPanel.IsEnabled = false;
        _retry = false;
        try
        {
            _cfg ??= SetupConfig.LoadFor("updater.config.json", typeof(App).Assembly);
            _gh ??= new GitHubClient(GitHubClient.CreateHttpClient(), _cfg);
            _state = InstallStateStore.Load(_installDir);
            if (_state is null)
                throw new SetupException(ErrorKind.Config, $"Quick Notes is not installed in {_installDir}. Run QuickNotesSetup.exe to install it.");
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
        try { new InstallEngine(_gh, _installDir).CleanLeftovers(); } catch (IOException) { }

        InstalledText.Text = $"Installed: {_state.Label} (branch {_state.Branch}, build {_state.Build}) in {_installDir}";
        StatusText.Text = "Looking for versions…";
        try
        {
            _choices = await CatalogLoader.LoadAsync(_gh, _cfg, _state.Branch);
        }
        catch (Exception e) when (e is SetupException or OperationCanceledException)
        {
            ShowError(e, canRetry: true);
            return;
        }
        if (typed.Length > 0 && RememberBox.IsChecked == true) _platform.SaveToken(typed);   // only once GitHub accepted it
        StatusText.Text = "";
        PickerPanel.IsEnabled = true;
        BranchBox.ItemsSource = _choices;
        // The installed branch if it still has builds, else the configured default; its newest build is preselected.
        BranchBox.SelectedItem = VersionCatalog.Pick(_choices, _state.Branch, _cfg.DefaultBranch);
        if (BranchBox.SelectedItem is null) StatusText.Text = "No Quick Notes build has been published yet.";
    }

    private void ShowError(Exception e, bool canRetry)
    {
        StatusText.Text = "";
        ErrorBlock.Text = Ui.ErrorText.For(e);
        ErrorBlock.Visibility = Visibility.Visible;
        TokenPanel.Visibility = Ui.ErrorText.TokenMayHelp(e) ? Visibility.Visible : Visibility.Collapsed;
        _retry = canRetry;
        ActionButton.Content = canRetry ? "Try again" : "Update";
        ActionButton.IsEnabled = canRetry;
    }

    private void BranchBox_SelectionChanged(object sender, SelectionChangedEventArgs e)
    {
        if (BranchBox.SelectedItem is not BranchChoice branch) return;
        var newest = branch.Newest;
        VersionBox.ItemsSource = branch.Builds
            .Select(b => new BuildItem(b, _state is not null && b.Branch == _state.Branch && b.Build == _state.Build, b == newest)).ToList();
        VersionBox.SelectedIndex = branch.Builds.Count > 0 ? 0 : -1;   // newest first
        if (branch.Builds.Count == 0)
        {
            _release = null; _manifest = null; _plan = null;
            ActionButton.IsEnabled = false;
            PlanText.Text = $"No builds have been published on \"{branch.Name}\" yet.";
            OptionalPanel.Children.Clear();
        }
    }

    private async void VersionBox_SelectionChanged(object sender, SelectionChangedEventArgs e)
    {
        if (VersionBox.SelectedItem is not BuildItem item || _gh is null) return;
        var request = ++_manifestRequest;
        ActionButton.IsEnabled = false;
        PlanText.Text = $"Reading build {item.Release.Build}…";
        ErrorBlock.Visibility = Visibility.Collapsed;
        try
        {
            var (manifest, _) = await _gh.GetManifestAsync(item.Release, _verifier);
            if (request != _manifestRequest) return;
            _release = item.Release;
            _manifest = manifest;
            BuildOptional();
            ShowPlan();
        }
        catch (Exception ex) when (ex is SetupException or OperationCanceledException)
        {
            if (request == _manifestRequest) ShowError(ex, canRetry: true);
        }
    }

    /// <summary>One checkbox per optional group that is not installed yet ("Also install: Editors").</summary>
    private void BuildOptional()
    {
        OptionalPanel.Children.Clear();
        foreach (var group in _manifest!.Packs.Where(p => !p.Required && p.Group is not null)
                     .Where(p => !_state!.Packs.ContainsKey(p.Id)).GroupBy(p => p.Group!))
        {
            var box = new CheckBox
            {
                Content = $"Also install: {_manifest.Groups[group.Key].Title}  ({InstallEngine.Format(group.Sum(p => p.Size))})",
                Tag = group.Select(p => p.Id).ToArray(),
            };
            box.Checked += (_, _) => ShowPlan();
            box.Unchecked += (_, _) => ShowPlan();
            OptionalPanel.Children.Add(box);
        }
    }

    private IEnumerable<string> ExtraPacks() =>
        OptionalPanel.Children.OfType<CheckBox>().Where(c => c.IsChecked == true).SelectMany(c => (string[])c.Tag);

    private void ShowPlan()
    {
        if (_manifest is null || _state is null || _release is null) return;
        var selected = UpdatePlanner.Selection(_manifest, _state, ExtraPacks());
        _plan = UpdatePlanner.Plan(_manifest, _state, selected, p => InstallStateStore.FilesPresent(_installDir, p));
        var sameBranch = string.Equals(_release.Branch, _state.Branch, StringComparison.Ordinal);
        if (_plan.IsEmpty)
        {
            PlanText.Text = "Nothing to download: this version is already installed.";
            ActionButton.Content = "Up to date";
            ActionButton.IsEnabled = false;
            return;
        }
        var lines = _plan.Work.Select(i => $"•  {i.Pack.Title}: {i.Reason} ({InstallEngine.Format(i.Pack.Size)})");
        PlanText.Text = $"This will download {InstallEngine.Format(_plan.DownloadBytes)}:\n" + string.Join("\n", lines);
        ActionButton.Content = !sameBranch ? $"Switch to {_release.Branch}"
            : _release.Build < _state.Build ? "Go back to this build" : "Update";
        ActionButton.IsEnabled = !_busy;
    }

    private async void Action_Click(object sender, RoutedEventArgs e)
    {
        if (_retry) { await StartAsync(); return; }
        if (ResultText.Visibility == Visibility.Visible && LaunchBox.Visibility == Visibility.Visible && ActionButton.Content as string == "Done")
        {
            Launch();
            Close();
            return;
        }
        if (_manifest is null || _release is null) return;

        _busy = true;
        PickerPanel.IsEnabled = false;
        ActionButton.IsEnabled = false;
        ResultText.Visibility = LaunchBox.Visibility = Visibility.Collapsed;
        ProgressPanel.Visibility = Visibility.Visible;
        Bar.IsIndeterminate = true;
        _cts = new CancellationTokenSource();
        var progress = new Progress<SetupProgress>(p =>
        {
            ProgressText.Text = p.Message;
            Bar.IsIndeterminate = p.Fraction < 0;
            if (p.Fraction >= 0) Bar.Value = p.Fraction;
        });

        Exception? failure = null;
        while (true)
        {
            try
            {
                _state = await SetupFlows.UpdateAsync(_gh!, _platform, _installDir, _release, _manifest, ExtraPacks().ToList(), progress, _cts.Token);
                break;
            }
            catch (SetupException ex) when (ex.Kind == ErrorKind.AppRunning &&
                MessageBox.Show(this, ex.Message, "Quick Notes is running", MessageBoxButton.OKCancel, MessageBoxImage.Information) == MessageBoxResult.OK)
            {
                continue;
            }
            catch (Exception ex) when (ex is SetupException or OperationCanceledException or IOException or UnauthorizedAccessException)
            {
                failure = ex;
                break;
            }
        }
        _busy = false;
        ProgressPanel.Visibility = Visibility.Collapsed;
        ResultText.Visibility = Visibility.Visible;
        if (failure is null)
        {
            ResultText.Text = $"Now running {_state!.Label}.";
            ResultText.Style = (Style)FindResource(typeof(TextBlock));
            InstalledText.Text = $"Installed: {_state.Label} (branch {_state.Branch}, build {_state.Build}) in {_installDir}";
            LaunchBox.Visibility = Visibility.Visible;
            ActionButton.Content = "Done";
            ActionButton.IsEnabled = true;
        }
        else
        {
            ResultText.Text = Ui.ErrorText.For(failure) + "\nYour previous version is still in place.";
            ResultText.Style = (Style)FindResource("Error");
            PickerPanel.IsEnabled = true;
            ShowPlan();
        }
    }

    private void Launch()
    {
        if (LaunchBox.IsChecked != true) return;
        var exe = Path.Combine(_installDir, "app", "QuickNotes.exe");
        try { Process.Start(new ProcessStartInfo(exe) { UseShellExecute = true, WorkingDirectory = Path.GetDirectoryName(exe)! }); }
        catch (Exception ex) when (ex is System.ComponentModel.Win32Exception or InvalidOperationException) { }
    }

    private void Close_Click(object sender, RoutedEventArgs e) => Close();
}
