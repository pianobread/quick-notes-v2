using System.Text.Json.Nodes;
using QuickNotes.WebHost;

// Same stdin/stdout protocol as the real host, but the "windows" are fakes that behave like
// the real page (they announce ready and answer load). Extra commands, test only:
//   test_page        {session, message}  pretend the page posted `message` (e.g. a submit)
//   test_user_close  {session}           pretend the user pressed X
// Everything the page is sent is echoed as {"event":"test_posted","session":..,"message":..}.

var transport = new LineTransport(Console.OpenStandardInput(), Console.OpenStandardOutput());
var windows = new Dictionary<string, FakeWindow>();
var factory = new FakeFactory(windows, m => transport.Send(m));
var controller = new HostController(factory, transport.Send, "testhost");
controller.Start();

transport.RunReadLoop(
    cmd =>
    {
        var name = HostController.Str(cmd, "cmd");
        if (name == "test_page" || name == "test_user_close")
        {
            var s = HostController.Str(cmd, "session") ?? "";
            if (!windows.TryGetValue(s, out var w)) { Console.Error.WriteLine("test: no window " + s); return; }
            if (name == "test_page") w.FromPage((JsonObject)cmd["message"]!.DeepClone());
            else w.UserClose();
            return;
        }
        controller.HandleCommand(cmd);
        // A real page says "ready" once it has loaded, which is after open has replied.
        if ((name == "open" || name == "render") && HostController.Str(cmd, "session") is { } sid && windows.TryGetValue(sid, out var fw)) fw.Start();
        if (controller.IsShutDown) Environment.Exit(0);
    },
    bad => Console.Error.WriteLine("bad line: " + bad),
    () => { controller.ShutdownAll(); });

sealed class FakeFactory : IEditorWindowFactory
{
    private readonly Dictionary<string, FakeWindow> _windows;
    private readonly Action<JsonObject> _send;
    public FakeFactory(Dictionary<string, FakeWindow> windows, Action<JsonObject> send) { _windows = windows; _send = send; }
    public string RuntimeDescription => "fake";
    public IEditorWindow Create(WindowOptions o)
    {
        if (o.Component == "boom") throw new HostException("webview2_missing", "no runtime (simulated)");
        var w = new FakeWindow(o.Session, _send, o.Hidden);
        _windows[o.Session] = w;
        return w;
    }
}

sealed class FakeWindow : IEditorWindow
{
    private readonly string _session;
    private readonly Action<JsonObject> _send;
    private bool _closed;
    private readonly bool _hidden;
    private string? _native;
    public event Action<JsonObject>? PageMessage;
    public event Action? CloseRequested;
    public event Action? Closed;

    public FakeWindow(string session, Action<JsonObject> send, bool hidden) { _session = session; _send = send; _hidden = hidden; }

    private bool _announced;
    private void Announce()
    {
        if (_announced) return; _announced = true;
        FromPage(new JsonObject { ["type"] = "ready", ["protocol"] = 1, ["component"] = "chemistry", ["editor_version"] = "fake@0" });
    }

    public void FromPage(JsonObject m) => PageMessage?.Invoke(m);
    public void UserClose() => CloseRequested?.Invoke();

    public void Post(JsonObject message)
    {
        _send(new JsonObject { ["event"] = "test_posted", ["session"] = _session, ["message"] = message.DeepClone() });
        var type = message["type"]?.GetValue<string>();
        if (type == "load")
        {
            _native = message["native"]?.GetValue<string>();
            // A native that decodes to "FAIL" is a document the editor cannot open.
            if (_native == "RkFJTA==")
                FromPage(new JsonObject { ["type"] = "error", ["message"] = "could not open the document", ["fatal"] = false });
            else
                FromPage(new JsonObject { ["type"] = "loaded", ["blank"] = _native == null });
        }
        else if (type == "snapshot" && _hidden)
        {
            // A render window answers by itself, like the real page would: the same document back, plus a picture.
            FromPage(new JsonObject
            {
                ["type"] = "snapshot_result",
                ["request_id"] = message["request_id"]?.DeepClone(),
                ["result"] = new JsonObject
                {
                    ["empty"] = false, ["native"] = _native, ["native_format"] = "ket",
                    ["svg"] = "<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"10\" height=\"10\"/>",
                    ["text"] = "C", ["text_format"] = "smiles", ["warnings"] = new JsonArray(), ["editor_version"] = "fake@0",
                },
            });
        }
    }

    public void Focus() { }
    public void Close() { if (_closed) return; _closed = true; Closed?.Invoke(); }

    /// <summary>The page has loaded and says hello (called by the test loop right after open's reply).</summary>
    public void Start() => Announce();
}
