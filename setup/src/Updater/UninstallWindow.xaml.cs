using System.Diagnostics;
using System.Windows;
using QuickNotes.Setup.Ui;
using QuickNotes.Setup.Windows;

namespace QuickNotes.Setup.Updater;

public partial class UninstallWindow : Window
{
    private readonly string _installDir;
    private readonly IPlatform _platform = new WindowsPlatform();

    public UninstallWindow(string installDir)
    {
        _installDir = installDir;
        InitializeComponent();
        var state = InstallStateStore.Load(installDir);
        if (state is null)
        {
            InfoText.Text = $"Quick Notes is not installed in {installDir}, so there is nothing to remove.";
            UninstallButton.IsEnabled = false;
            DeleteNotesBox.Visibility = Visibility.Collapsed;
            return;
        }
        InfoText.Text = $"This removes {state.Label} from {installDir}, with its shortcuts. " +
                        $"Your notes in {_platform.UserDataDir} are kept unless you tick the box below.";
    }

    private async void Uninstall_Click(object sender, RoutedEventArgs e)
    {
        UninstallButton.IsEnabled = false;
        DeleteNotesBox.IsEnabled = false;
        ResultText.Text = "Closing Quick Notes…";
        try
        {
            await AppControl.CloseAsync(_installDir, TimeSpan.FromSeconds(30), CancellationToken.None);
            ResultText.Text = "Removing files…";
            var left = SetupFlows.Uninstall(_platform, _installDir, DeleteNotesBox.IsChecked == true);
            // This program's own exe is inside the folder and cannot delete itself: a detached command finishes the job
            // after we exit. Only done for a folder that held an install, never for anything else.
            if (left.Count > 0) FinishAfterExit(_installDir);
            ResultText.Text = "Quick Notes has been removed.";
            UninstallButton.Visibility = Visibility.Collapsed;
            CloseButton.Content = "Close";
        }
        catch (Exception ex) when (ex is SetupException or OperationCanceledException or IOException or UnauthorizedAccessException)
        {
            ResultText.Text = Ui.ErrorText.For(ex);
            UninstallButton.IsEnabled = true;
            DeleteNotesBox.IsEnabled = true;
        }
    }

    private static void FinishAfterExit(string dir)
    {
        var root = Path.GetPathRoot(dir);
        if (string.IsNullOrEmpty(dir) || string.Equals(Path.TrimEndingDirectorySeparator(dir), Path.TrimEndingDirectorySeparator(root ?? ""), StringComparison.OrdinalIgnoreCase)) return;
        Process.Start(new ProcessStartInfo("cmd.exe", $"/c ping -n 3 127.0.0.1 >nul & rmdir /s /q \"{dir}\"")
        { CreateNoWindow = true, UseShellExecute = false, WindowStyle = ProcessWindowStyle.Hidden });
    }

    private void Close_Click(object sender, RoutedEventArgs e) => Close();
}
