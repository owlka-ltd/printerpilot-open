"""The bundled design kernel's BUILD side: the lock, the builder script, how build_app.sh bundles it, the bytecode check and
the licence assembly.

None of these builds the real 700 MB kernel (that needs network and minutes); they pin the inputs and the checks that decide whether a
build may go out. The real kernel was built, bundled and installed by hand (docs/KERNEL-PACK.md).
"""
import hashlib
import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path
from platform_marks import mac_installer_script

INSTALLER = Path(__file__).resolve().parents[1] / "installer"
HUB = Path(__file__).resolve().parents[1]

OCCT_TEXT_SHA256 = {"LICENSE_LGPL_21.txt": "e237fa56668030e928551ddd60f05df5fe957f75eab874bbd017e085ed722e7c",
                    "OCCT_LGPL_EXCEPTION.txt": "04580a884ea6cea294402649ff7b5cbb167d47462d1340a4ed33e550db10a81b"}


def test_the_lock_pins_every_top_level_requirement_to_the_same_version_and_every_entry_has_a_hash():
    lock = (HUB / "requirements-cad.lock").read_text()
    blocks = re.split(r"\n(?=[A-Za-z0-9_.\-]+==)", lock)
    entries = {}
    for b in blocks:
        m = re.match(r"([A-Za-z0-9_.\-]+)==(\S+)", b)
        if m:
            entries[m.group(1).lower().replace("_", "-")] = (m.group(2), b.count("--hash=sha256:"))
    assert len(entries) > 40, "lock parsed to (almost) nothing"
    assert all(n >= 1 for _v, n in entries.values()), [k for k, (_v, n) in entries.items() if n < 1]
    pinned = 0
    for line in (HUB / "requirements-cad.txt").read_text().splitlines():
        m = re.match(r"([A-Za-z0-9_.\-]+)==(\S+)$", line.strip())
        if m:
            pinned += 1
            assert entries[m.group(1).lower().replace("_", "-")][0] == m.group(2), line
    assert pinned >= 5


@mac_installer_script
def test_the_kernel_builder_installs_by_hash_only_the_cad_requirements_and_publishes_nothing():
    script = INSTALLER / "build_cad_kernel.sh"
    b = script.read_text()
    assert os.access(script, os.X_OK)
    assert subprocess.run(["bash", "-n", str(script)]).returncode == 0
    assert "--require-hashes" in b and "requirements-cad.lock" in b and "--only-binary :all:" in b
    assert not re.search(r"-r\s+\S*requirements\.txt", b), "the kernel must never be installed alongside the hub's requirements (Pillow pin conflict)"
    assert "compileall" in b and "kernel_pack_check_pyc.py" in b
    assert "--invalidation-mode unchecked-hash" in b and "-m compileall -q -f" in b, "timestamp bytecode is invalid after any copy that does not keep mtimes"
    for verb in ("scp ", "rsync ", "curl ", "aws s3", "gh release", "gsutil", "altool", "notarytool", "git " + "push"):
        assert verb not in b, f"the builder must not publish or send anything ({verb!r})"
    assert not (INSTALLER / "build_kernel_pack.sh").exists(), "the download-era builder (archive, manifest, base url) was deleted with the downloader"


def test_the_app_builder_bundles_the_kernel_and_indexes_it_after_signing_and_before_the_seal():
    b = (INSTALLER / "build_app.sh").read_text()
    assert 'build_cad_kernel.sh" --into "$RES/cad-kernel"' in b
    sign, index, seal = b.index('echo "== 4. sign every Mach-O'), b.index("kernel_pack index"), b.index('echo "== 4c. seal the app')
    assert sign < index < seal, "signing rewrites bytes, so the index must be taken after it; the app's seal must cover the index"
    assert "kernel_pack verify" in b
    assert "-format UDRW" in b and 'hdiutil convert "$RW" -format "$DMG_FORMAT"' in b, "create-then-convert: a direct create compresses 100 MB worse"
    assert "DMG_FORMAT=UDZO" in b and "--lzma) DMG_FORMAT=ULMO" in b


@mac_installer_script
def test_the_source_offer_address_has_no_default_and_a_missing_one_stops_a_signed_build():
    b = (INSTALLER / "build_app.sh").read_text()
    assert 'SOURCE_URL="${PP_SOURCE_URL-}"' in b
    env = {k: v for k, v in os.environ.items() if k != "PP_SOURCE_URL"}
    blank = subprocess.run(["bash", str(INSTALLER / "build_app.sh"), "--source-url", "", "--out", "/nonexistent-never-written"],
                           capture_output=True, text=True, env=env)
    assert blank.returncode == 2 and "--source-url" in blank.stdout and "allow-no-source-url" in blank.stdout
    blank_env = subprocess.run(["bash", str(INSTALLER / "build_app.sh"), "--out", "/nonexistent-never-written"],
                               capture_output=True, text=True, env={**env, "PP_SOURCE_URL": ""})
    assert blank_env.returncode == 2 and "allow-no-source-url" in blank_env.stdout


