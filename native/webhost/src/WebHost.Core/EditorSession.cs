using System.Text.Json.Nodes;

namespace QuickNotes.WebHost;

/// <summary>
/// One open editor: its window, and the page's side of the conversation.
///
/// page -> host: ready, loaded, draft, submit, cancel, snapshot_result, close_aborted, error
/// host -> page: load, snapshot, request_close
///
/// The host never opens a "result" or a "native" payload: they are copied through to the
/// app untouched, so a new editor type needs no change here.
/// </summary>
internal sealed class EditorSession
{
    private const int PageProtocol = 1;

    private readonly Action<string, Action<JsonObject>?> _emit;
    private readonly Action _onFinished;
    private readonly string? _initialNative;
    private readonly string? _title;
    private readonly Dictionary<string, (Action<JsonNode> ok, Action<string, string> fail)> _snapshots = new();
    private int _snapshotSeq;
    private bool _loaded, _closeAsked, _finished;
    // Render mode: no events for the app; on load take one snapshot, answer the render command with it, close.
    private readonly (Action<JsonNode> ok, Action<string, string> fail)? _render;
    private bool _renderDone;
    private string _closeReason = "closed";

    public string Id { get; }
    public string Component { get; }
    public IEditorWindow Window { get; }

    public EditorSession(string id, string component, IEditorWindow window, string? native, string? title,
        Action<string, Action<JsonObject>?> emit, Action onFinished,
        (Action<JsonNode> ok, Action<string, string> fail)? render = null)
    {
        Id = id; Component = component; Window = window;
        _initialNative = native; _title = title; _onFinished = onFinished; _render = render;
        _emit = render == null ? emit : (_, _) => { }; // a render is not an editing session: the app hears only the reply
        window.PageMessage += OnPage;
        window.CloseRequested += OnCloseRequested;
        window.Closed += OnClosed;
    }

    // ---- from the app -----------------------------------------------------------------

    public void RequestSnapshot(Action<JsonNode> ok, Action<string, string> fail)
    {
        if (!_loaded) { fail("not_ready", "the editor has not finished loading"); return; }
        var rid = "snap" + (++_snapshotSeq);
        _snapshots[rid] = (ok, fail);
        Window.Post(new JsonObject { ["type"] = "snapshot", ["request_id"] = rid });
    }

    /// <summary>Ask the user whether to keep changes (the page decides if it must ask).</summary>
    public void RequestCloseFromApp() => AskPageToClose();

    public void ForceClose(string reason)
    {
        if (_finished) return;
        _closeReason = reason;
        Window.Close();
    }

    private void FinishRender(JsonNode? result, string code, string message)
    {
        if (_render == null || _renderDone) return;
        _renderDone = true;
        if (result != null) _render.Value.ok(result); else _render.Value.fail(code, message);
    }

    // ---- from the window -------------------------------------------------------------

    private void OnCloseRequested()
    {
        // First X: let the page ask about unsaved work. A second X while that is still
        // pending (or when the page never came up) closes for real: nobody gets trapped.
        if (_closeAsked || !_loaded) { ForceClose("user_closed"); return; }
        AskPageToClose();
    }

    private void AskPageToClose()
    {
        if (!_loaded) { ForceClose("app_request"); return; }
        _closeAsked = true;
        Window.Post(new JsonObject { ["type"] = "request_close" });
    }

    private void OnClosed()
    {
        if (_finished) return;
        _finished = true;
        foreach (var (_, pending) in _snapshots) pending.fail("closed", "the editor was closed");
        _snapshots.Clear();
        FinishRender(null, "closed", "the render window closed before it produced a picture");
        var reason = _closeReason;
        _emit("closed", o => o["reason"] = reason);
        _onFinished();
    }

    // ---- from the page ---------------------------------------------------------------

    private void OnPage(JsonObject m)
    {
        switch (HostController.Str(m, "type"))
        {
            case "ready":
                if (m["protocol"] is JsonValue p && p.TryGetValue(out int pv) && pv != PageProtocol)
                {
                    _emit("error", o => { o["message"] = $"page speaks protocol {pv}, host expects {PageProtocol}"; o["fatal"] = true; });
                    return;
                }
                _emit("editor_ready", o => o["editor_version"] = m["editor_version"]?.DeepClone());
                Window.Post(new JsonObject { ["type"] = "load", ["native"] = _initialNative, ["title"] = _title });
                break;

            case "loaded":
                _loaded = true;
                _emit("loaded", o => o["blank"] = m["blank"]?.DeepClone());
                if (_render != null)
                    RequestSnapshot(
                        result => { FinishRender(result, "", ""); ForceClose("rendered"); },
                        (code, message) => { FinishRender(null, code, message); ForceClose("render_failed"); });
                break;

            case "draft":
                _emit("draft", o =>
                {
                    o["native"] = m["native"]?.DeepClone();
                    o["native_format"] = m["native_format"]?.DeepClone();
                    o["empty"] = m["empty"]?.DeepClone();
                });
                break;

            case "submit":
                _emit("submitted", o =>
                {
                    o["changed"] = m["changed"]?.DeepClone();
                    o["result"] = m["result"]?.DeepClone();
                });
                ForceClose("submitted");
                break;

            case "cancel":
                _emit("cancelled", null);
                ForceClose("cancelled");
                break;

            case "close_aborted":
                _closeAsked = false; // the user chose "keep editing"
                break;

            case "snapshot_result":
            {
                var rid = HostController.Str(m, "request_id");
                if (rid != null && _snapshots.Remove(rid, out var pending))
                {
                    if (m["result"] != null) pending.ok(m["result"]!.DeepClone());
                    else pending.fail("snapshot_failed", HostController.Str(m, "error") ?? "snapshot failed");
                }
                break;
            }

            case "error":
                if (_render != null && m["fatal"] is JsonValue fv && fv.TryGetValue(out bool isFatal) && isFatal)
                {
                    FinishRender(null, "render_failed", HostController.Str(m, "message") ?? "the editor failed");
                    ForceClose("render_failed");
                    break;
                }
                if (_render != null && !_loaded)
                {   // e.g. a document the editor cannot read: nothing to draw
                    FinishRender(null, "render_failed", HostController.Str(m, "message") ?? "the editor failed");
                    ForceClose("render_failed");
                    break;
                }
                _emit("error", o =>
                {
                    o["message"] = m["message"]?.DeepClone();
                    o["fatal"] = m["fatal"]?.DeepClone() ?? false;
                });
                break;
        }
    }
}
