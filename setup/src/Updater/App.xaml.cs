using System.Windows;
using QuickNotes.Setup.Ui;

namespace QuickNotes.Setup.Updater;

/// <summary>
/// Command line: <c>--install-dir DIR</c> (default: the parent of the folder this exe is in, i.e. &lt;install&gt;\updater\ -> &lt;install&gt;),
/// <c>--uninstall</c> (what Apps &amp; features runs).
/// </summary>
public partial class App : Application
{
    protected override void OnStartup(StartupEventArgs e)
    {
        Theme.Apply(this);
        base.OnStartup(e);
        string? dir = null;
        var uninstall = false;
        for (var i = 0; i < e.Args.Length; i++)
        {
            if (e.Args[i] == "--uninstall") uninstall = true;
            else if (e.Args[i] == "--install-dir" && i + 1 < e.Args.Length) dir = e.Args[++i];
        }
        dir ??= Directory.GetParent(AppContext.BaseDirectory.TrimEnd('\\', '/'))?.FullName ?? AppContext.BaseDirectory;
        dir = Path.GetFullPath(dir);
        Window window = uninstall ? new Updater.UninstallWindow(dir) : new Updater.MainWindow(dir);
        MainWindow = window;
        window.Show();
    }
}