def test_the_bytecode_check_fails_on_missing_bytecode_and_on_timestamp_bytecode_and_passes_on_hash_bytecode(tmp_path):
    tree = tmp_path / "lib"
    (tree / "__pycache__").mkdir(parents=True)
    (tree / "mod.py").write_text("x = 1\n")

    def run():
        return subprocess.run([sys.executable, str(INSTALLER / "kernel_pack_check_pyc.py"), str(tree), "3.11"],
                              capture_output=True, text=True)
    r = run()
    assert r.returncode == 1 and "no bytecode" in r.stdout
    pyc = tree / "__pycache__" / "mod.cpython-311.pyc"
    pyc.write_bytes(b"\xa7\r\r\n" + (0).to_bytes(4, "little") + b"x" * 8)        # a timestamp .pyc: valid only while the mtime matches
    r = run()
    assert r.returncode == 1 and "not hash-based" in r.stdout
    pyc.write_bytes(b"\xa7\r\r\n" + (1).to_bytes(4, "little") + b"x" * 8)        # unchecked-hash
    assert run().returncode == 0


def test_the_sandbox_says_no_bytecode_on_the_command_line_because_isolated_mode_ignores_the_environment():
    from printerpilot_hub.cad import sandbox
    argv = sandbox.sandboxed_argv(sys.executable, str(INSTALLER), ["x.py"])
    i = argv.index(sys.executable)
    assert argv[i + 1:i + 3] == ["-I", "-B"]


def test_the_licence_assembly_ships_the_upstream_texts_unaltered_and_flags_what_it_cannot_establish(tmp_path):
    spec = importlib.util.spec_from_file_location("kpl", INSTALLER / "kernel_pack_licences.py")
    kpl = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(kpl)
    for name, want in OCCT_TEXT_SHA256.items():                         # the files committed are the ones fetched from OCCT V8_0_1
        assert hashlib.sha256((INSTALLER / "kernel-pack-licences" / name).read_bytes()).hexdigest() == want
    root = tmp_path / "pack"
    sp = root / "lib" / "python3.11" / "site-packages"
    di = sp / "widget-1.0.dist-info"
    di.mkdir(parents=True)
    (di / "METADATA").write_text("Metadata-Version: 2.1\nName: widget\nVersion: 1.0\nLicense: MIT\n")
    (di / "LICENSE").write_text("MIT text")
    di2 = sp / "mystery-2.0.dist-info"
    di2.mkdir()
    (di2 / "METADATA").write_text("Metadata-Version: 2.1\nName: mystery\nVersion: 2.0\n")
    (sp / "OCP" / ".dylibs").mkdir(parents=True)
    (sp / "OCP" / ".dylibs" / "libfreeimage.3.18.0.dylib").write_bytes(b"x")
    (sp / "OCP" / ".dylibs" / "libTKernel.8.0.1.dylib").write_bytes(b"x")
    facts = kpl.assemble(root, "https://example.invalid/sources.tar.gz")
    out = root / "LICENCES"
    for name, want in OCCT_TEXT_SHA256.items():
        assert hashlib.sha256((out / "OCCT" / name).read_bytes()).hexdigest() == want
    assert (out / "packages" / "widget-1.0" / "LICENSE").read_text() == "MIT text"
    notices = (out / "NOTICES.md").read_text()
    assert "not a legal opinion" in notices
    assert "libfreeimage" in notices and "FLAGGED" in notices           # the unchecked, multi-licence one is called out
    assert "mystery-2.0" in notices                                     # a package with no licence file is named, not skipped
    assert facts["no_licence_file"] == 1 and facts["undeclared"] == 1
    assert "https://example.invalid/sources.tar.gz" in (out / "SOURCES.md").read_text()
    kpl.assemble(root, "")                                              # no address: the offer must say so, not pretend
    assert "ADDRESS NOT SET" in (out / "SOURCES.md").read_text()
    kpl.assemble(root, "https://example.invalid/sources.tar.gz")
    low = (notices + (out / "SOURCES.md").read_text()).lower()
    for claim in ("we comply", "fully compliant", "no obligation", "legal advice", "permitted to"):
        assert claim not in low, f"the notices must not state a legal conclusion ({claim!r})"


def test_no_installer_script_uses_a_bare_python3_from_the_path():
    """Which interpreter runs is part of the answer: a bare `python3` differs between machines. Every Python step in the two build
    scripts must name the kernel's or the bundle's own interpreter (a path ending bin/python3), or use no Python at all."""
    import re
    for name in ("build_app.sh", "build_cad_kernel.sh"):
        for n, line in enumerate((INSTALLER / name).read_text().splitlines(), 1):
            code = line.split("#", 1)[0]
            for m in re.finditer(r"(?<![\w/.\-])python3(?![\w.\-])", code):
                assert code[:m.start()].rstrip().endswith("ln -s"), f"{name}:{n} calls bare python3: {line.strip()}"


def test_the_launcher_is_universal_so_an_intel_mac_reaches_the_plain_message():
    b = (INSTALLER / "build_app.sh").read_text()
    assert "-arch arm64 -arch x86_64" in b
    assert "x86_64" in (INSTALLER / "app" / "Info.plist").read_text()
