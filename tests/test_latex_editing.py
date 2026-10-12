"""Tests for equations/latex_editing.py (pure helpers for the basic
equation editor's input window)."""
from equations import latex_editing as ed
from equations.latex_commands import COMMON_COMMANDS, LATEX_COMMANDS


# -- command list ---------------------------------------------------------------


def test_command_list_is_well_formed():
    assert len(LATEX_COMMANDS) == len(set(LATEX_COMMANDS))
    assert all(name.startswith("\\") and name[1:].isalpha() for name in LATEX_COMMANDS)
    for name in (r"\frac", r"\sqrt", r"\alpha", r"\sum", r"\begin", r"\operatornamewithlimits"):
        assert name in LATEX_COMMANDS
    # TeX-programming commands RaTeX registers are deliberately not suggested
    assert r"\def" not in LATEX_COMMANDS and r"\let" not in LATEX_COMMANDS


# -- autocomplete: trigger + filtering ------------------------------------------


def test_prefix_found_right_after_backslash_and_letters():
    assert ed.command_prefix("x+\\", 3) == (2, "\\")
    assert ed.command_prefix("x+\\fr", 5) == (2, "\\fr")


def test_no_prefix_without_backslash_or_after_space_or_escaped():
    assert ed.command_prefix("fr", 2) is None
    assert ed.command_prefix("\\frac ", 6) is None
    assert ed.command_prefix("a\\\\", 3) is None  # line break "\\"
    assert ed.command_prefix("a\\\\fr", 5) is None  # "\\" then letters


def test_prefix_only_considers_text_before_cursor():
    assert ed.command_prefix("\\alpha", 3) == (0, "\\al")


def test_bare_backslash_lists_common_commands_first():
    suggestions = ed.suggest_commands("\\")
    assert suggestions[:3] == [r"\frac", r"\sqrt", r"\sum"]


def test_subsequent_characters_filter_suggestions():
    assert ed.suggest_commands("\\fr") == [r"\frac", r"\frak", r"\frown"]
    assert ed.suggest_commands("\\sq")[0] == r"\sqrt"
    assert all(s.startswith("\\sq") for s in ed.suggest_commands("\\sq"))
    assert ed.suggest_commands("\\zzz") == []


def test_filtering_is_case_sensitive_like_latex():
    assert r"\Delta" in ed.suggest_commands("\\De") and r"\delta" not in ed.suggest_commands("\\De")


def test_exact_lone_match_is_not_suggested():
    assert ed.suggest_commands("\\frac") == []  # \frac is the only match
    assert r"\sin" in ed.suggest_commands("\\sin")  # \sinh still completes it


def test_suggestions_are_limited():
    assert len(ed.suggest_commands("\\", limit=5)) == 5
    assert ed.suggest_commands("\\") == [c for c in COMMON_COMMANDS][:50]


# -- autocomplete: acceptance ---------------------------------------------------


def test_accept_replaces_only_the_typed_prefix():
    assert ed.apply_completion("x+\\fr", 5, r"\frac") == ("x+\\frac", 7)


def test_accept_keeps_text_after_cursor():
    assert ed.apply_completion("\\al + b", 3, r"\alpha") == ("\\alpha + b", 6)


def test_accept_without_prefix_changes_nothing():
    assert ed.apply_completion("abc", 3, r"\alpha") == ("abc", 3)


# -- bracket pairing ------------------------------------------------------------


def test_opener_gets_matching_closer():
    assert ed.closer_to_insert("", 0, "{") == "}"
    assert ed.closer_to_insert("x", 1, "(") == ")"
    assert ed.closer_to_insert("x", 1, "[") == "]"


def test_other_characters_do_not_pair():
    assert ed.closer_to_insert("", 0, "a") is None
    assert ed.closer_to_insert("", 0, "}") is None


def test_escaped_opener_is_a_literal_and_not_paired():
    assert ed.closer_to_insert("\\", 1, "{") is None
    assert ed.closer_to_insert("\\\\", 2, "{") == "}"  # "\\" is a line break, then a real {


def test_typing_closer_before_identical_closer_skips():
    assert ed.should_skip_closer("{}", 1, "}")
    assert ed.should_skip_closer("(a)", 2, ")")
    assert not ed.should_skip_closer("{]", 1, "}")  # different closer: just type it
    assert not ed.should_skip_closer("{}", 2, "}")  # nothing after cursor
    assert not ed.should_skip_closer("{}", 1, "a")


# -- paired deletion ------------------------------------------------------------


def test_backspace_between_auto_inserted_empty_pair_deletes_both():
    assert ed.can_delete_pair("{}", 1, {1})
    assert ed.can_delete_pair("\\frac{}{}", 6, {6, 8})


