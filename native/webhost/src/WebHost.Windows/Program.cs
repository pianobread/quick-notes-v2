using System.Reflection;
using QuickNotes.WebHost;
using QuickNotes.WebHost.Windows;

// Usage: QuickNotes.WebHost.exe --web-root <folder with index.html> [--user-data <folder>] [--debug]
// Talks newline-delimited JSON on stdin/stdout. Diagnostics go to stderr only.
// When stdin closes (the main app exited or crashed) every window is closed and we exit.

internal static class Program
{
    static string? Arg(string[] args, string name)
    {
        var i = Array.IndexOf(args, name);
        return i >= 0 && i + 1 < args.Length ? args[i + 1] : null;
    }

    [STAThread]
    static int Main(string[] args)
    {
        var webRoot = Arg(args, "--web-root");
        if (webRoot == null || !Directory.Exists(webRoot))
        {
            Console.Error.WriteLine("--web-root <folder> is required and must exist");
            return 2;
        }
        var userData = Arg(args, "--user-data")
            ?? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "QuickNotes", "webview2");
        var debug = args.Contains("--debug");

        Application.SetHighDpiMode(HighDpiMode.PerMonitorV2);
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Application.ThreadException += (_, e) => Console.Error.WriteLine("ui exception: " + e.Exception);

        // A control that only exists to hop onto the UI thread.
        var ui = new Control();
        ui.CreateControl();
        _ = ui.Handle;

        var transport = new LineTransport(Console.OpenStandardInput(), Console.OpenStandardOutput());
        var version = Assembly.GetExecutingAssembly().GetName().Version?.ToString(3) ?? "0";
        var controller = new HostController(new WindowsFactory(webRoot, userData, debug), transport.Send, version);

        var reader = new Thread(() => transport.RunReadLoop(
            cmd => ui.BeginInvoke(() => controller.HandleCommand(cmd)),
            bad => Console.Error.WriteLine("bad line: " + bad),
            () =>
            {
                if (ui.IsHandleCreated && !ui.IsDisposed)
                    ui.BeginInvoke(() => { controller.ShutdownAll(); Application.ExitThread(); });
            }))
        { IsBackground = true, Name = "stdin" };

        controller.Start();
        reader.Start();

        // A shutdown command ends the loop too.
        var watch = new System.Windows.Forms.Timer { Interval = 250 };
        watch.Tick += (_, _) => { if (controller.IsShutDown && controller.OpenSessionCount == 0) Application.ExitThread(); };
        watch.Start();

        Application.Run();
        return 0;
    }
}

