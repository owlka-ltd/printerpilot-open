"""Variables and formulas that drive a design's numbers: one number changes the whole part (CAD slice M4-1).

A design may carry, at the TOP LEVEL only,

  "variables": [{"name": "wall", "value": 2}, {"name": "width", "formula": "pen_d*3 + 2*wall"}],
  "links": {"tray1.wall": "wall", "tray1.size.0": "width", "base.sketch.d1": "width/2"}

``schema.parse`` resolves the variables, works out each link and writes the resulting NUMBER into the linked field before
any range is checked, so every step field still holds a plain number and the builder, an older phone and the Mac read the
part exactly as they always have.

WHY THIS IS NOT "AN EXPRESSION FIELD". ``schema.py`` promises that no field carries something we run. A formula here is
never run: it is cut into tokens by one regular expression that accepts only numbers, lower-case names, ``+ - * / ^ ( ) ,``
and whitespace; a hand-written recursive-descent parser turns those into a tuple tree; and a 30-line tree walker does the
arithmetic. There is no ``eval``, ``compile``, ``ast`` or attribute lookup anywhere, the only names are the design's own
variables, ``pi`` and the functions in ``FUNCTIONS``, and every input is bounded (``MAX_CHARS``, ``MAX_DEPTH``,
``MAX_VARIABLES``) so the worst case is measured. A string, a dot, a quote, an underscore-led name or ``**`` cannot get
past the tokenizer or the grammar (``test_cad_formula.py`` fuzzes it).

THREAT MODEL. Accidents: a typo, a variable that refers to itself, a division by a number that became 0. Every one is
refused in a plain sentence naming the variable or the link.
"""
from __future__ import annotations

import math
import re
from typing import Any, Callable

MAX_CHARS = 120
MAX_DEPTH = 20
MAX_VARIABLES = 40
MAX_LINKS = 200
MAX_ABS = 100_000.0          # a variable or a link: nothing a desk printer makes is 100 m across; bigger is a typo or a runaway
MAX_STEP_ABS = 1e12          # a number part-way through working one out (an area, say) may be bigger than that
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")      # the same shape as a step id (schema.ID_RE)

_TOKEN_RE = re.compile(r"\s*(?:(?P<num>(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)|(?P<name>[a-z][a-z0-9_]*)|(?P<op>[-+*/^(),]))")


def _deg(fn: Callable[[float], float]) -> Callable[[float], float]:
    return lambda x: fn(math.radians(x))


def _round(x: float, digits: float = 0) -> float:
    if digits != int(digits) or not 0 <= digits <= 9:
        raise FormulaError("round can keep 0 to 9 decimal places, as a whole number.")
    return float(round(x, int(digits)))


def _sqrt(x: float) -> float:
    if x < 0:
        raise FormulaError(f"sqrt of a negative number ({x:g}) has no answer.")
    return math.sqrt(x)


# name -> (smallest argument count, largest (None: any), function)
FUNCTIONS: dict[str, tuple[int, int | None, Callable[..., float]]] = {
    "min": (1, None, min), "max": (1, None, max), "abs": (1, 1, abs), "round": (1, 2, _round),
    "floor": (1, 1, lambda x: float(math.floor(x))), "ceil": (1, 1, lambda x: float(math.ceil(x))),
    "sqrt": (1, 1, _sqrt), "sin": (1, 1, _deg(math.sin)), "cos": (1, 1, _deg(math.cos)), "tan": (1, 1, _deg(math.tan)),
}
CONSTANTS = {"pi": math.pi}
RESERVED = frozenset(FUNCTIONS) | frozenset(CONSTANTS)


class FormulaError(ValueError):
    """A formula that cannot be read or worked out, in a plain sentence."""


