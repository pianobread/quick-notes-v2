using System.Text.Json.Nodes;

namespace QuickNotes.WebHost;

/// <summary>Everything the host needs to know to open one editor window.</summary>
/// <param name="Hidden">A render-only window: never shown to the user (the real host keeps it off screen,
/// without taskbar entry or focus). Used to draw a picture of a document without an editing session.</param>
/// <param name="TopMost">Keep the window above other windows (the note window is always on top, and this process
/// cannot see that, so the app says so).</param>
public sealed record WindowOptions(string Session, string Component, string? Title, long? OwnerHandle, bool Hidden = false, bool TopMost = false);

/// <summary>A failure with a short machine-readable code, reported back to the caller.</summary>
public sealed class HostException : Exception
{
    public string Code { get; }
    public HostException(string code, string message) : base(message) { Code = code; }
}

/// <summary>
/// One window that shows one web editor. The only things that cross it are JSON
/// messages for the page; the host never looks inside them beyond their "type".
/// All members are called on the UI thread.
/// </summary>
public interface IEditorWindow
{
    /// <summary>The page posted a message.</summary>
    event Action<JsonObject>? PageMessage;
    /// <summary>The user asked to close the window (X, Alt+F4). The window stays open until told to close.</summary>
    event Action? CloseRequested;
    /// <summary>The window is gone. Raised exactly once.</summary>
    event Action? Closed;

    void Post(JsonObject message);
    void Focus();
    /// <summary>Close without asking anyone.</summary>
    void Close();
}

public interface IEditorWindowFactory
{
    /// <summary>Shown in the hello reply, e.g. the WebView2 runtime version.</summary>
    string RuntimeDescription { get; }
    /// <summary>Creates and shows the window. Throws <see cref="HostException"/> when it cannot.</summary>
    IEditorWindow Create(WindowOptions options);
}
