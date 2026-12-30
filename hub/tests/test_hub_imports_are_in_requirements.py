"""Every third-party module the HUB PROCESS imports is installed by requirements.txt.

Why: numpy is imported lazily by model_preview.py, plate_layout.py and thumbnails.py, at draw time, and was never listed in
requirements.txt. installer/build_app.sh installs exactly that file, so a hub it built started fine and then could not draw a
single model picture. The user's own hub only worked because its venv had numpy installed by hand. A lazy import fails nowhere
until the customer looks, so this reads the source instead of waiting for an import to run.

Scope: the hub's own process. The CAD kernel's child processes run on the kernel's separate interpreter, built from
requirements-cad.lock (installer/build_cad_kernel.sh), and are listed in KERNEL_ONLY with that reason.
"""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

HUB = Path(__file__).resolve().parents[1]
PKG = HUB / "printerpilot_hub"

# The import name -> the requirements.txt distribution that installs it (directly or as its declared dependency).
PROVIDED_BY = {
    "aiohttp": "aiohttp",
    "yarl": "aiohttp",            # a dependency of aiohttp
    "paho": "paho-mqtt",
    "PIL": "Pillow",
    "numpy": "numpy",
    "fast_simplification": "fast-simplification",
    "zeroconf": "zeroconf",
    "ifaddr": "zeroconf",         # a dependency of zeroconf
    "cryptography": "cryptography",
    "httpx": "httpx",
    "objc": "pyobjc-core",
    "Foundation": "pyobjc-framework-Cocoa",
    "AVFoundation": "pyobjc-framework-AVFoundation",
    "CoreMedia": "pyobjc-framework-CoreMedia",
    "Quartz": "pyobjc-framework-Quartz",
}

# OPTIONAL features: imported lazily inside a try/except that says so in words, and installed from their own file, NOT
# requirements.txt (that file is what the customer installers ship). import name -> (file, distribution). Each is still
# checked: the file must exist and list the distribution, so it cannot become a silent missing dependency.
OPTIONAL = {"aiortc": ("requirements-nest.txt", "aiortc")}    # Google Nest cameras (nest_camera.py)

# Files that run ONLY inside the CAD kernel's own interpreter (requirements-cad.lock), never in the hub process.
# model_emboss.py: imported only by builder.py and model_child.py (as ppcad.model_emboss), both kernel-side.
KERNEL_ONLY = {
    "cad/builder.py", "cad/mesh_child.py", "cad/model_child.py", "cad/sandbox_child.py", "cad/step_child.py", "cad/model_emboss.py", "fuse/kernel.py",
}
KERNEL_ONLY_PREFIXES = ("cad/shapes/",)
# Modules that only the kernel provides. Seeing one OUTSIDE the kernel files is a failure, not a pass.
KERNEL_MODULES = {"OCP", "build123d", "manifold3d", "trimesh", "scipy", "ppcad"}

# First-party packages that ship BESIDE printerpilot_hub (both installers copy them next to it) and run in the hub process,
# so they are not third-party AND their own imports are checked too. appserver joined in #425 (467e6aeb, the one shared
# copy of the APNs rules, imported by printerpilot_hub/push.py); before this list existed it was reported as an unknown
# third-party module.
SHIPPED_BESIDE = ("claude_tab", "appserver")


def _requirement_names() -> set[str]:
    names = set()
    for line in (HUB / "requirements.txt").read_text().splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            names.add(re.split(r"[\[=<>!~; ]", line, maxsplit=1)[0].lower())
    return names


def _third_party_imports() -> dict[str, set[str]]:
    std = set(sys.stdlib_module_names)
    found: dict[str, set[str]] = {}
    files = [(f, f.relative_to(PKG).as_posix()) for f in sorted(PKG.rglob("*.py"))]
    for pkg in SHIPPED_BESIDE:
        files += [(f, f.relative_to(HUB).as_posix()) for f in sorted((HUB / pkg).rglob("*.py"))]
    for f, rel in files:
        if rel in KERNEL_ONLY or rel.startswith(KERNEL_ONLY_PREFIXES):
            continue
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                mods = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                mods = [node.module]
            else:
                continue
            for m in mods:
                top = m.split(".")[0]
                if top not in std and top != "printerpilot_hub" and top not in SHIPPED_BESIDE:
                    found.setdefault(top, set()).add(rel)
    return found


def test_every_module_the_hub_process_imports_is_installed_by_requirements_txt():
    reqs = _requirement_names()
    problems = []
    for mod, files in sorted(_third_party_imports().items()):
        where = ", ".join(sorted(files))
        if mod in KERNEL_MODULES:
            problems.append(f"{mod} is a CAD-kernel module but is imported in the hub process ({where})")
        elif mod in OPTIONAL:
            fname, dist = OPTIONAL[mod]
            listed = {re.split(r"[\[=<>!~; ]", ln.split("#", 1)[0].strip(), maxsplit=1)[0].lower()
                      for ln in (HUB / fname).read_text().splitlines() if ln.split("#", 1)[0].strip()}
            if dist.lower() not in listed:
                problems.append(f"{mod} ({where}) is optional but {fname} does not list {dist}")
        elif mod not in PROVIDED_BY:
            problems.append(f"{mod} ({where}): add it to PROVIDED_BY with the requirements.txt line that installs it")
        elif PROVIDED_BY[mod].lower() not in reqs:
            problems.append(f"{mod} ({where}) needs {PROVIDED_BY[mod]} in hub/requirements.txt, and it is not there")
    assert not problems, "\n".join(problems)


def test_the_model_picture_modules_really_import_numpy():
    """Pins the reason numpy is listed: if these stop needing it, the requirement can go."""
    imports = _third_party_imports()
    assert {"model_preview.py", "plate_layout.py", "thumbnails.py"} <= imports.get("numpy", set())


def test_every_package_counted_as_first_party_really_ships_beside_the_hub():
    """SHIPPED_BESIDE is only true if both installers copy the package next to printerpilot_hub."""
    mac = (HUB / "installer" / "build_app.sh").read_text(encoding="utf-8")
    win = (HUB / "installer" / "windows" / "build-hub-payload.ps1").read_text(encoding="utf-8")
    for pkg in SHIPPED_BESIDE:
        assert (HUB / pkg / "__init__.py").is_file(), pkg
        assert f'"$HUB/{pkg}" "$PAY/hub/"' in mac, f"installer/build_app.sh does not ship {pkg}"
        assert f'(Join-Path $hubDir "{pkg}")' in win, f"installer/windows/build-hub-payload.ps1 does not ship {pkg}"
