"""Make a model with Meshy, on the CUSTOMER'S OWN Meshy subscription.

Docs/HUB-API-CONTRACT.md, "Meshy". So nothing here is ours: the key is the customer's, the credits are the customer's, and the
hub only carries the request.

THE KEY IS A SECRET. It lives in the macOS Keychain (service ``printerpilot-meshy``, the same ``KeychainStore`` the AI
keys use), was typed on the phone and arrives over the hub's own authenticated connection. It is never written to a
file, a log line, an error message, a job record or a response body; ``_scrub`` removes it from any text that came back
from Meshy before that text goes anywhere. It is sent to ``api.meshy.ai`` ONLY, never to the download address Meshy
hands back for the finished file.

NEVER INVENT A SENTENCE FROM MESHY. Where Meshy said something (an HTTP error body, a failed task's ``task_error``), the
words are carried unchanged in ``meshy_said`` and the hub's own sentence says what happened around them. A reply the hub
cannot read is reported as unreadable, not paraphrased into something confident.

WHAT RUNS. The hub drives the whole job so the phone can be closed: create a PREVIEW task (geometry only; texture is
irrelevant to a print, so there is no refine step and no refine credits), poll it, download the STL, check whether it will
print (``meshcheck.py``), and add it to the Library through ``LibraryStore.add``, the one implementation behind
``POST /v1/library/models``. Job records are kept on disk so a hub restart in the middle does not lose a task the customer
has already paid for.

THREAT MODEL: this guards against ordinary mistakes (a double tap that pays twice, a key pasted wrong, a hub restart
mid-job, a model nobody checked). It is not built to resist a caller who is trying to get round it.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable

import aiohttp

from . import meshcheck, paths
from .cad.checks import Bed
from .credentials import CredentialStore, default_store
from .library import LibraryError, LibraryStore

log = logging.getLogger("printerpilot.meshy")

BASE = "https://api.meshy.ai"
KEY_SERVICE = "printerpilot-meshy"
KEY_ACCOUNT = "api-key"
MAX_PROMPT = 800                 # Meshy's own limit, from its Text to 3D docs
FORMATS = ["stl", "3mf"]         # what the Library takes; 3MF only as the fallback when no STL comes back
POLL_S = 5.0
GIVE_UP_S = 30 * 60              # a job Meshy has not finished by now is reported with its id, not waited on forever
MAX_POLL_FAILURES = 6            # in a row; a network blip is not a failed job, six minutes of them is
KEEP_JOBS = 50
MAX_DOWNLOAD = 300 * 1024 * 1024

# http(method, url, headers, json_body, timeout_s) -> (status, parsed_json_or_{"_raw": text}, response_headers)
Http = Callable[[str, str, dict, "dict | None", float], Awaitable[tuple[int, Any, dict]]]
# download(url, dest, max_bytes) -> None ; raises MeshyDownloadError
Download = Callable[[str, Path, int], Awaitable[None]]
BedLookup = Callable[[str | None], tuple["Bed | None", "str | None"]]


class MeshyError(Exception):
    """A refusal with the hub's plain sentence, what to do, and (when Meshy said something) Meshy's own words."""

    def __init__(self, status: int, reason: str, fix: str = "", meshy_said: str = ""):
        super().__init__(reason)
        self.status, self.reason, self.fix, self.meshy_said = status, reason, fix, meshy_said


class MeshyDownloadError(Exception):
    pass


async def aiohttp_http(method: str, url: str, headers: dict, body: dict | None, timeout: float) -> tuple[int, Any, dict]:
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as s:
            async with s.request(method, url, headers=headers, json=body) as r:
                text = await r.text()
                try:
                    data = json.loads(text)
                except ValueError:
                    data = {"_raw": text[:500]}
                return r.status, data, dict(r.headers)
    except (aiohttp.ClientError, asyncio.TimeoutError):
        # Deliberately no exception text: it can carry the URL and headers.
        raise MeshyError(502, "The hub could not reach Meshy.", "Check this Mac's internet connection and try again.") from None


async def aiohttp_download(url: str, dest: Path, max_bytes: int) -> None:
    """Fetch a finished file. NO Authorization header: the address is a signed link and the key does not belong there."""
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=300)) as s:
            async with s.get(url) as r:
                if r.status != 200:
                    raise MeshyDownloadError(f"Meshy's download link answered HTTP {r.status}.")
                n = 0
                with dest.open("wb") as out:
                    async for chunk in r.content.iter_chunked(1 << 20):
                        n += len(chunk)
                        if n > max_bytes:
                            raise MeshyDownloadError("The file Meshy offered is larger than the hub will take.")
                        out.write(chunk)
    except (aiohttp.ClientError, asyncio.TimeoutError):
        raise MeshyDownloadError("The hub could not download the finished model from Meshy.") from None


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class KeyStore:
    """The customer's Meshy key, in the Keychain and nowhere else. ``get`` is for the hub's own calls to Meshy only."""

    def __init__(self, keys: CredentialStore | None = None):
        self._keys = keys

    @property
    def keys(self) -> CredentialStore:
        if self._keys is None:
            self._keys = default_store(KEY_SERVICE)
        return self._keys

    def get(self) -> str | None:
        c = self.keys.get(KEY_ACCOUNT)
        k = c.get("key") if isinstance(c, dict) else None
        return k if isinstance(k, str) and k else None

    def stored(self) -> bool:
        return self.get() is not None

    def put(self, key: str) -> None:
        try:
            self.keys.set(KEY_ACCOUNT, {"key": key})
        except RuntimeError:
            raise MeshyError(500, "The hub could not save the key to this Mac's Keychain.",
                             "Unlock the Mac's Keychain and try again.") from None

    def clear(self) -> bool:
        return self.keys.delete(KEY_ACCOUNT)


def _said(data: Any, key: str = "") -> str:
    """Meshy's own words from an error body, unchanged (apart from the key, if it echoed one)."""
    msg = data.get("message") if isinstance(data, dict) else None
    if not isinstance(msg, str) or not msg.strip():
        return ""
    return msg.replace(key, "[key]")[:400] if key else msg[:400]


