using System.Text.Json.Nodes;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

namespace QuickNotes.WebHost.Windows;

/// <summary>One WinForms window holding one WebView2 that shows the web editor page.</summary>
internal sealed class EditorForm : Form, IEditorWindow
{
    public const string VirtualHost = "qn-webui.local";

    private readonly WebView2 _web = new() { Dock = DockStyle.Fill };
    private readonly Task<CoreWebView2Environment> _envTask;
    private readonly string _webRoot;
    private readonly bool _debug;
    private readonly List<JsonObject> _beforeReady = new();
    private readonly bool _hidden;
    private bool _coreReady, _forceClose, _closedRaised;

    public event Action<JsonObject>? PageMessage;
    public event Action? CloseRequested;
    public event Action? Closed;

    public EditorForm(WindowOptions options, Task<CoreWebView2Environment> envTask, string webRoot, bool debug)
    {
        _envTask = envTask;
        _webRoot = webRoot;
        _debug = debug;
        _hidden = options.Hidden;

        Text = string.IsNullOrWhiteSpace(options.Title) ? "Quick Notes editor" : options.Title;
        Size = new Size(1100, 760);
        MinimumSize = new Size(640, 480);
        ShowInTaskbar = true;
        StartPosition = options.OwnerHandle is null ? FormStartPosition.CenterScreen : FormStartPosition.CenterParent;
        if (_hidden)
        {
            // A render-only window: a real window (WebView2 needs one to lay the page out) that the user never
            // sees: off screen, not in the taskbar, never takes focus.
            ShowInTaskbar = false;
            StartPosition = FormStartPosition.Manual;
            Location = new Point(-32000, -32000);
        }
        TopMost = options.TopMost && !_hidden;   // follows the note window, which is always on top
        Controls.Add(_web);

        // WebView2 needs a window handle before it can start, so create it now; the
        // page itself is started from OnLoad once the form is real.
        _ = Handle;
        Load += async (_, _) => await InitWebViewAsync(options.Component);
    }

    private async Task InitWebViewAsync(string component)
    {
        try
        {
            var env = await _envTask;
            await _web.EnsureCoreWebView2Async(env);
            var core = _web.CoreWebView2;

            var s = core.Settings;
            s.AreDevToolsEnabled = _debug;
            s.AreDefaultContextMenusEnabled = _debug;
            s.AreBrowserAcceleratorKeysEnabled = _debug; // no F5 / Ctrl+R: a reload would lose unsaved work
            s.IsStatusBarEnabled = false;
            s.IsZoomControlEnabled = false;
            s.IsPasswordAutosaveEnabled = false;
            s.IsGeneralAutofillEnabled = false;

            core.SetVirtualHostNameToFolderMapping(VirtualHost, _webRoot, CoreWebView2HostResourceAccessKind.Deny);

            // The page may only ever show our own files.
            core.NavigationStarting += (_, e) =>
            {
                if (!e.Uri.StartsWith($"https://{VirtualHost}/", StringComparison.OrdinalIgnoreCase)) e.Cancel = true;
            };
            core.NewWindowRequested += (_, e) => e.Handled = true;
            core.DownloadStarting += (_, e) => e.Cancel = true;
            core.ProcessFailed += (_, e) => Raise(Error($"web view process failed: {e.ProcessFailedKind}", fatal: true));
            core.WebMessageReceived += (_, e) =>
            {
                try
                {
                    if (JsonNode.Parse(e.WebMessageAsJson) is JsonObject obj) PageMessage?.Invoke(obj);
                }
                catch (System.Text.Json.JsonException) { /* the page sent something that is not an object; ignore */ }
            };

            _coreReady = true;
            foreach (var m in _beforeReady) core.PostWebMessageAsJson(m.ToJsonString());
            _beforeReady.Clear();

            core.Navigate($"https://{VirtualHost}/index.html?component={Uri.EscapeDataString(component)}{(_debug ? "&debug=1" : "")}");
        }
        catch (Exception e)
        {
            Raise(Error("could not start the web view: " + e.Message, fatal: true));
        }
    }

    private static JsonObject Error(string message, bool fatal)
        => new() { ["type"] = "error", ["message"] = message, ["fatal"] = fatal };

    private void Raise(JsonObject m) => PageMessage?.Invoke(m);

    protected override bool ShowWithoutActivation => _hidden;

    // ---- IEditorWindow -----------------------------------------------------------------

    public void Post(JsonObject message)
    {
        if (!_coreReady) { _beforeReady.Add(message); return; }
        _web.CoreWebView2.PostWebMessageAsJson(message.ToJsonString());
    }

    void IEditorWindow.Focus()
    {
        if (WindowState == FormWindowState.Minimized) WindowState = FormWindowState.Normal;
        Activate();
        _web.Focus();
    }

    void IEditorWindow.Close()
    {
        _forceClose = true;
        Close();
    }

    protected override void OnFormClosing(FormClosingEventArgs e)
    {
        // X or Alt+F4: do not close; let the session ask the page about unsaved work.
        if (!_forceClose && e.CloseReason == CloseReason.UserClosing)
        {
            e.Cancel = true;
            CloseRequested?.Invoke();
            return;
        }
        base.OnFormClosing(e);
    }

    protected override void OnFormClosed(FormClosedEventArgs e)
    {
        base.OnFormClosed(e);
        if (_closedRaised) return;
        _closedRaised = true;
        Closed?.Invoke();
    }
}
