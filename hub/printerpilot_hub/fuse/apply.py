"""Fuse the pieces of a model that stand edge to edge, one colour body at a time, and write a new 3MF.

WHAT IT DOES, in order, for every object the detector flagged:

1. For each flagged colour body, take the pieces that have a neighbour (a piece with none is left exactly as it was),
   build a small bridge across every place two of them nearly meet (``bridge``), and hand the pieces and the bridges to
   the CAD kernel to be fused into solids (``kernel``, in a child process). The pieces themselves are not changed.
2. Write the result as that body's single piece. THE UNION IS WITHIN A COLOUR BODY AND NEVER ACROSS ONE: three bodies in,
   three bodies out, three extruders. Fusing across bodies turned a three-colour paddle into a one-colour plate and a
   wasted plate with it. Every other piece (the other bodies, a negative part that cuts the keyring hole, anything
   painted) is carried over untouched, keeping its extruder.
3. If the kernel cannot do it for an object (a piece that does not close up, a union that joins nothing, a crash, no
   kernel installed), that object falls back to nudging the slicer's own outline compensation instead:
   ``xy_contour_compensation`` 0.2 AND ``xy_hole_compensation`` 0. The two travel together or not at all. Growing every
   outline closes the gaps, but a hole compensation left on top makes every hole 0.5 mm too big (measured: a keyring
   hole 0.25 mm over on each side), so the hole figure is set to 0 in the same breath. This costs detail: raised
   round features on top surfaces fatten. It is written per object, which outranks both the printer preset and the
   project's own settings.

The original file is never edited; a new one is written.

A BUILD ITEM IS A COPY, NOT A PART, AND SO IS A COPY OBJECT. A file can hold the same model several times as separate
objects (the paddle file has four), and each copy carries its OWN part ids in ``model_settings.config``. Anything done for
"the object" must be done for every copy from THAT copy's own data, never from the first one's. Getting this wrong
leaves the later copies with a duplicate part id and a part list that no longer matches their components, which risks
losing their per-part colours.

NOT SILENT. ``Outcome`` says, per object, what was done and what was not, and ``report.describe`` turns it into plain
sentences. A model that needs nothing comes back with ``changed=False`` and no file.

THREAT MODEL: ordinary files and ordinary mistakes. Nothing here talks to a printer.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import uuid
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .. import hostos
from ..cad import interpreter as _interp
from . import bridge, contact, detect
from .pieces import Layout, ObjectPieces, Piece, read_layout

BAND_MM = 0.1                    # how much further than the closest approach still counts as "where they meet"
CONTOUR_COMP_MM = 0.2             # measured: 152 islands at 0, 128 at 0.1, 30 at 0.2
KERNEL_TIMEOUT_S = 180.0
PART_NAME = "Fused pieces"

KernelFn = Callable[[dict[str, Any]], dict[str, Any]]


class FuseError(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass
class BodyOutcome:
    body: str
    pieces_fused: int
    bridges: int                  # places two pieces were joined
    solids_before: int            # pieces and bridges handed to the kernel
    solids_after: int             # separate solids that came out (pieces with no neighbour within reach stay apart)


@dataclass
class ObjectOutcome:
    object_ids: list[str]         # the object and every identical copy of it
    name: str
    method: str                   # "fused" | "compensation" | "none"
    bodies: list[BodyOutcome] = field(default_factory=list)
    reason: str = ""              # why the preferred route was not used, or why nothing was done
    skipped_painted: int = 0      # pieces left alone because their colour lives in their triangles
    skipped_nested: int = 0       # pieces left alone because they sit inside a nested group
    untouched_bodies: list[str] = field(default_factory=list)


@dataclass
class Outcome:
    src: str
    dst: str | None
    objects: list[ObjectOutcome]
    changed: bool

    def to_dict(self) -> dict[str, Any]:
        return {"src": self.src, "dst": self.dst, "changed": self.changed, "objects": [
            {"object_ids": o.object_ids, "name": o.name, "method": o.method, "reason": o.reason,
             "skipped_painted": o.skipped_painted, "skipped_nested": o.skipped_nested,
             "untouched_bodies": o.untouched_bodies,
             "bodies": [b.__dict__ for b in o.bodies]} for o in self.objects]}


# ------------------------------------------------------------------------------------------------ the kernel call
def kernel_python() -> str:
    from ..cad import kernel_pack
    gone = kernel_pack.unavailable()                  # none installed: say why in plain words
    if gone is not None:
        raise FuseError(gone.reason)
    return _interp.interpreter()


def run_kernel(request: dict[str, Any]) -> dict[str, Any]:
    """Run ``kernel.py`` in a child process. Raises ``FuseError`` with a plain reason on any failure to get an answer."""
    kernel = Path(__file__).with_name("kernel.py")
    with tempfile.TemporaryDirectory(prefix="fuse-") as d:
        rq, rs = Path(d) / "request.json", Path(d) / "response.json"
        rq.write_text(json.dumps(request))
        try:
            proc = hostos.run([kernel_python(), str(kernel), str(rq), str(rs)], capture_output=True, text=True,
                              timeout=KERNEL_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            raise FuseError("the design engine took too long to join the pieces") from None
        except OSError:
            raise FuseError("the design engine could not be started") from None
        if not rs.is_file():
            tail = (proc.stderr or "").strip().splitlines()[-1:] or [""]
            if "No module named" in tail[0]:
                raise FuseError("the design engine is not installed on this hub")
            raise FuseError("the design engine stopped before it could answer")
        try:
            return json.loads(rs.read_text())
        except ValueError:
            raise FuseError("the design engine gave an answer I could not read") from None


# ------------------------------------------------------------------------------------------------ planning
@dataclass
class _BodyPlan:
    body: str
    extruder: int | None
    idxs: list[int]                   # piece indexes to fuse
    bridges: list[tuple[list[Any], list[Any]]]   # (vertices, triangles) of each bridge, in object units


def _plan_object(o: ObjectPieces, finding: detect.ObjectFinding) -> tuple[list[_BodyPlan], int, int, list[str]]:
    plans: list[_BodyPlan] = []
    painted = nested = 0
    untouched: list[str] = []
    comp_count: dict[int, int] = {}
    for p in o.pieces:
        if p.comp is not None:
            comp_count[p.comp] = comp_count.get(p.comp, 0) + 1
    reach = detect.REACH_MM / o.mm_per_unit
    step = detect.STEP_MM / o.mm_per_unit
    for b in finding.bodies:
        if not b.at_risk:
            untouched.append(b.body)
            continue
        fusable: set[int] = set()
        for i, j, _g in b.seams:
            for k in (i, j):
                p = o.pieces[k]
                if p.painted:
                    painted += 1
                elif p.comp is not None and comp_count.get(p.comp, 0) > 1:
                    nested += 1
                else:
                    fusable.add(k)
        bridges: list[tuple[list[Any], list[Any]]] = []
        used: set[int] = set()
        for i, j, g in b.seams:
            if i not in fusable or j not in fusable:
                continue
            pi, pj = o.pieces[i], o.pieces[j]
            zone = contact.near_zone(pi, pj, reach, step, BAND_MM / o.mm_per_unit)
            z0 = max(pi.bbox[0][2], pj.bbox[0][2])
            z1 = min(pi.bbox[1][2], pj.bbox[1][2])
            br = bridge.between(zone, z0, z1, o.mm_per_unit) if zone else None
            if br is not None:
                bridges.append(br)
                used.update((i, j))
        if len(used) < 2:
            continue
        plans.append(_BodyPlan(b.body, o.pieces[min(used)].extruder, sorted(used), bridges))
    return plans, painted, nested, untouched


# ------------------------------------------------------------------------------------------------ the 3MF writer
def _num(x: float) -> str:
    return repr(float(x))


def _mesh_object(oid: int, verts: list[Any], faces: list[Any], with_uuid: bool) -> str:
    u = f' p:UUID="{uuid.uuid5(uuid.NAMESPACE_URL, f"printerpilot-fuse/{oid}")}"' if with_uuid else ""
    vx = "".join(f'    <vertex x="{_num(v[0])}" y="{_num(v[1])}" z="{_num(v[2])}"/>\n' for v in verts)
    tr = "".join(f'    <triangle v1="{a}" v2="{b}" v3="{c}"/>\n' for a, b, c in faces)
    return (f'  <object id="{oid}"{u} type="model">\n   <mesh>\n    <vertices>\n{vx}    </vertices>\n'
            f'    <triangles>\n{tr}    </triangles>\n   </mesh>\n  </object>\n')


@dataclass
class _Edit:
    ids: list[str]                                    # every object this edit applies to (identical copies)
    drop_comps: set[int]                              # top-level component indexes replaced by the fused bodies
    drop_shells: set[int]                             # for a one-mesh object: piece indexes replaced
    fused: list[tuple[str, int | None, list[Any], list[Any]]]   # (body, extruder, verts, faces)
    keep_pieces: list[Piece]                          # for a one-mesh object: the shells that stay
    compensation: bool = False
    direct: bool = False


def _block(text: str, tag: str, oid: str, attr: str = "id") -> re.Match[str] | None:
    return re.search(rf'<{tag}\b[^>]*\b{attr}="{re.escape(oid)}"[^>]*?(?:/>|>.*?</{tag}>)', text, re.S)


def _write(src: Path, dst: Path, layout: Layout, edits: list[_Edit], has_p: bool) -> None:
    with zipfile.ZipFile(src) as zin:
        root = _root_name(zin)
        files = {i.filename: (i, zin.read(i.filename)) for i in zin.infolist()}
    model = files[root][1].decode("utf-8")
    ids = [int(x) for x in re.findall(r'<object\b[^>]*\bid="(\d+)"', model)]
    nxt = max(ids or [0]) + 1
    new_objects: list[str] = []
    settings_name = "Metadata/model_settings.config"
    settings = files[settings_name][1].decode("utf-8") if settings_name in files else None
    created_settings = settings is None

    for e in edits:
        fused_refs: list[tuple[int, str, int | None]] = []
        if not e.compensation:
            for body, ext, verts, faces in e.fused:
                new_objects.append(_mesh_object(nxt, verts, faces, has_p))
                fused_refs.append((nxt, body, ext))
                nxt += 1
        keep_ref: int | None = None
        if not e.compensation and e.direct and e.keep_pieces:
            kv: list[Any] = []
            kf: list[Any] = []
            for p in e.keep_pieces:
                base = len(kv)
                kv.extend(p.verts)
                kf.extend((a + base, b + base, c + base) for a, b, c in p.tris)
            new_objects.append(_mesh_object(nxt, kv, kf, has_p))
            keep_ref = nxt
            nxt += 1
        for oid in e.ids:
            if e.compensation:
                continue
            m = _block(model, "object", oid)
            if m is None:
                raise FuseError(f"object {oid} is not in the file's model")
            blk = m.group(0)
            head = re.match(r"<object\b[^>]*>", blk).group(0)            # type: ignore[union-attr]
            if e.direct:
                comps: list[str] = []
                if keep_ref is not None:
                    comps.append(f'<component objectid="{keep_ref}"/>')
            else:
                all_c = re.findall(r"<component\b[^>]*/>", blk)
                comps = [c for n, c in enumerate(all_c) if n not in e.drop_comps]
            kept_count = len(comps)
            for n, (rid, _body, _ext) in enumerate(fused_refs):
                u = f' p:UUID="{uuid.uuid5(uuid.NAMESPACE_URL, f"printerpilot-fuse/{oid}/{rid}")}"' if has_p else ""
                comps.append(f'<component objectid="{rid}"{u}/>')
            body_xml = "\n    ".join(comps)
            new_blk = f"{head}\n   <components>\n    {body_xml}\n   </components>\n  </object>"
            model = model[:m.start()] + new_blk + model[m.end():]
            if settings is not None:
                settings = _edit_settings_parts(settings, oid, layout, e, fused_refs, kept_count)
    for e in edits:
        if e.compensation:
            for oid in e.ids:
                settings = _compensate_settings(settings, oid)
    if new_objects:
        first = re.search(r"<object\b", model)
        if first is None:
            raise FuseError("the model has no objects")
        model = model[:first.start()] + "".join(new_objects).lstrip(" ") + "  " + model[first.start():]
    tmp = dst.with_suffix(dst.suffix + ".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as out:
        for name, (info, data) in files.items():
            if name == root:
                data = model.encode("utf-8")
            elif name == settings_name and settings is not None:
                data = settings.encode("utf-8")
            out.writestr(info, data)
        if created_settings and settings is not None:
            out.writestr(settings_name, settings.encode("utf-8"))
    os.replace(tmp, dst)


def _root_name(z: zipfile.ZipFile) -> str:
    from .. import preview3mf as p3
    return p3._root_model(z)


def _edit_settings_parts(settings: str, oid: str, layout: Layout, e: _Edit,
                         fused_refs: list[tuple[int, str, int | None]], kept_count: int) -> str:
    m = _block(settings, "object", oid)
    if m is None:
        return settings
    blk = m.group(0)
    parts = list(re.finditer(r"<part\b[^>]*?(?:/>|>.*?</part>)", blk, re.S))
    if e.direct:
        if parts:
            raise FuseError("this file stores per-part settings for a one-piece object, which I cannot rewrite safely")
        return settings
    obj = next(o for o in layout.objects if o.id == oid)       # THIS copy's own parts: each copy has its own part ids
    drop = {obj.pieces[i].part for i in range(len(obj.pieces)) if obj.pieces[i].comp in e.drop_comps}
    out = blk
    for pm in reversed(parts):
        pid = re.search(r'\bid="([^"]*)"', pm.group(0))
        if pid and pid.group(1) in drop:
            out = out[:pm.start()] + out[pm.end():]
    new = ""
    for rid, body, ext in fused_refs:
        ex = f'\n      <metadata key="extruder" value="{ext}"/>' if ext is not None else ""
        new += (f'    <part id="{rid}" subtype="normal_part">\n      <metadata key="name" value="{PART_NAME} ({body})"/>'
                f"{ex}\n    </part>\n")
    close = out.rfind("</object>")
    out = out[:close] + new + "  " + out[close:]
    out = re.sub(r'\n\s*\n', "\n", out)
    return settings[:m.start()] + out + settings[m.end():]


def _compensate_settings(settings: str | None, oid: str) -> str:
    keys = (f'    <metadata key="xy_contour_compensation" value="{CONTOUR_COMP_MM}"/>\n'
            f'    <metadata key="xy_hole_compensation" value="0"/>\n')
    if settings is None:
        return f'<?xml version="1.0" encoding="UTF-8"?>\n<config>\n  <object id="{oid}">\n{keys}  </object>\n</config>\n'
    m = _block(settings, "object", oid)
    if m is None:
        close = settings.rfind("</config>")
        return settings[:close] + f'  <object id="{oid}">\n{keys}  </object>\n' + settings[close:]
    blk = m.group(0)
    blk = re.sub(r'\s*<metadata key="xy_(?:contour|hole)_compensation"[^>]*/>', "", blk)
    first = re.search(r"<object\b[^>]*>\n?", blk)
    assert first is not None
    blk = blk[:first.end()] + keys + blk[first.end():]
    return settings[:m.start()] + blk + settings[m.end():]


# ------------------------------------------------------------------------------------------------ the entry point
def fuse_file(src: str | Path, dst: str | Path, *, layout: Layout | None = None, report: detect.Report | None = None,
              kernel: KernelFn | None = None) -> Outcome:
    """Write ``dst`` with every flagged object fused (or, failing that, compensated). Returns what was done.
    ``kernel`` is the function that fuses (default: the child-process kernel); tests hand in a stand-in."""
    src_p, dst_p = Path(src), Path(dst)
    if src_p.suffix.lower() != ".3mf":
        raise FuseError("I can only rewrite 3MF files. Export this model as a 3MF and try again.")
    layout = layout or read_layout(src_p)
    report = report or detect.inspect(layout)
    kernel = kernel or run_kernel
    by_id = {o.id: o for o in layout.objects}
    has_p = 'xmlns:p="' in _head(src_p)
    outcomes: list[ObjectOutcome] = []
    edits: list[_Edit] = []
    requests: list[tuple[ObjectOutcome, detect.ObjectFinding, ObjectPieces, list[_BodyPlan], int, int]] = []

    for f in report.objects:
        o = by_id[f.object_id]
        ids = [f.object_id, *f.same_as]
        out = ObjectOutcome(ids, f.name, "none")
        outcomes.append(out)
        if not f.at_risk:
            continue
        plans, painted, nested, untouched = _plan_object(o, f)
        out.skipped_painted, out.skipped_nested, out.untouched_bodies = painted, nested, untouched
        if not plans:
            out.reason = "the pieces that touch are painted or grouped in a way I will not rebuild"
            _compensate(out, edits, ids)
            continue
        requests.append((out, f, o, plans, painted, nested))

    if requests:
        body_reqs: list[dict[str, Any]] = []
        for out, f, o, plans, _p, _n in requests:
            for pl in plans:
                body_reqs.append({"id": f"{f.object_id}|{pl.body}", "meshes": [
                    {"v": [list(v) for v in o.pieces[k].verts], "f": [list(t) for t in o.pieces[k].tris]}
                    for k in pl.idxs] + [{"v": [list(v) for v in bv], "f": [list(t) for t in bf]} for bv, bf in pl.bridges]})
        try:
            resp = kernel({"bodies": body_reqs})
            answers = {b["id"]: b for b in resp.get("bodies", [])}
            kernel_err = ""
        except FuseError as e:
            answers, kernel_err = {}, e.reason
        for out, f, o, plans, _p, _n in requests:
            ids = [f.object_id, *f.same_as]
            fused: list[tuple[str, int | None, list[Any], list[Any]]] = []
            done: list[BodyOutcome] = []
            why = kernel_err
            for pl in plans:
                a = answers.get(f"{f.object_id}|{pl.body}")
                if a is None:
                    why = why or "the design engine did not answer for this part"
                    break
                if not a.get("ok"):
                    why = f"a piece would not fuse ({a.get('error', 'unknown')})"
                    break
                if not (a["solids_out"] < a["solids_in"]) or a["volume_out"] <= 0 or not a["f"]:
                    why = "the pieces did not join up even with bridges between them"
                    break
                fused.append((pl.body, pl.extruder, a["v"], a["f"]))
                done.append(BodyOutcome(pl.body, len(pl.idxs), len(pl.bridges), a["solids_in"], a["solids_out"]))
            if why or len(fused) != len(plans):
                out.reason = why or "the fuse did not complete"
                _compensate(out, edits, ids)
                continue
            drop_c = {o.pieces[k].comp for pl in plans for k in pl.idxs if o.pieces[k].comp is not None}
            drop_s = {k for pl in plans for k in pl.idxs if o.pieces[k].comp is None}
            keep = [p for p in o.pieces if o.direct_mesh and p.index not in drop_s]
            edits.append(_Edit(ids, drop_c, drop_s, fused, keep, direct=o.direct_mesh))   # type: ignore[arg-type]
            out.method, out.bodies = "fused", done

    if not edits:
        return Outcome(str(src_p), None, outcomes, False)
    try:
        _write(src_p, dst_p, layout, edits, has_p)
    except FuseError as e:
        # The rewrite itself refused: every edit that needed it becomes compensation, which only touches settings.
        for ed in edits:
            ed.compensation, ed.fused = True, []
        for out in outcomes:
            if out.method == "fused":
                out.method, out.bodies, out.reason = "compensation", [], e.reason
        _write(src_p, dst_p, layout, edits, has_p)
    return Outcome(str(src_p), str(dst_p), outcomes, True)


def _compensate(out: ObjectOutcome, edits: list[_Edit], ids: list[str]) -> None:
    out.method = "compensation"
    edits.append(_Edit(ids, set(), set(), [], [], compensation=True))


def _head(p: Path) -> str:
    with zipfile.ZipFile(p) as z:
        return z.read(_root_name(z))[:4000].decode("utf-8", "replace")
