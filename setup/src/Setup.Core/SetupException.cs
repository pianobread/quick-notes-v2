namespace QuickNotes.Setup;

public enum ErrorKind
{
    Config,
    Network,
    NotFound,
    Auth,
    RateLimit,
    BadData,        // a manifest or archive that is malformed, unsafe or fails its checksum
    Signature,
    FilesInUse,
    AppRunning,
    Requirement,
    Cancelled,
    Other,
}

/// <summary>An expected failure with a message that is fit to show to a person.</summary>
public sealed class SetupException : Exception
{
    public ErrorKind Kind { get; }

    public SetupException(ErrorKind kind, string message, Exception? inner = null) : base(message, inner)
    {
        Kind = kind;
    }
}
