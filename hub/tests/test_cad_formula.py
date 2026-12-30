"""Formulas (cad/formula.py): a closed grammar, never executed. Pure Python, no kernel."""
import math
import random

import pytest

from printerpilot_hub.cad import formula as F
from printerpilot_hub.cad.formula import FormulaError


def ok(src, **env):
    return F.value_of(src, {k: float(v) for k, v in env.items()})


def refused(src, **env):
    with pytest.raises(FormulaError) as e:
        ok(src, **env)
    return str(e.value)


# ------------------------------------------------------------------------------------ the arithmetic is right
@pytest.mark.parametrize("src,want", [
    ("pen_d*3 + 2*wall", 34), ("2^3^2", 512), ("-(1+2)*3", -9), ("10 - 2 - 3", 5), ("12 / 4 / 3", 1),
    ("min(4, 2, 9) + max(1, 7)", 9), ("abs(-3)", 3), ("round(2.345, 2)", 2.35), ("round(2.5)", 2),
    ("floor(2.7) + ceil(2.1)", 5), ("sqrt(16)", 4), ("sin(90)", 1), ("cos(0)", 1), ("tan(45)", 1),
    ("2*pi", 2 * math.pi), ("1.5e1", 15), (".5 + 0.25", 0.75), ("0.1*3", 0.3), ("-wall", -2), ("+wall", 2),
])
def test_the_arithmetic_is_ordinary_school_arithmetic_and_angles_are_degrees(src, want):
    assert ok(src, pen_d=10, wall=2) == pytest.approx(want, abs=1e-9)


def test_an_answer_is_rounded_to_a_nanometre_so_a_whole_number_stays_whole():
    assert ok("0.1*3") == 0.3 and ok("21/7") == 3.0


# ------------------------------------------------------------------------------------ nothing executes
@pytest.mark.parametrize("src", [
    "__import__('os')", "__import__('os').system('ls')", "wall.__class__", "a.b", "'x'", '"x"', "lambda: 1",
    "[1, 2]", "{1: 2}", "x if y else z", "a == b", "a; b", "a\nb" + "@", "open(f)", "eval(1)", "exec(1)",
    "globals()", "Wall", "WALL", "_x", "x[0]", "x:1", "`ls`", "$(ls)", "a % b", "a & b", "~a", "!a", "#a",
])
def test_anything_that_is_not_numbers_names_and_arithmetic_is_refused_before_it_is_read(src):
    with pytest.raises(FormulaError):
        F.parse(src)


@pytest.mark.parametrize("src", ["9**9", "2**3", "2***3", "2^^3"])
def test_python_power_and_doubled_operators_are_refused(src):
    assert "wrong place" in refused(src)


def test_a_power_tower_is_refused_as_too_big_not_computed_forever():
    assert "bigger than" in refused("9^9^9") or "too big" in refused("9^9^9")
    assert "too big" in refused("9^9^9^9^9")
    assert "too big" in refused("10^400")


@pytest.mark.parametrize("src,fragment", [
    ("x" * 121, "121 characters long; the most is 120"),
    ("(" * 21 + "1" + ")" * 21, "nested more than 20 deep"),
    ("-" * 25 + "1", "nested more than 20 deep"),
    ("1/0", "divides by zero"), ("wall/(wall-2)", "divides by zero"),
    ("sqrt(-1)", "negative"), ("(-8)^(1/3)", "no ordinary answer"), ("0^-1", "no ordinary answer"),
    ("foo(1)", "'foo' is not something a formula can use"), ("pi(1)", "is not something"),
    ("sqrt", "needs brackets"), ("min()", "missing before ')'"), ("abs(1, 2)", "takes 1 number"),
    ("round(1, 2.5)", "whole number"), ("(1 + 2", "never closed"), ("1 + 2)", "closed that was never opened"),
    ("3 4", "is an operator such as * missing"), ("nope + 1", "'nope' is not a variable"), ("", "empty"),
    ("   ", "empty"), ("1 +", "stops in the middle"), ("200000", "bigger than 100000"),
])
def test_every_refusal_is_a_sentence_that_says_what_is_wrong(src, fragment):
    assert fragment in refused(src, wall=2), refused(src, wall=2)


def test_a_formula_must_be_text():
    for v in (3, None, ["wall"], {"a": 1}, b"wall"):
        with pytest.raises(FormulaError, match="written as text"):
            F.parse(v)


