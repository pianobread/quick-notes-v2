from equations.model import (
    EquationResource,
    decode_equation_uri,
    encode_equation_uri,
    find_equation_resource_names,
)


def test_round_trip_v2_without_editor():
    uri = encode_equation_uri(r"\frac{a^2+b}{\sqrt{x+1}}")
    assert uri.startswith("equation://v2/")
    resource = decode_equation_uri(uri)
    assert resource == EquationResource(
        latex=r"\frac{a^2+b}{\sqrt{x+1}}", editor=None, version=2
    )


def test_round_trip_v2_with_editor_metadata():
    uri = encode_equation_uri(r"\frac{a}{b}", editor="basic")
    resource = decode_equation_uri(uri)
    assert resource.editor == "basic"
    assert resource.latex == r"\frac{a}{b}"

    uri = encode_equation_uri(r"\begin{pmatrix}a&b\end{pmatrix}", editor="advanced")
    resource = decode_equation_uri(uri)
    assert resource.editor == "advanced"


def test_invalid_editor_value_is_dropped_not_stored_raw():
    # encode_equation_uri only accepts known editor kinds
    uri = encode_equation_uri("x^2", editor="not-a-real-editor")
    resource = decode_equation_uri(uri)
    assert resource.editor is None


def test_decode_non_equation_uri_returns_none():
    assert decode_equation_uri("image://something") is None
    assert decode_equation_uri("") is None
    assert decode_equation_uri(None) is None


def test_decode_corrupt_v2_uri_returns_none_instead_of_raising():
    assert decode_equation_uri("equation://v2/not-valid-base64json!!!") is None


def test_legacy_v1_resource_is_migrated_to_latex():
    import base64

    raw_source = "a/b"  # what the old Matplotlib-era basic editor stored
    encoded = base64.urlsafe_b64encode(raw_source.encode("utf-8")).decode("ascii").rstrip("=")
    legacy_uri = f"equation://v1/{encoded}"

    resource = decode_equation_uri(legacy_uri)
    assert resource is not None
    assert resource.version == 1
    assert resource.editor == "basic"
    # Migrated through the same basic-syntax-to-LaTeX conversion.
    assert resource.latex == r"\frac{a}{b}"


def test_decode_corrupt_v1_uri_returns_none():
    assert decode_equation_uri("equation://v1/###not-base64###") is None


def test_find_equation_resource_names_scans_html():
    v2 = encode_equation_uri("x^2")
    html = f'<p>Hello</p><img src="{v2}"><img src="not-an-equation">'
    names = find_equation_resource_names(html)
    assert names == {v2}


def test_find_equation_resource_names_empty_html():
    assert find_equation_resource_names("") == set()
    assert find_equation_resource_names(None) == set()
