"""The ``hole`` step on a design that STARTS FROM A MODEL (a mesh), through the real service and worker, measured on the
exported STL with code that shares nothing with the builder (``mesh_helpers.solid_facts``)."""
import math
from pathlib import Path

import pytest

import cad_helpers as H
import mesh_helpers as MH
from cad_helpers import A1_BED
from printerpilot_hub.cad.service import CadError, CadService

H.require_kernel(module_level=True)
_WORKER = H.SyncWorkerKernel(MH.require_mesh_tools())


class Library:
    def __init__(self, **files: Path):
        self.files = files

    def __call__(self, mid: str):
        return self.files[mid], self.files[mid].name


async def test_an_insert_hole_in_a_model_and_a_refusal(tmp_path):
    """MUTATION: drop the ``hole`` branch from ``_build_on_mesh`` -> the step is not built (it falls to the shape path and
    fails); skip ``_check_hole`` there -> the too-deep hole is built instead of refused."""
    cube = MH.write_stl(tmp_path / "Cube.stl", *MH.cube(20.0, at=(40.0, 50.0, 3.0)))
    svc = CadService(tmp_path / "cad", _WORKER, bed_lookup=lambda e: (A1_BED, None), model_file=Library(c1=cube))
    try:
        rev = await svc.create_design({"from_model": "c1"}, None)
        holed = await svc.revise(rev["design"], {"change": {"type": "add", "ops": [
            {"id": "h", "op": "hole", "size": "M3", "fit": "heat-set insert", "face": "top"}]}}, None)
        p, _ = svc.export_file(holed["design"], holed["revision"], "stl")
        facts = MH.solid_facts(p)
        assert facts["closed"] and 8000.0 - facts["volume"] == pytest.approx(math.pi * 2.0 ** 2 * 6.0, rel=0.01)
        with pytest.raises(CadError) as e:
            await svc.revise(rev["design"], {"change": {"type": "add", "ops": [
                {"id": "h2", "op": "hole", "size": "M3", "face": "top", "depth": 25}]}}, None)
        assert "would break out of the part" in e.value.reason
    finally:
        await svc.close()


async def test_a_printed_thread_in_a_model(tmp_path):
    """The printed thread goes through the mesh path too (the part's thickness measured with manifold3d). MUTATION: drop
    ``_thickness`` from ``_mesh_hole`` -> "the part's thickness along the hole was not measured" instead of a thread."""
    cube = MH.write_stl(tmp_path / "Cube.stl", *MH.cube(20.0, at=(40.0, 50.0, 3.0)))
    svc = CadService(tmp_path / "cad", _WORKER, bed_lookup=lambda e: (A1_BED, None), model_file=Library(c1=cube))
    try:
        rev = await svc.create_design({"from_model": "c1"}, None)
        holed = await svc.revise(rev["design"], {"change": {"type": "add", "ops": [
            {"id": "h", "op": "hole", "size": "M8", "fit": "printed thread", "face": "top"}]}}, None)
        p, _ = svc.export_file(holed["design"], holed["revision"], "stl")
        facts = MH.solid_facts(p)
        removed = 8000.0 - facts["volume"]
        assert facts["closed"] and math.pi * 3.6 ** 2 * 20 < removed < math.pi * 4.6 ** 2 * 20, removed
    finally:
        await svc.close()