# ------------------------------------------------------------------------------------------------------------ reading
def tokenize(src: Any) -> list[tuple[str, Any]]:
    if not isinstance(src, str):
        raise FormulaError("A formula must be written as text, like 'width/2 + wall'.")
    if not src.strip():
        raise FormulaError("The formula is empty.")
    if len(src) > MAX_CHARS:
        raise FormulaError(f"The formula is {len(src)} characters long; the most is {MAX_CHARS}.")
    out: list[tuple[str, Any]] = []
    pos = 0
    while pos < len(src):
        if src[pos:].strip() == "":
            break
        m = _TOKEN_RE.match(src, pos)
        if m is None or m.end() == pos:
            ch = src[pos:].lstrip()[:1]
            raise FormulaError(f"'{ch}' cannot be used in a formula: only numbers, names, + - * / ^, brackets and commas.")
        if m.group("num") is not None:
            out.append(("num", float(m.group("num"))))
        elif m.group("name") is not None:
            name = m.group("name")
            if len(name) > 32:
                raise FormulaError(f"The name '{name[:32]}...' is too long; names are up to 32 characters.")
            out.append(("name", name))
        else:
            out.append(("op", m.group("op")))
        pos = m.end()
    return out


class _Parser:
    def __init__(self, toks: list[tuple[str, Any]]):
        self.toks, self.i, self.depth = toks, 0, 0

    def peek(self) -> tuple[str, Any] | None:
        return self.toks[self.i] if self.i < len(self.toks) else None

    def take(self) -> tuple[str, Any]:
        t = self.peek()
        if t is None:
            raise FormulaError("The formula stops in the middle: something is missing at the end.")
        self.i += 1
        return t

    def is_op(self, *ops: str) -> bool:
        t = self.peek()
        return t is not None and t[0] == "op" and t[1] in ops

    def deeper(self) -> None:
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise FormulaError(f"The formula is nested more than {MAX_DEPTH} deep; split it into variables.")

    def expr(self) -> tuple:
        node = self.term()
        while self.is_op("+", "-"):
            op = self.take()[1]
            node = ("bin", op, node, self.term())
        return node

    def term(self) -> tuple:
        node = self.unary()
        while self.is_op("*", "/"):
            op = self.take()[1]
            node = ("bin", op, node, self.unary())
        return node

    def unary(self) -> tuple:
        if self.is_op("+", "-"):
            op = self.take()[1]
            self.deeper()
            inner = self.unary()
            self.depth -= 1
            return ("neg", inner) if op == "-" else inner
        return self.power()

    def power(self) -> tuple:
        base = self.atom()
        if self.is_op("^"):
            self.take()
            self.deeper()
            exp = self.unary()               # right-associative: 2^3^2 is 2^(3^2)
            self.depth -= 1
            return ("bin", "^", base, exp)
        return base

    def atom(self) -> tuple:
        kind, val = self.take()
        if kind == "num":
            return ("num", val)
        if kind == "name":
            if self.is_op("("):
                if val not in FUNCTIONS:
                    raise FormulaError(f"'{val}' is not something a formula can use like that. It can use: "
                                       f"{', '.join(FUNCTIONS)}.")
                self.take()
                self.deeper()
                args = [self.expr()]
                while self.is_op(","):
                    self.take()
                    args.append(self.expr())
                if not self.is_op(")"):
                    raise FormulaError(f"A bracket after {val}( is never closed.")
                self.take()
                self.depth -= 1
                lo, hi, _ = FUNCTIONS[val]
                if len(args) < lo or (hi is not None and len(args) > hi):
                    want = f"{lo}" if lo == hi else f"{lo} or more" if hi is None else f"{lo} to {hi}"
                    raise FormulaError(f"{val} takes {want} number{'s' if want != '1' else ''}, not {len(args)}.")
                return ("call", val, tuple(args))
            if val in FUNCTIONS:
                raise FormulaError(f"{val} needs brackets, like {val}(x).")
            return ("var", val)
        if kind == "op" and val == "(":
            self.deeper()
            node = self.expr()
            if not self.is_op(")"):
                raise FormulaError("A bracket is opened and never closed.")
            self.take()
            self.depth -= 1
            return node
        raise FormulaError(f"'{val}' is in the wrong place." if val != ")" else "A number or a name is missing before ')'.")


