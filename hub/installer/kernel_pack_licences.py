#!/usr/bin/env python3
"""Assemble the licence material that must travel WITH the bundled design kernel. Run by build_cad_kernel.sh against the staged kernel.

    kernel_pack_licences.py <pack_root> [--source-url URL]

Writes ``<pack_root>/LICENCES/``:
  NOTICES.md        what is in the pack, who made it, and the licence each part CLAIMS, from the pack's own metadata
  OCCT/             the LGPL-2.1 text and the Open CASCADE exception, copied from upstream (hub/installer/kernel-pack-licences/)
  packages/         every licence / notice file that the Python packages themselves ship
  SOURCES.md        the written offer: where the source for the replaceable libraries is

THIS ASSEMBLES; IT DOES NOT DECIDE. It states no legal conclusion. What it cannot establish it says it cannot: a licence a
package declares is a claim in that package's metadata, and the "upstream's usual licence" column for the native libraries
is a pointer for whoever does the legal read, NOT a finding about the copies built into these wheels.
"""
from __future__ import annotations

import argparse
import email.parser
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OCCT_DIR = HERE / "kernel-pack-licences"
LICENCE_GLOBS = ("LICEN[CS]E*", "COPYING*", "NOTICE*", "AUTHORS*", "COPYRIGHT*")

# Native libraries seen inside the wheels' .dylibs folders. The right-hand side is what the upstream project is generally
# published under, as a pointer. It was NOT checked against the build inside each wheel (the wheels ship no texts for them).
UPSTREAM_USUAL = [
    ("libTK", "Open CASCADE Technology: LGPL-2.1 with the Open CASCADE exception (text in OCCT/)"),
    ("libfreeimage", "FreeImage: published by its authors under a CHOICE of licences, including GPL versions and the FreeImage "
                     "Public License. UNCHECKED which applies to this build. FLAGGED."),
    ("libraw", "LibRaw: published under a choice of LGPL-2.1 or CDDL-1.0. UNCHECKED for this build. FLAGGED."),
    ("libjpegxr", "jxrlib: BSD-style"), ("libjxrglue", "jxrlib: BSD-style"),
    ("libOpenEXR", "OpenEXR: BSD-3-Clause"), ("libIlm", "OpenEXR: BSD-3-Clause"), ("libIex", "OpenEXR: BSD-3-Clause"),
    ("libImath", "Imath: BSD-3-Clause"),
    ("liblcms2", "Little CMS: MIT"), ("libwebp", "libwebp: BSD-3-Clause"), ("libsharpyuv", "libwebp: BSD-3-Clause"),
    ("libtiff", "libtiff: BSD-style"), ("libjpeg", "libjpeg-turbo: IJG / BSD-style / zlib"),
    ("libopenjp2", "OpenJPEG: BSD-2-Clause"), ("libopenjph", "OpenJPH: BSD-2-Clause"), ("libLerc", "LERC: Apache-2.0"),
    ("libdeflate", "libdeflate: MIT"), ("libzstd", "zstd: BSD-3-Clause (also offered under GPL-2.0)"),
    ("libfmt", "{fmt}: MIT"), ("libpng", "libpng: libpng licence (permissive)"), ("libfreetype", "FreeType: FreeType Licence or GPL-2.0"),
    ("libc++", "LLVM libc++: Apache-2.0 with LLVM exception"), ("libz", "zlib: zlib licence"), ("liblzma", "XZ Utils: public domain / 0BSD"),
    ("libgcc_s", "GCC runtime: GPL-3.0 with the GCC Runtime Library Exception"), ("libgfortran", "GCC runtime: GPL-3.0 with the GCC Runtime Library Exception"),
    ("libquadmath", "GCC runtime: LGPL-2.1 or later"), ("libomp", "LLVM OpenMP: Apache-2.0 with LLVM exception"),
    ("libXau", "X.Org: MIT-style"), ("libxcb", "X.Org: MIT-style"), ("libavif", "libavif: BSD-2-Clause"),
    ("libbrotli", "Brotli: MIT"), ("libharfbuzz", "HarfBuzz: MIT-style"), ("lib3mf", "lib3mf: BSD-2-Clause"),
]
FLAGS = ("FLAGGED",)


