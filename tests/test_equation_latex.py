from equations.latex import basic_syntax_to_latex, is_representable_as_basic


def test_full_latex_is_passed_through_unchanged():
    assert basic_syntax_to_latex(r"\frac{a}{b}") == r"\frac{a}{b}"
    assert basic_syntax_to_latex(r"\theta") == r"\theta"
    assert basic_syntax_to_latex(r"\sqrt{x}") == r"\sqrt{x}"


def test_superscript_and_subscript_pass_through():
    assert basic_syntax_to_latex("x^2") == "x^2"
    assert basic_syntax_to_latex("x_1") == "x_1"


def test_plain_fraction_becomes_real_fraction():
    assert basic_syntax_to_latex("a/b") == r"\frac{a}{b}"
    assert basic_syntax_to_latex("(a+b)/(c+d)") == r"\frac{a+b}{c+d}"


def test_multiple_top_level_slashes_are_left_alone():
    # Not exactly one top-level fraction -- don't guess.
    assert basic_syntax_to_latex("a/b/c") == "a/b/c"


def test_url_like_text_is_not_treated_as_a_fraction():
    assert basic_syntax_to_latex("http://example.com") == "http://example.com"


def test_sqrt_call_becomes_latex_sqrt():
    assert basic_syntax_to_latex("sqrt(x)") == r"\sqrt{x}"
    assert basic_syntax_to_latex("sqrt(x+1)") == r"\sqrt{x+1}"


def test_indexed_sqrt_call_becomes_latex_nth_root():
    assert basic_syntax_to_latex("sqrt[3](x)") == r"\sqrt[3]{x}"


def test_backslash_sqrt_is_not_double_converted():
    assert basic_syntax_to_latex(r"\sqrt(x)") == r"\sqrt(x)"


def test_math_delimiters_are_stripped():
    assert basic_syntax_to_latex(r"$\frac{x}{y}$") == r"\frac{x}{y}"
    assert basic_syntax_to_latex(r"\[x^2\]") == "x^2"
    assert basic_syntax_to_latex("$$a/b$$") == r"\frac{a}{b}"


def test_empty_input_is_empty_latex():
    assert basic_syntax_to_latex("") == ""
    assert basic_syntax_to_latex("   ") == ""


def test_is_representable_as_basic_true_for_simple_latex():
    assert is_representable_as_basic(r"\frac{a}{b}") is True
    assert is_representable_as_basic("x^2 + y_1") is True
    assert is_representable_as_basic("") is True


def test_is_representable_as_basic_false_for_advanced_constructs():
    assert is_representable_as_basic(r"\begin{pmatrix}a&b\\c&d\end{pmatrix}") is False
    assert is_representable_as_basic(r"\sum_{i=0}^n i") is False
    assert is_representable_as_basic(r"\int_0^1 x dx") is False
    assert is_representable_as_basic(r"\vec{v}") is False


# -- extra spaces are kept ---------------------------------------------------


def test_single_space_is_left_alone():
    assert basic_syntax_to_latex("a b") == "a b"


def test_extra_spaces_become_visible_spaces():
    assert basic_syntax_to_latex("a   b") == r"a \;\;b"
    assert basic_syntax_to_latex("x  +  y") == r"x \;+ \;y"


def test_extra_spaces_after_a_command_keep_the_command_terminator():
    assert basic_syntax_to_latex(r"\alpha  x") == r"\alpha \;x"


def test_extra_spaces_survive_fraction_and_sqrt_conversion():
    assert basic_syntax_to_latex("a  b / c") == r"\frac{a \;b}{c}"
    assert basic_syntax_to_latex("sqrt(x  y)") == r"\sqrt{x \;y}"