def parse(src: Any) -> tuple:
    """Text -> a tuple tree. Raises FormulaError in words."""
    p = _Parser(tokenize(src))
    node = p.expr()
    t = p.peek()
    if t is not None:
        if t[0] == "op":
            raise FormulaError(f"'{t[1]}' is in the wrong place." if t[1] != ")"
                               else "A bracket is closed that was never opened.")
        shown = f"{t[1]:g}" if t[0] == "num" else t[1]
        raise FormulaError(f"'{shown}' is in the wrong place: is an operator such as * missing?")
    return node


def names(node: tuple) -> set[str]:
    """The variables a tree uses (pi is a constant, not a variable)."""
    if node[0] == "var":
        return set() if node[1] in CONSTANTS else {node[1]}
    if node[0] == "num":
        return set()
    if node[0] == "neg":
        return names(node[1])
    if node[0] == "bin":
        return names(node[2]) | names(node[3])
    return set().union(*(names(a) for a in node[2]))


def _finite(x: float) -> float:
    if not isinstance(x, float) or not math.isfinite(x):
        raise FormulaError("The answer is too big to be a measurement.")
    if abs(x) > MAX_STEP_ABS:
        raise FormulaError("The answer is too big to be a measurement.")
    return x


def final(x: float) -> float:
    """A finished answer: bounded, and rounded to a nanometre so 0.1*3 is 0.3 and 12/4 counts as a whole number."""
    if abs(x) > MAX_ABS:
        raise FormulaError(f"The answer, {x:g}, is bigger than {MAX_ABS:g}, which is no size a printer makes.")
    return round(x, 9) + 0.0


def evaluate(node: tuple, env: dict[str, float]) -> float:
    k = node[0]
    if k == "num":
        return _finite(float(node[1]))
    if k == "var":
        if node[1] in CONSTANTS:
            return CONSTANTS[node[1]]
        if node[1] not in env:
            raise FormulaError(f"'{node[1]}' is not a variable in this design.")
        return env[node[1]]
    if k == "neg":
        return -evaluate(node[1], env)
    if k == "bin":
        a, b = evaluate(node[2], env), evaluate(node[3], env)
        op = node[1]
        try:
            if op == "+":
                return _finite(a + b)
            if op == "-":
                return _finite(a - b)
            if op == "*":
                return _finite(a * b)
            if op == "/":
                if b == 0:
                    raise FormulaError("It divides by zero.")
                return _finite(a / b)
            return _finite(float(math.pow(a, b)))
        except OverflowError:
            raise FormulaError("The answer is too big to be a measurement.") from None
        except ValueError as e:
            if isinstance(e, FormulaError):
                raise
            raise FormulaError(f"{a:g} ^ {b:g} has no ordinary answer.") from None
    args = [evaluate(a, env) for a in node[2]]
    try:
        return _finite(float(FUNCTIONS[node[1]][2](*args)))
    except (OverflowError, ValueError) as e:
        if isinstance(e, FormulaError):
            raise
        raise FormulaError(f"{node[1]} of {', '.join(f'{a:g}' for a in args)} has no ordinary answer.") from None


def lower_first(e: Exception) -> str:
    t = str(e)
    return t[:1].lower() + t[1:]


def value_of(src: Any, env: dict[str, float]) -> float:
    return final(evaluate(parse(src), env))


# ------------------------------------------------------------------------------------------------------------ variables
def _cycle_words(path: list[str]) -> str:
    """['a', 'b', 'a'] -> "'a' depends on 'b', which depends on 'a'"."""
    words = f"'{path[0]}' depends on '{path[1]}'"
    for n in path[2:]:
        words += f", which depends on '{n}'"
    return words if len(path) > 2 else f"'{path[0]}' depends on itself"


