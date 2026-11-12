using System.Reflection;
using System.Security.Cryptography;

namespace QuickNotes.Setup;

/// <summary>
/// Checks <c>manifest.json.sig</c>, an ECDSA P-256 / SHA-256 signature (DER, as
/// <c>openssl dgst -sha256 -sign key.pem</c> writes it) over the exact bytes of manifest.json. The manifest holds each
/// pack's SHA-256, so verifying it authenticates every download.
///
/// The public key is built into the program (<c>release-signing.pub.pem</c>), never read from a file a release can
/// replace. While that file holds no key, signatures are not required and a warning is raised; once it holds a key a
/// missing or wrong signature stops the install. The key has to be in place BEFORE the first build that updates
/// itself ships (docs/plans/build-packs-and-updates.md section 9, "the retrofit trap").
/// </summary>
public sealed class ManifestVerifier
{
    private readonly ECDsa? _key;
    public bool Enforced => _key is not null;
    public event Action<string>? Warning;

    public ManifestVerifier(string? publicKeyPem)
    {
        // A real PEM header line, not any text that mentions it (the shipped placeholder file does, in its comments).
        if (string.IsNullOrWhiteSpace(publicKeyPem) ||
            !System.Text.RegularExpressions.Regex.IsMatch(publicKeyPem, @"^-----BEGIN PUBLIC KEY-----\s*$", System.Text.RegularExpressions.RegexOptions.Multiline)) return;
        try
        {
            _key = ECDsa.Create();
            _key.ImportFromPem(publicKeyPem);
        }
        catch (Exception e) when (e is CryptographicException or ArgumentException)
        {
            throw new SetupException(ErrorKind.Config, "The built-in release signing key is not a valid public key.", e);
        }
    }

    public static ManifestVerifier FromEmbeddedKey()
    {
        var asm = typeof(ManifestVerifier).Assembly;
        using var s = asm.GetManifestResourceStream("release-signing.pub.pem");
        if (s is null) return new ManifestVerifier(null);
        using var r = new StreamReader(s);
        return new ManifestVerifier(r.ReadToEnd());
    }

    public void Verify(byte[] manifest, byte[]? signature, string tag)
    {
        if (_key is null)
        {
            Warning?.Invoke($"Release {tag} is not signature-checked: this build has no release signing key.");
            return;
        }
        if (signature is null || signature.Length == 0)
            throw new SetupException(ErrorKind.Signature, $"Release {tag} is not signed, so it was not installed.");
        bool ok;
        try { ok = _key.VerifyData(manifest, signature, HashAlgorithmName.SHA256, DSASignatureFormat.Rfc3279DerSequence); }
        catch (CryptographicException) { ok = false; }
        if (!ok)
            throw new SetupException(ErrorKind.Signature, $"The signature of release {tag} is wrong, so it was not installed.");
    }
}
