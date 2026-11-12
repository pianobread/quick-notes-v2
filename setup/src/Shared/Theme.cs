using System.Windows;
using System.Windows.Media;
using Microsoft.Win32;

namespace QuickNotes.Setup.Ui;

/// <summary>Sets the colour resources Theme.xaml refers to, light or dark like the rest of Windows.</summary>
public static class Theme
{
    public static bool SystemIsLight()
    {
        try
        {
            using var key = Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize");
            return key?.GetValue("AppsUseLightTheme") is not int i || i != 0;
        }
        catch (Exception e) when (e is System.Security.SecurityException or UnauthorizedAccessException) { return true; }
    }

    public static void Apply(Application app)
    {
        var light = SystemIsLight();
        void Set(string name, string hex) => app.Resources[name] = new SolidColorBrush((Color)ColorConverter.ConvertFromString(hex));
        Set("WindowBrush", light ? "#FFFAFAFA" : "#FF1E1E1E");
        Set("PanelBrush", light ? "#FFFFFFFF" : "#FF2B2B2B");
        Set("BorderBrush", light ? "#FFCFCFCF" : "#FF4A4A4A");
        Set("TextBrush", light ? "#FF1B1B1B" : "#FFF0F0F0");
        Set("MutedBrush", light ? "#FF5F5F5F" : "#FFA8A8A8");
        Set("AccentBrush", light ? "#FF2563EB" : "#FF3B82F6");
        Set("ErrorBrush", light ? "#FFB91C1C" : "#FFF87171");
    }
}
