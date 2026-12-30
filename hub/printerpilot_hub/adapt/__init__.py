"""Adapt: read what a model file was prepared for, and prepare it for another printer (docs/SPEC-ADAPT-FLOW.md).

Nothing in this package talks to a printer or fetches anything from a model site. The only outputs are files under
a hub-owned working directory and numbers read back from a real slice.

THREAT MODEL: this guards against accidents (a source printer's start G-code or accelerations reaching a printer
that does not own them, a model too tall for a bed, a colour nobody loaded). It is not a boundary against a
deliberately hostile model file.
"""
