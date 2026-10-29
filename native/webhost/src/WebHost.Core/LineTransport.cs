using System.Text;
using System.Text.Json.Nodes;

namespace QuickNotes.WebHost;

/// <summary>
/// Newline-delimited JSON over a pair of streams (the process's stdin and stdout).
/// One JSON object per line, UTF-8 without a byte-order mark. Nothing else may ever
/// be written to the output stream, so diagnostics go to stderr, never stdout.
/// </summary>
public sealed class LineTransport
{
    private static readonly UTF8Encoding Utf8 = new(false);
    private readonly StreamReader _reader;
    private readonly StreamWriter _writer;
    private readonly object _writeLock = new();

    public LineTransport(Stream input, Stream output)
    {
        _reader = new StreamReader(input, Utf8, false, 1 << 16);
        _writer = new StreamWriter(output, Utf8, 1 << 16) { NewLine = "\n", AutoFlush = false };
    }

    /// <summary>Safe to call from any thread.</summary>
    public void Send(JsonObject message)
    {
        var line = message.ToJsonString(); // compact: never contains a raw newline
        lock (_writeLock)
        {
            try
            {
                _writer.WriteLine(line);
                _writer.Flush();
            }
            catch (IOException)
            {
                // The other side is gone; the read loop will see EOF and shut us down.
            }
        }
    }

    /// <summary>
    /// Blocks, delivering each parsed object, until the input ends. Lines that are not
    /// a JSON object go to <paramref name="onBadLine"/>; they never stop the loop.
    /// </summary>
    public void RunReadLoop(Action<JsonObject> onMessage, Action<string> onBadLine, Action onEof)
    {
        try
        {
            string? line;
            while ((line = _reader.ReadLine()) != null)
            {
                if (line.Length == 0) continue;
                JsonObject? obj = null;
                try { obj = JsonNode.Parse(line) as JsonObject; } catch (System.Text.Json.JsonException) { }
                if (obj == null) { onBadLine(line.Length > 200 ? line[..200] : line); continue; }
                onMessage(obj);
            }
        }
        catch (IOException) { }
        finally { onEof(); }
    }
}
