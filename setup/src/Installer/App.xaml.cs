using System.Windows;
using QuickNotes.Setup.Ui;

namespace QuickNotes.Setup.Installer;

public partial class App : Application
{
    protected override void OnStartup(StartupEventArgs e)
    {
        Theme.Apply(this);
        base.OnStartup(e);
    }
}