def resolve(variables: Any) -> tuple[list[dict[str, Any]], dict[str, float], list[dict[str, str]]]:
    """Check and work out a design's variables.

    -> (normalised list, {name: value}, problems). The normalised list keeps the document's order: a plain number is
    ``{"name", "value"}``, a formula is ``{"name", "formula", "value"}`` with ``value`` the number it works out to (so an
    app that only reads numbers can still show it). Problems carry ``path`` "variables" or "variables.<name>"."""
    problems: list[dict[str, str]] = []

    def bad(path: str, msg: str) -> None:
        problems.append({"path": path, "reason": msg})

    if variables is None:
        return [], {}, []
    if not isinstance(variables, list):
        bad("variables", "The variables must be a list, each with a name and a value or a formula.")
        return [], {}, problems
    if len(variables) > MAX_VARIABLES:
        bad("variables", f"The design has {len(variables)} variables; the most is {MAX_VARIABLES}.")
        return [], {}, problems
    order: list[str] = []
    plain: dict[str, float] = {}
    trees: dict[str, tuple] = {}
    texts: dict[str, str] = {}
    for i, v in enumerate(variables):
        if not isinstance(v, dict) or not isinstance(v.get("name"), str):
            bad("variables", f"Variable {i + 1} needs a name.")
            continue
        n = v["name"]
        path = f"variables.{n}" if NAME_RE.match(n) else "variables"
        if not NAME_RE.match(n):
            bad(path, f"Variable {i + 1}: a name is lower-case letters, digits and underscores, starting with a letter, up "
                "to 32 long.")
            continue
        if n in RESERVED:
            bad(path, f"The variable '{n}' has the name of something a formula already means ({n}); pick another name.")
            continue
        if n in plain or n in trees:
            bad(path, f"Two variables are both called '{n}'.")
            continue
        extra = sorted(set(v) - {"name", "value", "formula"})
        if extra:
            bad(path, f"The variable '{n}': I do not know what '{extra[0]}' means for a variable.")
            continue
        if v.get("formula") is not None:
            try:
                trees[n] = parse(v["formula"])
                texts[n] = v["formula"].strip()
            except FormulaError as e:
                bad(path, f"The variable '{n}': {lower_first(e)}")
                continue
        else:
            x = v.get("value")
            if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x):
                bad(path, f"The variable '{n}' needs a number or a formula.")
                continue
            if abs(x) > MAX_ABS:
                bad(path, f"The variable '{n}' is {x:g}, bigger than {MAX_ABS:g}, which is no size a printer makes.")
                continue
            plain[n] = float(x)
        order.append(n)
    known = set(order)
    for n, t in trees.items():
        missing = sorted(names(t) - known)
        if missing:
            bad(f"variables.{n}", f"The variable '{n}' uses '{missing[0]}', which is not a variable in this design.")
    if problems:
        return [], {}, problems
    # Depth-first in document order, so the first cycle reported is the one a reader meets first.
    values = dict(plain)
    state: dict[str, int] = {}                 # 1 visiting, 2 done

    def visit(n: str, stack: list[str]) -> None:
        if state.get(n) == 2 or n in plain:
            return
        if state.get(n) == 1:
            loop = stack[stack.index(n):] + [n]
            raise _Cycle(loop)
        state[n] = 1
        for m in sorted(names(trees[n]), key=order.index):
            visit(m, stack + [n])
        try:
            values[n] = final(evaluate(trees[n], values))
        except FormulaError as e:
            raise _Bad(n, f"The variable '{n}' ({texts[n]}): {lower_first(e)}") from None
        state[n] = 2

    for n in order:
        try:
            visit(n, [])
        except _Cycle as c:
            bad(f"variables.{c.loop[0]}", f"The variables go round in a circle: {_cycle_words(c.loop)}. One of them "
                "needs a number instead of a formula.")
            return [], {}, problems
        except _Bad as b:
            bad(f"variables.{b.name}", b.msg)
            return [], {}, problems
    out = [({"name": n, "formula": texts[n], "value": values[n]} if n in trees else {"name": n, "value": values[n]})
           for n in order]
    return out, values, []


class _Cycle(Exception):
    def __init__(self, loop: list[str]):
        self.loop = loop


class _Bad(Exception):
    def __init__(self, name: str, msg: str):
        self.name, self.msg = name, msg
