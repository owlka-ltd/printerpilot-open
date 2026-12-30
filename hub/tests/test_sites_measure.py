"""Measuring a site model that is NOT in the Library: the hub fetches one readable model file politely, keeps it, and hands
back its hub path so `/v1/adapt/fits` can say how many fit. Also the Printables "Pegboard" bug: a Fusion archive filed
under `stls` was called an STL, picked as the biggest "STL", and failed with "This file is not an STL the hub can read"
for the whole model.

No network: fake transports, generated STL boxes and a generated 3MF. Each test names the MUTATION that must turn it red.
"""
import io
import json
import zipfile

import pytest

from printerpilot_hub.library import LibraryStore
from printerpilot_hub.sites import printables as pr
from printerpilot_hub.sites import service as service_mod
from printerpilot_hub.sites.service import FetchViaClient, SiteRefused, Unmeasurable

from adapt_helpers import make_3mf
from test_sites_fit import box_stl, fitworld  # noqa: F401  (the fixture)
from test_sites_service import hub, load, world  # noqa: F401  (the route fixture and its fakes)

F3D = b"PK\x03\x04" + b"\0" * 60            # a Fusion archive: a zip with no model in it
MW_URL = "https://makerworld.bblmw.com/signed/model.3mf"


def three_mf(tmp_path, name="p.3mf") -> bytes:
    return make_3mf(tmp_path / name, size=(30.0, 30.0, 40.0)).read_bytes()


def serve(svc, net, page_files, by_id):
    """Make the fake Printables answer a page whose `stls` bucket is `page_files` and serve `by_id[file id]` as each download."""
    real_post = net.post

    async def post(body):
        status, data, ra = await real_post(body)
        if body.get("operationName") == "ModelDetail":
            data["data"]["print"]["stls"] = page_files
            data["data"]["print"]["gcodes"] = []
        if body.get("operationName") == "GetDownloadLink":
            fid = body["variables"]["id"]
            data = {"data": {"getDownloadLink": {"ok": True, "errors": [], "output": {"link": f"https://files.printables.com/m/{fid}.dat", "ttl": 60}}}}
        return status, data, ra
    net.post = svc._post = post

    async def download(url, dest, cap):
        net.calls.append(f"download:{url}")
        fid = url.rsplit("/", 1)[1].split(".")[0]
        dest.write_bytes(by_id[fid])
        return 200, {"bytes": len(by_id[fid]), "content_type": "application/octet-stream"}, None
    svc._download = net.download = download


# ---------------------------------------------------------------------------------------------- the Pegboard bug
def test_a_fusion_archive_in_the_stl_bucket_is_not_an_stl():
    """MUTATION: make `_file_kind` fall back to the bucket for an unknown extension again -> red."""
    assert pr._file_kind("Pegboard parametric.f3d", "stl") == "other"
    assert pr._file_kind("parts.zip", "stl") == "other"
    assert pr._file_kind("thing.scad", "stl") == "other"
    assert pr._file_kind("30 cm2.3mf", "stl") == "3mf"
    assert pr._file_kind("Sample model 15_V2.STL", "stl") == "stl"
    assert pr._file_kind("sliced.gco", "gcode") == "gcode"                    # a G-code bucket keeps its own default
    assert pr._file_kind("noextension", "stl") == "stl"


async def test_the_pegboard_measures_its_3mf_and_never_downloads_the_fusion_archive(fitworld, tmp_path):
    """The live failure: the largest 'stl' was `Pegboard parametric.f3d`. MUTATION: revert `_file_kind` (the archive is the
    biggest 'STL' again and is downloaded) -> red."""
    svc, net = fitworld
    files = [{"id": "7808954", "name": "Pegboard parametric.f3d", "fileSize": 1046529},
             {"id": "7808951", "name": "30 cm2.3mf", "fileSize": 247885},
             {"id": "7780082", "name": "Wall spacer.3mf", "fileSize": 14201}]
    serve(svc, net, files, {"7808954": F3D, "7808951": three_mf(tmp_path), "7780082": three_mf(tmp_path, "w.3mf")})
    ans = await svc.fits("printables", "104815")
    assert ans["source"]["file_id"] == "stl:7808951"
    assert [r["verdict"] for r in ans["printers"]] == ["fits"] * 3 and "not an STL" not in json.dumps(ans)
    assert not any("7808954" in c for c in net.calls if c.startswith("download:"))
    again = await svc.models("printables", {"q": "planter"})                  # the badge reaches the browse cards
    assert next(c for c in again["items"] if c["id"] == "104815")["fits"] == ["sv08-max", "snapmaker-u1", "bambu-a1"]


async def test_an_unreadable_file_is_passed_over_for_the_next(fitworld, tmp_path):
    """MUTATION: set MEASURE_TRIES to 1 (give up on the first unreadable file) -> red."""
    svc, net = fitworld
    files = [{"id": "11", "name": "broken.stl", "fileSize": 9000}, {"id": "12", "name": "good.stl", "fileSize": 8000}]
    serve(svc, net, files, {"11": b"not a model at all", "12": box_stl(30, 30, 40)})
    got = await svc.measure_file("printables", "2435")
    assert got["file_id"] == "stl:12" and got["name"] == "good.stl" and got["path"].endswith(".stl")