def test_fuzz_random_strings_either_parse_to_the_closed_tree_or_are_refused_never_anything_else():
    """No input reaches anything but FormulaError or a tree of the five node kinds, whose names are variables, pi or a
    whitelisted function. A seeded walk over the printable characters, biased towards the grammar's own."""
    rng = random.Random(41)
    alphabet = "abcwxyz_019.+-*/^(),' \"[]{}:;=<>!@#$%&|~`\\?" + "ABC"
    kinds = {"num", "var", "neg", "bin", "call"}

    def walk(n):
        assert n[0] in kinds, n
        if n[0] == "var":
            assert F.NAME_RE.match(n[1])
        elif n[0] == "neg":
            walk(n[1])
        elif n[0] == "bin":
            assert n[1] in "+-*/^"
            walk(n[2]), walk(n[3])
        elif n[0] == "call":
            assert n[1] in F.FUNCTIONS
            for a in n[2]:
                walk(a)
    parsed = 0
    for _ in range(20000):
        s = "".join(rng.choice(alphabet) for _ in range(rng.randint(1, 12)))
        try:
            tree = F.parse(s)
        except FormulaError:
            continue
        parsed += 1
        walk(tree)
    assert parsed > 50                           # the walk really reached valid formulas too


def test_the_module_never_uses_eval_compile_or_ast():
    import re
    src = open(F.__file__, encoding="utf-8").read()
    for pat in (r"\beval\(", r"\bexec\(", r"(?<!re\.)\bcompile\(", r"\bimport ast\b", r"__import__\(", r"\bgetattr\(",
                r"literal_eval", r"__builtins__"):
        assert not re.search(pat, src.split('"""', 2)[2]), pat          # the code, not the docstring that names them


# ------------------------------------------------------------------------------------ variables
def test_variables_resolve_in_dependency_order_whatever_order_they_are_written_in():
    out, values, problems = F.resolve([{"name": "width", "formula": "pen_d*3 + 2*wall"}, {"name": "wall", "value": 2},
                                       {"name": "pen_d", "value": 10}])
    assert not problems and values == {"width": 34, "wall": 2, "pen_d": 10}
    assert out[0] == {"name": "width", "formula": "pen_d*3 + 2*wall", "value": 34}


def test_a_cycle_is_refused_in_a_sentence_that_walks_round_it():
    """MUTATION: drop the cycle check in resolve.visit and this recurses until Python gives up."""
    _, _, p = F.resolve([{"name": "a", "formula": "b + 1"}, {"name": "b", "formula": "a * 2"}])
    assert p[0]["reason"].startswith("The variables go round in a circle: 'a' depends on 'b', which depends on 'a'.")
    _, _, p = F.resolve([{"name": "a", "formula": "b"}, {"name": "b", "formula": "c"}, {"name": "c", "formula": "a"}])
    assert "'a' depends on 'b', which depends on 'c', which depends on 'a'" in p[0]["reason"]
    _, _, p = F.resolve([{"name": "a", "formula": "a + 1"}])
    assert "'a' depends on itself" in p[0]["reason"]


@pytest.mark.parametrize("variables,fragment", [
    ([{"name": "pi", "value": 3}], "already means"), ([{"name": "min", "value": 3}], "already means"),
    ([{"name": "Wall", "value": 3}], "lower-case"), ([{"name": "a", "value": 1}, {"name": "a", "value": 2}], "both called 'a'"),
    ([{"name": "a", "value": True}], "needs a number or a formula"), ([{"name": "a"}], "needs a number or a formula"),
    ([{"name": "a", "value": float("inf")}], "needs a number"), ([{"name": "a", "value": 1, "code": "x"}], "'code'"),
    ([{"name": "a", "formula": "nope"}], "uses 'nope', which is not a variable"),
    ([{"name": "a", "formula": "__import__('os')"}], "cannot be used in a formula"),
    ([{"name": f"v{i}", "value": i} for i in range(41)], "41 variables; the most is 40"),
    ("wall=2", "must be a list"), ([{"name": "a", "value": 0}, {"name": "b", "formula": "1/a"}], "divides by zero"),
])
def test_bad_variables_are_refused_in_words(variables, fragment):
    _, _, p = F.resolve(variables)
    assert p and fragment in p[0]["reason"], p