def test_backspace_never_removes_pairs_that_were_not_auto_inserted():
    assert not ed.can_delete_pair("{}", 1, set())  # typed/pasted/loaded
    assert not ed.can_delete_pair("{}", 1, {0})


def test_backspace_does_not_pair_delete_non_empty_or_mismatched():
    assert not ed.can_delete_pair("{a}", 2, {2})
    assert not ed.can_delete_pair("(]", 1, {1})
    assert not ed.can_delete_pair("{}", 0, {0})
    assert not ed.can_delete_pair("{}", 2, {1})


def test_positions_follow_edits():
    assert ed.shift_positions({1}, "()", "(x)") == {2}  # typed inside the pair
    assert ed.shift_positions({3}, "ab()", "()") == {1}  # text deleted before it
    assert ed.shift_positions({1}, "()", "(())") == {3}  # nested pair typed inside
    assert ed.shift_positions({1}, "()", "") == set()  # pair removed
    assert ed.shift_positions({0}, "a", "xa") == {1}


# -- bracket navigation ---------------------------------------------------------

FRAC = r"\frac{a{b}}{c}"
#        index: \0 f1 r2 a3 c4 {5 a6 {7 b8 }9 }10 {11 c12 }13


def test_pairs_handle_nesting_and_mixed_brackets():
    pairs = ed.bracket_pairs(FRAC)
    assert pairs[5] == 10 and pairs[7] == 9 and pairs[11] == 13
    assert pairs[10] == 5 and pairs[9] == 7 and pairs[13] == 11
    assert ed.bracket_pairs(r"\sqrt[3](x)") == {5: 7, 7: 5, 8: 10, 10: 8}


def test_unbalanced_and_mismatched_brackets_have_no_pair():
    assert ed.bracket_pairs("{a") == {}
    assert ed.bracket_pairs("a}") == {}
    assert ed.bracket_pairs("[0,1)") == {}
    assert 0 not in ed.bracket_pairs("{(})")  # "}" does not close "("


def test_escaped_brackets_are_ignored():
    assert ed.bracket_pairs(r"\{a\}") == {}
    assert ed.bracket_pairs(r"\{{a}\}") == {2: 4, 4: 2}


def test_ctrl_right_jumps_over_fraction_arguments():
    assert ed.bracket_jump(FRAC, 5, 1) == 11  # before numerator -> after it
    assert ed.bracket_jump(FRAC, 11, 1) == 14  # before denominator -> after it


def test_ctrl_right_from_inside_goes_to_group_end_then_past_it():
    assert ed.bracket_jump(FRAC, 6, 1) == 10  # {|a{b}} -> {a{b}|}
    assert ed.bracket_jump(FRAC, 10, 1) == 11  # {a{b}|} -> {a{b}}|


def test_nested_groups_are_crossed_one_level_at_a_time():
    assert ed.bracket_jump(FRAC, 7, 1) == 10  # in front of inner {b}: jump over it
    assert ed.bracket_jump(FRAC, 8, 1) == 9  # {b: to just before inner closer
    assert ed.bracket_jump(FRAC, 9, 1) == 10  # inner closer ahead: step past it


def test_ctrl_left_mirrors_ctrl_right():
    assert ed.bracket_jump(FRAC, 14, -1) == 11  # after denominator -> before it
    assert ed.bracket_jump(FRAC, 11, -1) == 5  # after numerator -> before it
    assert ed.bracket_jump(FRAC, 10, -1) == 7  # {a{b}|}: jump back over inner {b}
    assert ed.bracket_jump(FRAC, 9, -1) == 8  # {b|}: to just after the inner opener
    assert ed.bracket_jump(FRAC, 8, -1) == 7  # {|b}: step before the opener


def test_empty_group_does_not_stall():
    assert ed.bracket_jump("{}", 1, 1) == 2
    assert ed.bracket_jump("{}", 1, -1) == 0


def test_jump_ignores_other_bracket_kinds_correctly():
    text = r"\sqrt[3](x+1)"
    assert ed.bracket_jump(text, 5, 1) == 8  # over [3]
    assert ed.bracket_jump(text, 8, 1) == 13  # over (x+1)


def test_no_relevant_bracket_means_no_jump():
    assert ed.bracket_jump("abc def", 3, 1) is None
    assert ed.bracket_jump("a{b", 1, 1) is None  # unmatched
    assert ed.bracket_jump("a}b", 2, -1) is None
    assert ed.bracket_jump("", 0, 1) is None
    assert ed.bracket_jump("{a}", 3, 1) is None  # nothing further right
    assert ed.bracket_jump("{a}", 0, -1) is None  # nothing further left
