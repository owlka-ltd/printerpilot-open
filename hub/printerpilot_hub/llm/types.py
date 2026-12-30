"""Typed documents crossing the LLM seam.

SAFETY PROPERTY: no field of any RETURN type (Proposal, SettingEdit, DroppedEdit, Verdict) can carry G-code, a shell
string, a file path or a printer command. `SettingEdit.value` is a scalar that has been checked against the caller's
allowed set: a string only if it is one of an enumerated choice list, or the caller marked that one setting kind "text"
(a setting whose value is a script or a note). The caller then shows the whole value to the customer and, for a script,
holds it for a confirmation. A test pins this; adding such a field is a design error, not a shortcut.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

Scalar = float | int | bool | str


@dataclass(frozen=True)
class AllowedSpec:
    """What the caller will accept for one setting key."""
    kind: str                       # "int" | "number" | "number_or_percent" | "bool" | "choice" | "text"
    minimum: float | None = None
    maximum: float | None = None
    choices: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"kind": self.kind}
        if self.minimum is not None:
            d["min"] = self.minimum
        if self.maximum is not None:
            d["max"] = self.maximum
        if self.choices:
            d["choices"] = list(self.choices)
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "AllowedSpec":
        return cls(kind=str(d["kind"]), minimum=d.get("min"), maximum=d.get("max"),
                   choices=tuple(str(c) for c in d.get("choices", ())))


@dataclass
class Context:
    """Built by the CALLER. The llm package never reaches into the hub to gather anything."""
    printer: dict[str, Any] = field(default_factory=dict)
    settings: dict[str, Scalar] = field(default_factory=dict)
    allowed: dict[str, AllowedSpec] = field(default_factory=dict)
    risk_findings: list[dict[str, Any]] = field(default_factory=list)
    ledger: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"printer": self.printer, "settings": self.settings,
                "allowed": {k: v.to_dict() for k, v in self.allowed.items()},
                "risk_findings": self.risk_findings, "ledger": self.ledger}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Context":
        return cls(printer=dict(d.get("printer", {})), settings=dict(d.get("settings", {})),
                   allowed={k: AllowedSpec.from_dict(v) for k, v in d.get("allowed", {}).items()},
                   risk_findings=list(d.get("risk_findings", [])), ledger=list(d.get("ledger", [])))


@dataclass(frozen=True)
class SettingEdit:
    key: str
    value: Scalar
    why: str


@dataclass(frozen=True)
class DroppedEdit:
    """An edit the model asked for that the seam refused. `proposed` is display text only."""
    key: str
    proposed: str
    reason: str


@dataclass
class Proposal:
    edits: list[SettingEdit] = field(default_factory=list)
    rationale: str = ""
    confidence: float = 0.0
    refused: str | None = None
    dropped: list[DroppedEdit] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"edits": [{"key": e.key, "value": e.value, "why": e.why} for e in self.edits],
                "rationale": self.rationale, "confidence": self.confidence, "refused": self.refused,
                "dropped": [{"key": d.key, "proposed": d.proposed, "reason": d.reason} for d in self.dropped]}


@dataclass(frozen=True)
class JudgeQuestion:
    """A typed question about a photo. The answer must be one of `options`."""
    question: str
    options: tuple[str, ...] = ("yes", "no")


@dataclass(frozen=True)
class Verdict:
    answer: str                     # one of the question's options, or "unsure"
    confidence: float
    rationale: str
