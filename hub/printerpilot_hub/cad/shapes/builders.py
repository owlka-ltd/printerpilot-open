"""Every shape's builder, registered. Imports the kernel: only ``cad.builder`` and the worker import this."""
from __future__ import annotations

from typing import Any

from . import build_basic, build_flat, build_home, build_mech, build_round, build_sketch  # noqa: F401  (importing registers the builders)
from .kit import REGISTRY, ShapeError, one_piece, settle
from .catalogue import CATALOGUE


def build_shape(shape_id: str, params: dict[str, Any]) -> Any:
    """The solid for a catalogue entry, resting on z = 0 and centred on the middle of its footprint."""
    shape = CATALOGUE.by_id[shape_id]
    solid = REGISTRY[shape_id](params)
    return settle(one_piece(solid, f"The {shape.name.lower()}"))