async def test_a_model_with_nothing_measurable_says_so_in_words(fitworld):
    """MUTATION: return the first file whatever it is -> red."""
    svc, net = fitworld
    serve(svc, net, [{"id": "21", "name": "Pegboard parametric.f3d", "fileSize": 100}], {"21": F3D})
    with pytest.raises(Unmeasurable) as e:
        await svc.measure_file("printables", "2435")
    assert e.value.status == 422 and "STL or 3MF" in e.value.reason
    assert not any(c.startswith("download:") for c in net.calls)


# ---------------------------------------------------------------------------------------------- politeness and caching
async def test_the_measure_downloads_once_and_goes_through_courtesy(fitworld):
    """MUTATION: fetch outside `Courtesy.request` (the site's request count does not move for the download), or skip the
    cache (a second download) -> red."""
    svc, net = fitworld
    await svc.model("printables", "2435")                                    # the page and its robots check are already counted
    before = svc.c.requests["printables"]
    a = await svc.measure_file("printables", "2435")
    assert svc.c.requests["printables"] == before + 2                        # the download link, then the file: both paced
    b = await svc.measure_file("printables", "2435")
    assert a == b and sum(c.startswith("download:") for c in net.calls) == 1
    assert svc.c.requests["printables"] == before + 2                        # the second ask cost the site nothing


async def test_the_measure_refuses_a_link_off_the_sites_file_host(fitworld):
    """MUTATION: drop the host check on the measure path -> red."""
    svc, net = fitworld
    net.download_link = "https://evil.example/x.stl"
    with pytest.raises(SiteRefused) as e:
        await svc.measure_file("printables", "2435")
    assert e.value.status == 422 and not any(c.startswith("download:") for c in net.calls)


async def test_a_copy_already_in_the_library_is_used_not_fetched_again(fitworld, isolated_dirs):
    """MUTATION: ignore the Library copy -> red (a download happens)."""
    svc, net = fitworld
    lib = LibraryStore()
    view, _ = await svc.add("printables", "2435", {}, lib)
    adds = sum(c.startswith("download:") for c in net.calls)
    got = await svc.measure_file("printables", "2435", lib=lib)
    assert got["path"] == view["path"] and sum(c.startswith("download:") for c in net.calls) == adds


# ---------------------------------------------------------------------------------------------- MakerWorld
async def test_makerworld_needs_the_apps_signed_in_link_and_then_keeps_the_file(fitworld, tmp_path):
    """MakerWorld gives the file only to a signed-in account. MUTATION: fetch without a link, or skip the host check, or
    forget the file after the first measure -> red."""
    svc, net = fitworld
    with pytest.raises(FetchViaClient) as e:
        await svc.measure_file("makerworld", "148368")
    call = e.value.payload
    assert call["kind"] == "download" and call["context"]["profile_id"] and call["fetch_via_client"]["method"] == "GET"
    pid = call["context"]["profile_id"]
    with pytest.raises(SiteRefused) as bad:
        await svc.measure_file("makerworld", "148368", profile_id=pid, download_url="https://evil.example/m.3mf")
    assert bad.value.status == 422
    mw_bytes = three_mf(tmp_path)

    async def download(url, dest, cap):
        net.calls.append(f"download:{url}")
        dest.write_bytes(mw_bytes)
        return 200, {"bytes": len(mw_bytes)}, None
    svc._download = download
    got = await svc.measure_file("makerworld", "148368", profile_id=pid, download_url=MW_URL)
    assert got["file_id"] == f"profile:{pid}" and got["path"].endswith(".3mf")
    again = await svc.measure_file("makerworld", "148368", profile_id=pid)    # no link needed now: the file is kept
    assert again["path"] == got["path"] and sum(c.startswith("download:") for c in net.calls) == 1


# ---------------------------------------------------------------------------------------------- the route
async def test_the_measure_route_hands_back_a_path_adapt_fits_can_read(hub, tmp_path):
    """The whole road: measure a site model, then ask /v1/adapt/fits about the path it gave. MUTATION: drop the route -> red."""
    async def beds():
        from test_sites_fit import A1, SV08, U1
        return [SV08, U1, A1]
    hub.ctx.sites._beds_src = beds
    hub.net.file_bytes = box_stl(30, 30, 40)
    r = await hub.post("/v1/sites/printables/models/2435/measure", json={}, headers=hub.h)
    body = await r.json()
    assert r.status == 200 and body["path"].endswith(".stl") and body["name"] == "3dbenchy.stl"
    r = await hub.post("/v1/adapt/fits", json={"path": body["path"]}, headers=hub.h)
    assert r.status == 200
    fit = await r.json()
    assert "printers" in fit and "headline" in fit              # the cached file is a path the fits route accepts and reads
    r = await hub.post("/v1/sites/makerworld/models/148368/measure", json={}, headers=hub.h)
    assert r.status == 409 and (await r.json())["fetch_via_client"]["method"] == "GET"
    r = await hub.post("/v1/sites/printables/models/2435/measure", data="not json", headers=hub.h)
    assert r.status == 422
