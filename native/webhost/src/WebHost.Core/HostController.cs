using System.Text.Json.Nodes;

namespace QuickNotes.WebHost;

/// <summary>
/// Turns commands from the main app into windows, and what the pages say back into
/// events. Single threaded by contract: call everything on the UI thread.
///
/// Commands (one JSON object per line): {"id":1,"cmd":"open", ...}. Each gets exactly one
/// reply {"id":1,"ok":true,...} or {"id":1,"ok":false,"code":"...","error":"..."}.
/// Events carry no id: {"event":"submitted","session":"s1", ...}.
/// See docs/briefs/webhost.md for the full list.
/// </summary>
public sealed class HostController
{
    public const int ProtocolVersion = 1;

    private readonly IEditorWindowFactory _factory;
    private readonly Action<JsonObject> _send;
    private readonly string _hostVersion;
    private readonly Dictionary<string, EditorSession> _sessions = new();
    private bool _shuttingDown;

    public HostController(IEditorWindowFactory factory, Action<JsonObject> send, string hostVersion)
    {
        _factory = factory;
        _send = send;
        _hostVersion = hostVersion;
    }

    /// <summary>True once a shutdown command (or end of input) has been handled.</summary>
    public bool IsShutDown => _shuttingDown;
    public int OpenSessionCount => _sessions.Count;

    /// <summary>Announce that the host is up. The first thing the app should wait for.</summary>
    public void Start() => Emit("ready", null, o =>
    {
        o["protocol"] = ProtocolVersion;
        o["host_version"] = _hostVersion;
        o["runtime"] = _factory.RuntimeDescription;
    });

    public void HandleCommand(JsonObject cmd)
    {
        var id = cmd["id"]?.DeepClone();
        var name = Str(cmd, "cmd");
        try
        {
            if (_shuttingDown && name != "shutdown") throw new HostException("shutting_down", "the host is shutting down");
            switch (name)
            {
                case "hello": Reply(id, o => { o["protocol"] = ProtocolVersion; o["host_version"] = _hostVersion; o["runtime"] = _factory.RuntimeDescription; }); break;
                case "ping": Reply(id); break;
                case "open": Open(id, cmd); break;
                case "snapshot": Snapshot(id, cmd); break;
                case "render": Render(id, cmd); break;
                case "request_close": Session(cmd).RequestCloseFromApp(); Reply(id); break;
                case "close": Session(cmd).ForceClose("app_request"); Reply(id); break;
                case "focus": Session(cmd).Window.Focus(); Reply(id); break;
                case "shutdown": ShutdownAll(); Reply(id); break;
                case null: throw new HostException("bad_request", "missing \"cmd\"");
                default: throw new HostException("unknown_command", $"unknown command: {name}");
            }
        }
        catch (HostException e) { Fail(id, e.Code, e.Message); }
        catch (Exception e) { Fail(id, "internal", e.GetType().Name + ": " + e.Message); }
    }

    /// <summary>Close every window and stop accepting commands. Safe to call twice.</summary>
    public void ShutdownAll()
    {
        _shuttingDown = true;
        foreach (var s in _sessions.Values.ToList())
        {
            try { s.ForceClose("host_shutdown"); } catch { /* keep closing the others */ }
        }
    }

    // ---------------------------------------------------------------------------------

    private void Open(JsonNode? id, JsonObject cmd)
    {
        var sessionId = Str(cmd, "session") ?? throw new HostException("bad_request", "open needs \"session\"");
        var component = Str(cmd, "component") ?? throw new HostException("bad_request", "open needs \"component\"");
        if (_sessions.ContainsKey(sessionId)) throw new HostException("duplicate_session", $"session {sessionId} is already open");

        var native = Str(cmd, "native");                    // base64, opaque; absent = blank canvas
        var title = Str(cmd, "title");
        long? owner = cmd["owner_hwnd"] is JsonValue v && v.TryGetValue(out long h) ? h : null;

        bool topMost = cmd["topmost"] is JsonValue t && t.TryGetValue(out bool tm) && tm;

        var window = _factory.Create(new WindowOptions(sessionId, component, title, owner, TopMost: topMost));
        var session = new EditorSession(sessionId, component, window, native, title,
            emit: (name, fill) => Emit(name, sessionId, fill),
            onFinished: () => _sessions.Remove(sessionId));
        _sessions[sessionId] = session;
        Reply(id);
    }

    /// <summary>
    /// Draw a document without an editing session: open it in a hidden window, take one snapshot,
    /// close. The reply carries <c>result</c>, exactly like a snapshot. No events are sent for it.
    /// </summary>
    private void Render(JsonNode? id, JsonObject cmd)
    {
        var sessionId = Str(cmd, "session") ?? throw new HostException("bad_request", "render needs \"session\"");
        var component = Str(cmd, "component") ?? throw new HostException("bad_request", "render needs \"component\"");
        var native = Str(cmd, "native") ?? throw new HostException("bad_request", "render needs \"native\"");
        if (_sessions.ContainsKey(sessionId)) throw new HostException("duplicate_session", $"session {sessionId} is already open");

        var idClone = id?.DeepClone();
        var window = _factory.Create(new WindowOptions(sessionId, component, null, null, Hidden: true));
        var session = new EditorSession(sessionId, component, window, native, null,
            emit: (_, _) => { }, onFinished: () => _sessions.Remove(sessionId),
            render: (result => Reply(idClone, o => o["result"] = result), (code, message) => Fail(idClone, code, message)));
        _sessions[sessionId] = session;
        // No reply yet: it is sent when the picture is ready (or the render failed).
    }

    private void Snapshot(JsonNode? id, JsonObject cmd)
    {
        var session = Session(cmd);
        var idClone = id?.DeepClone();
        session.RequestSnapshot(
            result => Reply(idClone, o => o["result"] = result),
            (code, message) => Fail(idClone, code, message));
    }

    private EditorSession Session(JsonObject cmd)
    {
        var sessionId = Str(cmd, "session") ?? throw new HostException("bad_request", "needs \"session\"");
        return _sessions.TryGetValue(sessionId, out var s) ? s : throw new HostException("no_such_session", $"no open session {sessionId}");
    }

    private void Emit(string name, string? session, Action<JsonObject>? fill)
    {
        var o = new JsonObject { ["event"] = name };
        if (session != null) o["session"] = session;
        fill?.Invoke(o);
        _send(o);
    }

    private void Reply(JsonNode? id, Action<JsonObject>? fill = null)
    {
        var o = new JsonObject { ["id"] = id?.DeepClone(), ["ok"] = true };
        fill?.Invoke(o);
        _send(o);
    }

    private void Fail(JsonNode? id, string code, string message)
        => _send(new JsonObject { ["id"] = id?.DeepClone(), ["ok"] = false, ["code"] = code, ["error"] = message });

    public static string? Str(JsonObject o, string key)
        => o[key] is JsonValue v && v.TryGetValue(out string? s) ? s : null;
}
