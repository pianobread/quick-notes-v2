"""Tests for equation normalization/source persistence helpers."""
from ui.equations import (
    equation_resource_name,
    equation_source_from_resource,
    normalize_equation_source,
)


def test_latex_fraction_is_preserved():
    assert normalize_equation_source(r"\frac{a}{b}") == r"\frac{a}{b}"


def test_plain_fraction_becomes_real_fraction():
    assert normalize_equation_source("a/b") == r"\frac{a}{b}"
    assert normalize_equation_source("(a+b)/(c+d)") == r"\frac{a+b}{c+d}"


def test_math_delimiters_are_accepted():
    assert normalize_equation_source(r"$\frac{x}{y}$") == r"\frac{x}{y}"
    assert normalize_equation_source(r"\[x^2\]") == "x^2"


def test_equation_resource_round_trip():
    source = r"\frac{a+b}{\sqrt{x}} + y^2"
    name = equation_resource_name(source)
    assert equation_source_from_resource(name) == source


def test_non_equation_resource_is_ignored():
    assert equation_source_from_resource("image://something") is None