def refusal(status: int, data: Any, headers: dict, key: str) -> MeshyError:
    """HTTP status from Meshy -> the hub's sentence, with Meshy's words alongside where it gave any."""
    said = _said(data, key)
    if status == 401:
        # NOT passed on as a 401: the app reads a 401 from the hub as "this phone is not paired" and would send the
        # customer to re-pair, when it is Meshy that refused the key. 422 is how the hub says "your input was refused".
        return MeshyError(422, "Meshy did not accept your API key.", "Paste the key again in Settings. Make sure it is an "
                          "API key from your Meshy account, not your password.", said)
    if status == 402:
        return MeshyError(402, "Insufficient credits on your Meshy account.", "This used your own Meshy subscription. Top up "
                          "or upgrade on meshy.ai, then try again.", said)
    if status == 429:
        wait = next((v for k, v in headers.items() if k.lower() == "retry-after"), None)
        return MeshyError(429, "Meshy says you are sending requests too fast.",
                          f"Wait {wait} seconds and try again." if wait else "Wait a little and try again.", said)
    if status in (400, 422):
        return MeshyError(422, "Meshy refused this request.", "Change the description and try again.", said)
    if status == 404:
        return MeshyError(404, "Meshy does not know that task.", "It may have been deleted on meshy.ai.", said)
    if status >= 500:
        return MeshyError(502, f"Meshy had a problem on its side (HTTP {status}).", "Try again shortly.", said)
    return MeshyError(502, f"Meshy answered with something the hub did not expect (HTTP {status}).",
                      "Try again, and check your Meshy account if it keeps happening.", said)


