using Microsoft.Web.WebView2.Core;

namespace QuickNotes.WebHost.Windows;

internal sealed class WindowsFactory : IEditorWindowFactory
{
    private readonly string _webRoot;
    private readonly string _userDataFolder;
    private readonly bool _debug;
    private Task<CoreWebView2Environment>? _env;
    private string? _runtime;

    public WindowsFactory(string webRoot, string userDataFolder, bool debug)
    {
        _webRoot = webRoot;
        _userDataFolder = userDataFolder;
        _debug = debug;
    }

    public string RuntimeDescription
    {
        get
        {
            if (_runtime != null) return _runtime;
            try { return _runtime = "WebView2 " + CoreWebView2Environment.GetAvailableBrowserVersionString(); }
            catch (Exception) { return "WebView2 runtime not found"; }
        }
    }

    public IEditorWindow Create(WindowOptions options)
    {
        if (!File.Exists(Path.Combine(_webRoot, "index.html")))
            throw new HostException("web_root_missing", $"no index.html in the web folder: {_webRoot}");
        try { _ = CoreWebView2Environment.GetAvailableBrowserVersionString(); }
        catch (Exception) { throw new HostException("webview2_missing", "The Microsoft WebView2 Runtime is not installed."); }

        // One environment (one browser process group) shared by every window.
        _env ??= CoreWebView2Environment.CreateAsync(null, _userDataFolder);

        var form = new EditorForm(options, _env, _webRoot, _debug);
        if (options.Hidden) form.Show();                                   // off screen, no focus (see EditorForm)
        else
        {
            if (options.OwnerHandle is long h) form.Show(new Win32Owner(new IntPtr(h)));
            else form.Show();
            form.Activate();
        }
        return form;
    }

    private sealed class Win32Owner : IWin32Window
    {
        public Win32Owner(IntPtr handle) { Handle = handle; }
        public IntPtr Handle { get; }
    }
}