def _usual(libname: str) -> str:
    for prefix, text in UPSTREAM_USUAL:
        if libname.startswith(prefix):
            return text
    return "not identified"


def _site_packages(root: Path) -> list[Path]:
    return sorted(root.glob("lib/python3*/site-packages")) + sorted(root.glob("Lib/site-packages"))    # Mac pack, Windows pack


def _meta(dist_info: Path) -> dict[str, str]:
    try:
        msg = email.parser.Parser().parsestr((dist_info / "METADATA").read_text(encoding="utf-8", errors="replace"), headersonly=True)
    except OSError:
        return {}
    classifiers = [c.split("::")[-1].strip() for c in msg.get_all("Classifier", []) if c.startswith("License ::")]
    lic_field = (msg.get("License") or "").strip()
    licence = msg.get("License-Expression") or (lic_field.splitlines()[0] if lic_field else "")
    return {"name": msg.get("Name", dist_info.name), "version": msg.get("Version", "?"), "licence": (licence or "").strip()[:80],
            "classifiers": "; ".join(classifiers), "home": msg.get("Home-page") or next(
                (v.split(",", 1)[-1].strip() for v in msg.get_all("Project-URL", []) if v.lower().startswith(("homepage", "source", "repository"))), "")}


def _licence_files(dist_info: Path) -> list[Path]:
    found: list[Path] = []
    for sub in (dist_info, dist_info / "licenses", dist_info / "license_files"):
        if not sub.is_dir():
            continue
        for g in LICENCE_GLOBS:
            found += [p for p in sub.rglob(g) if p.is_file()]
    return sorted(set(found))