class Job:
    def __init__(self, **kw: Any) -> None:
        self.id: str = kw.get("id") or "mj-" + uuid.uuid4().hex[:12]
        self.prompt: str = kw["prompt"]
        self.printer: str | None = kw.get("printer")
        self.created: float = kw.get("created") or time.time()
        self.finished: float | None = kw.get("finished")
        self.state: str = kw.get("state", "running")          # running | done | failed
        self.stage: str = kw.get("stage", "starting")         # starting | queued | generating | downloading | checking | done | failed
        self.message: str = kw.get("message", "")
        self.progress: int | None = kw.get("progress")
        self.meshy_task_id: str | None = kw.get("meshy_task_id")
        self.credits: int | None = kw.get("credits")
        self.library_id: str | None = kw.get("library_id")
        self.printability: dict[str, Any] | None = kw.get("printability")
        self.error: dict[str, Any] | None = kw.get("error")
        self.updated: float = kw.get("updated") or self.created

    def set(self, stage: str, message: str, progress: int | None = None) -> None:
        self.stage, self.message, self.updated = stage, message, time.time()
        if progress is not None:
            self.progress = progress

    def to_dict(self) -> dict[str, Any]:
        """The wire shape. No key, ever: nothing on a Job can hold one."""
        end = self.finished if self.finished else time.time()
        return {"id": self.id, "state": self.state, "stage": self.stage, "message": self.message,
                "prompt": self.prompt, "progress": self.progress, "credits": self.credits,
                "elapsed_s": int(max(0, end - self.created)), "created_at": _iso(self.created),
                "updated_at": _iso(self.updated), "meshy_task_id": self.meshy_task_id,
                "library_id": self.library_id, "printability": self.printability, "error": self.error}

    def record(self) -> dict[str, Any]:
        d = self.to_dict()
        d.pop("elapsed_s")
        d["printer"], d["created"], d["updated"], d["finished"] = self.printer, self.created, self.updated, self.finished
        return d


