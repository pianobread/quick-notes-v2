from equations.advanced_editor import try_convert_to_basic


def test_try_convert_to_basic_returns_latex_when_simple():
    assert try_convert_to_basic(r"\frac{a}{b}") == r"\frac{a}{b}"


def test_try_convert_to_basic_returns_none_for_advanced_only_constructs():
    assert try_convert_to_basic(r"\begin{pmatrix}a&b\end{pmatrix}") is None
    assert try_convert_to_basic(r"\sum_{i=0}^n i") is None