def assemble(root: Path, source_url: str) -> dict[str, int]:
    out = root / "LICENCES"
    if out.exists():
        shutil.rmtree(out)
    (out / "OCCT").mkdir(parents=True)
    (out / "packages").mkdir()
    for f in OCCT_DIR.glob("*.txt"):
        shutil.copy2(f, out / "OCCT" / f.name)
    rows, missing_text, undeclared = [], [], []
    for sp in _site_packages(root):
        for di in sorted(sp.glob("*.dist-info")):
            m = _meta(di)
            files = _licence_files(di)
            tag = f"{m.get('name', di.name)}-{m.get('version', '?')}"
            for f in files:
                dest = out / "packages" / tag / f.relative_to(di)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, dest)
            declared = m.get("licence") or m.get("classifiers") or ""
            if not declared:
                undeclared.append(tag)
            if not files:
                missing_text.append(tag)
            rows.append((m.get("name", di.name), m.get("version", "?"), declared or "NOT DECLARED", len(files), m.get("home", "")))
    libs = []
    for sp in _site_packages(root):
        for d in sorted(sp.rglob("*.dylib")) + sorted(sp.rglob("*.so")) + sorted(sp.rglob("*.dll")):
            rel = d.relative_to(sp)
            libs.append((rel.parts[0], d.name, d.stat().st_size))
    flagged = [(pkg, name) for pkg, name, _ in libs if any(f in _usual(name) for f in FLAGS)]

    md = ["# Notices for the PrinterPilot design tools", "",
          "This folder is part of the design tools that the PrinterPilot installer puts on your Mac. It lists what the pack contains,",
          "where the licence texts that came with each part are, and where the source for the replaceable libraries can be had.",
          "It was assembled by machine from the pack's own metadata. It is a record of what is there, and is not a legal opinion.", "",
          "## The geometry core (Open CASCADE Technology)", "",
          "The pack contains Open CASCADE Technology (OCCT) 8.0.1, as shared libraries (`OCP/.dylibs/libTK*.dylib`) wrapped for Python by",
          "`cadquery-ocp`. OCCT is published under the GNU Lesser General Public License 2.1 with the Open CASCADE exception. Both texts",
          "are in `OCCT/`. The libraries are separate files, not compiled into PrinterPilot's own program, and they live outside any",
          "signed application bundle (the installer copies them into PrinterPilot's data folder), so they can be replaced by putting others in the same place.", "",
          "The Python wrapper (`cadquery-ocp-novtk`) declares Apache-2.0 in its metadata, which covers the wrapper, not OCCT. The wheel",
          "ships no OCCT licence text of its own; the texts in `OCCT/` were copied from the upstream OCCT 8.0.1 source tree.", "",
          "## Native libraries inside the pack, and what is NOT established", "",
          "The wheels bundle the native libraries below and ship no licence text for most of them. The right-hand column is what the",
          "upstream project is generally published under; **it was not checked against the copy built into these wheels.**", "",
          "| package | library | size | upstream's usual licence (unchecked for this build) |", "|---|---|---|---|"]
    seen = set()
    tk = [(pkg, name, size) for pkg, name, size in libs if name.startswith("libTK")]
    if tk:                                         # ~50 OCCT toolkit libraries: one row, not fifty
        md.append(f"| {tk[0][0]} | libTK*.dylib ({len(tk)} files) | {sum(t[2] for t in tk) // 1024} KB | {_usual('libTK')} |")
    for pkg, name, size in libs:
        if name.endswith(".so") or name.startswith("libTK") or (pkg, name) in seen:
            continue
        seen.add((pkg, name))
        md.append(f"| {pkg} | {name} | {size // 1024} KB | {_usual(name)} |")
    seen |= {(p_, n_) for p_, n_, _ in tk}
    md += ["", f"**Flagged for a legal read (published under more than one licence, or with copyleft terms): "
               f"{', '.join(sorted({n for _, n in flagged})) or 'none'}.**", "",
           "## Python packages", "", "| package | version | licence the package declares | licence files copied | home |", "|---|---|---|---|---|"]
    for n, v, lic, k, home in sorted(rows, key=lambda r: r[0].lower()):
        md.append(f"| {n} | {v} | {lic} | {k} | {home} |")
    md += ["", f"Packages declaring NO licence in their metadata: {', '.join(undeclared) or 'none'}.",
           f"Packages shipping NO licence file (texts above are then missing): {', '.join(missing_text) or 'none'}.", ""]
    (out / "NOTICES.md").write_text("\n".join(md), encoding="utf-8")

    where = source_url or "[ADDRESS NOT SET: this offer points nowhere until one is published, and a release must not ship like this]"
    (out / "SOURCES.md").write_text("\n".join([
        "# Source for the replaceable libraries", "",
        "A written offer. Anyone who has these design tools may obtain the source of the libraries listed in NOTICES.md that are published",
        f"under terms requiring it, at: {where}", "",
        "Upstream locations (the sources are to be published at the address above so they do not depend on those staying up):", "",
        "- Open CASCADE Technology 8.0.1: https://github.com/Open-Cascade-SAS/OCCT/releases/tag/V8_0_1 (tag `V8_0_1`)",
        "- OCP wrapper: https://github.com/CadQuery/OCP, and the build system that bundled the libraries: https://github.com/CadQuery/ocp-build-system",
        "- cadquery-ocp-novtk 8.0.1.1.0 wheel as downloaded from PyPI (the hashes pinned in `requirements-cad.lock` identify it exactly)",
        "- FreeImage, LibRaw and the other bundled native libraries: the versions are in NOTICES.md; the wheel's own build recipe says which source it used", "",
        "To replace a library: put a compatible build in the same folder (`OCP/.dylibs/`) and re-sign it ad hoc",
        "(`codesign --force --sign - <file>`), which Apple-silicon Macs require of any changed program file.", ""]), encoding="utf-8")
    return {"packages": len(rows), "native_libs": len(seen), "no_licence_file": len(missing_text), "undeclared": len(undeclared)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("root")
    ap.add_argument("--source-url", default="")
    a = ap.parse_args()
    print(assemble(Path(a.root), a.source_url))
    return 0


if __name__ == "__main__":
    sys.exit(main())