class MeshyService:
    def __init__(self, keys: KeyStore | None = None, library: LibraryStore | None = None, *, http: Http | None = None,
                 download: Download | None = None, bed_lookup: BedLookup | None = None, poll_s: float = POLL_S,
                 give_up_s: float = GIVE_UP_S, root: Path | None = None):
        self.keys = keys or KeyStore()
        self.library = library or LibraryStore()
        self._http = http or aiohttp_http
        self._download = download or aiohttp_download
        self._bed = bed_lookup or (lambda pid: (None, "No printer was named, so I do not know the bed size."))
        self.poll_s, self.give_up_s = poll_s, give_up_s
        self._root = root
        self._jobs: dict[str, Job] | None = None
        self._tasks: dict[str, asyncio.Task] = {}

    # ---- storage of job records (never the key) --------------------------------------------------------
    @property
    def root(self) -> Path:
        return self._root if self._root is not None else paths.data_dir() / "meshy"

    @property
    def jobs(self) -> dict[str, Job]:
        if self._jobs is None:
            self._jobs = {}
            try:
                doc = json.loads((self.root / "jobs.json").read_text(encoding="utf-8"))
                for r in doc["jobs"]:
                    j = Job(**{**r, "created": r.get("created"), "updated": r.get("updated")})
                    self._jobs[j.id] = j
            except (OSError, ValueError, KeyError, TypeError):
                pass          # no record, or an unreadable one: starts empty rather than refusing to make anything
        return self._jobs

    def _save(self) -> None:
        keep = sorted(self.jobs.values(), key=lambda j: j.created)[-KEEP_JOBS:]
        self._jobs = {j.id: j for j in keep}
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            tmp = self.root / "jobs.json.tmp"
            tmp.write_text(json.dumps({"version": 1, "jobs": [j.record() for j in keep]}, indent=1) + "\n", encoding="utf-8")
            os.replace(tmp, self.root / "jobs.json")
        except OSError as e:
            log.warning("could not save Meshy job records: %s", e.strerror)

    # ---- the key ---------------------------------------------------------------------------------------
    async def _call(self, method: str, path: str, key: str, body: dict | None = None) -> Any:
        status, data, headers = await self._http(method, BASE + path, {"Authorization": f"Bearer {key}"}, body, 30.0)
        if 200 <= status < 300:
            return data
        raise refusal(status, data, headers, key)

    async def set_key(self, key: Any) -> dict[str, Any]:
        """Check the key with Meshy's balance endpoint (it spends nothing), and store it only if Meshy accepts it."""
        if not isinstance(key, str) or not key.strip():
            raise MeshyError(422, "No key was sent.", "Paste your Meshy API key.")
        key = key.strip()
        if any(ch.isspace() for ch in key) or len(key) > 256:
            raise MeshyError(422, "That does not look like a Meshy API key.", "Copy the whole key from meshy.ai and paste it again.")
        data = await self._call("GET", "/openapi/v1/balance", key)
        self.keys.put(key)
        bal = data.get("balance") if isinstance(data, dict) else None
        return {"stored": True, "credits": bal if isinstance(bal, int) and not isinstance(bal, bool) else None}

    # ---- generating ------------------------------------------------------------------------------------
    def start(self, prompt: Any, printer: str | None = None) -> tuple[Job, bool]:
        """-> (job, created). A prompt already being made returns that job: a double tap must not pay twice."""
        if not isinstance(prompt, str) or not prompt.strip():
            raise MeshyError(422, "Describe what you want to make.", "Type a short description, for example \"a dragon holding a coin\".")
        prompt = prompt.strip()
        if len(prompt) > MAX_PROMPT:
            raise MeshyError(422, f"That description is too long ({len(prompt)} characters; Meshy's limit is {MAX_PROMPT}).",
                             "Shorten it.")
        if not self.keys.stored():
            raise MeshyError(409, "No Meshy key is stored on this Mac.", "Add your Meshy API key in Settings first.")
        for j in self.jobs.values():
            if j.state == "running" and j.prompt == prompt:
                self._ensure_running(j)
                return j, False
        job = Job(prompt=prompt, printer=printer or None)
        job.set("starting", "Sending your description to Meshy.")
        self.jobs[job.id] = job
        self._save()
        self._spawn(job)
        return job, True

    def _spawn(self, job: Job) -> None:
        t = asyncio.create_task(self._run(job))
        self._tasks[job.id] = t
        t.add_done_callback(lambda _t, jid=job.id: self._tasks.pop(jid, None))

    def _ensure_running(self, job: Job) -> None:
        """A job saved as running with nothing driving it is one the hub was stopped in the middle of."""
        if job.state != "running" or job.id in self._tasks:
            return
        if job.meshy_task_id is None:
            self._fail(job, MeshyError(500, "The hub stopped before Meshy confirmed this request.",
                                       "Check meshy.ai to see whether credits were used, then try again."))
            return
        job.set(job.stage, "The hub was restarted; picking this job up again.")
        self._spawn(job)

    def get(self, jid: str) -> Job | None:
        j = self.jobs.get(jid)
        if j is not None:
            self._ensure_running(j)
        return j

    def recent(self) -> list[Job]:
        out = sorted(self.jobs.values(), key=lambda j: j.created, reverse=True)
        for j in out:
            self._ensure_running(j)
        return out

    def _fail(self, job: Job, e: MeshyError | None = None, *, reason: str = "", fix: str = "", said: str = "") -> None:
        if e is not None:
            reason, fix, said = e.reason, e.fix, e.meshy_said
        job.state, job.finished = "failed", time.time()
        job.set("failed", reason)
        job.error = {"reason": reason, "fix": fix, "meshy_said": said}
        self._save()

    async def _run(self, job: Job) -> None:
        key = self.keys.get()
        try:
            if key is None:
                raise MeshyError(409, "The Meshy key was removed before this finished.", "Add your Meshy API key in Settings.")
            if job.meshy_task_id is None:
                data = await self._call("POST", "/openapi/v2/text-to-3d", key,
                                        {"mode": "preview", "prompt": job.prompt, "target_formats": FORMATS,
                                         "auto_size": True})
                tid = data.get("result") if isinstance(data, dict) else None
                if not isinstance(tid, str) or not tid:
                    raise MeshyError(502, "Meshy accepted the request but did not return a task id the hub could read.",
                                     "Check meshy.ai to see whether credits were used.")
                job.meshy_task_id = tid           # saved at once: from here the customer has paid, and the id is the way back
                job.set("queued", "Meshy has your request and will start on it shortly.", 0)
                self._save()
            task = await self._poll(job, key)
            urls = task.get("model_urls") if isinstance(task.get("model_urls"), dict) else {}
            fmt = next((f for f in FORMATS if isinstance(urls.get(f), str) and urls[f].startswith("https://")), None)
            if fmt is None:
                raise MeshyError(502, "Meshy finished, but did not give an STL or 3MF file the hub can use.",
                                 f"The model is on your Meshy account (task {job.meshy_task_id}); download it from meshy.ai.")
            job.credits = task.get("consumed_credits") if isinstance(task.get("consumed_credits"), int) else None
            await self._finish(job, urls[fmt], fmt)
        except asyncio.CancelledError:
            raise
        except MeshyError as e:
            self._fail(job, e)
        except MeshyDownloadError as e:
            self._fail(job, reason=str(e), fix=f"The model is on your Meshy account (task {job.meshy_task_id}); download it from meshy.ai.")
        except LibraryError as e:
            self._fail(job, reason=e.reason, fix=e.fix)
        except Exception:                                        # never leave a job "running" forever
            log.exception("meshy job %s failed", job.id)
            self._fail(job, reason="Something went wrong on the hub while making this model.",
                       fix=f"The model may be on your Meshy account (task {job.meshy_task_id}).")

    async def _poll(self, job: Job, key: str) -> dict[str, Any]:
        failures = 0
        deadline = job.created + self.give_up_s
        while True:
            if time.time() > deadline:
                raise MeshyError(504, "Meshy has not finished this model after 30 minutes.",
                                 f"It may still finish on your Meshy account (task {job.meshy_task_id}).")
            try:
                task = await self._call("GET", f"/openapi/v2/text-to-3d/{job.meshy_task_id}", key)
                failures = 0
            except MeshyError as e:
                # 401, 402, 404 and a refused request will not change by waiting. A dropped connection, a 429 or a 5xx might.
                if e.status in (401, 402, 404, 409, 422) or failures >= MAX_POLL_FAILURES:
                    raise
                failures += 1
                job.set(job.stage, "Having trouble reaching Meshy; trying again. The model is still being made.")
                await asyncio.sleep(self.poll_s)
                continue
            if not isinstance(task, dict):
                raise MeshyError(502, "Meshy's answer about this model could not be read.", f"Check task {job.meshy_task_id} on meshy.ai.")
            status = task.get("status")
            pct = task.get("progress") if isinstance(task.get("progress"), int) and not isinstance(task.get("progress"), bool) else None
            if status == "SUCCEEDED":
                return task
            if status in ("FAILED", "CANCELED"):
                err = task.get("task_error") if isinstance(task.get("task_error"), dict) else {}
                said = err.get("message") if isinstance(err.get("message"), str) else ""
                raise MeshyError(502, "Meshy could not make this model." if status == "FAILED" else "Meshy cancelled this model.",
                                 "Change the description and try again. Meshy refunds credits for a failed task."
                                 if status == "FAILED" else "", said.replace(key, "[key]")[:400])
            if status == "PENDING":
                ahead = task.get("preceding_tasks")
                job.set("queued", "Waiting in Meshy's queue"
                        + (f" ({ahead} ahead of yours)." if isinstance(ahead, int) and ahead > 0 else "."), pct or 0)
            elif status == "IN_PROGRESS":
                job.set("generating", "Meshy is building the 3D shape"
                        + (f", {pct}% done. " if pct is not None else ". ") + "This takes a few minutes; you can leave this screen.", pct)
            else:
                job.set(job.stage, f"Meshy reports the status {str(status)[:40]!r}, which the hub does not know; still waiting.")
            await asyncio.sleep(self.poll_s)

    async def _finish(self, job: Job, url: str, fmt: str) -> None:
        job.set("downloading", "Downloading the model to your Mac.", 100)
        self._save()
        stage_dir = self.library.staging_dir()
        staged = stage_dir / f"{time.time_ns()}.part"
        try:
            await self._download(url, staged, MAX_DOWNLOAD)
            job.set("checking", "Checking whether it will print.")
            self._save()
            bed, note = await asyncio.to_thread(self._bed, job.printer)
            try:
                result = await asyncio.to_thread(meshcheck.check_file, staged, bed, "." + fmt)
            except meshcheck.MeshError as e:
                # The model is still the customer's, and they paid for it. It goes in the Library; the finding says so.
                result = {"ready": False, "checks": [], "bed": None, "measured": None,
                          "summary": f"I could not check whether this will print. {e.reason}"}
            if note and bed is None:
                result["bed_note"] = note
            title = job.prompt if len(job.prompt) <= 60 else job.prompt[:57].rstrip() + "..."
            name = (_slug(job.prompt) or "meshy-model") + "." + fmt
            view, _created = self.library.add(
                {"client_id": f"meshy-{job.meshy_task_id}", "kind": "file", "filename": name, "title": title,
                 "source_site": "Meshy"}, staged, name)
        finally:
            self.library.discard(staged)
        job.library_id = view["id"]
        job.printability = result
        job.state, job.finished = "done", time.time()
        job.set("done", "It is in your Library.", 100)
        self._save()

    async def close(self) -> None:
        for t in list(self._tasks.values()):
            t.cancel()
        await asyncio.gather(*self._tasks.values(), return_exceptions=True)


def _slug(prompt: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", prompt.lower()).strip("-")[:40].strip("-")
