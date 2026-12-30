"""Does the build plate still look occupied? ALERT ONLY: this module never sends anything to a printer.

WHY IT EXISTS., a 25-hour Bambu A1 print of 100 keyrings died. By 20:35 the plate was scraped bare, and the
printer then extruded into open air for about thirty minutes reporting `printing, layer 243`. The first useful
alert came at 21:07 and only because the mess fouled the filament feed. The hub had 14,364 photographs of it and
nothing looked at them.

HOW IT DECIDES (deliberately simple, so it can be explained and tuned).
  1. Per frame, ONE number: the fraction of the picture that is COLOURFUL (saturation >= 100/255 and brightness
     >= 40/255), measured on a JPEG-decoded-at-quarter-size copy. A printed object in any real filament colour
     is colourful; a bare textured plate, the printer's grey body and a dark room are not.
  2. A printing frame is sampled at most once per ~5 s, only while the printer says `printing`.
  3. BASELINE = median of the samples from roughly 6 to 46 minutes ago, ignoring the first 10 minutes of the
     recording (the camera is often still looking at something else, or the heaters are warming up).
  4. FIRE when the last 8 samples (about 40 s) are ALL below 35% of the baseline, and the baseline was at least
     5% of the picture. "All of 8" rather than a median so one dark frame cannot fire it; the baseline is taken
     from further back so a drop in progress cannot lower its own yardstick.
  5. Once fired, the baseline is frozen. It clears when the last 8 samples are all back above 60% of it.

WHAT WAS MEASURED (see the commit message for the full table): on the real keyring failure the colourful
fraction went from about 18% to under 1% between 20:35:18 and 20:35:43, and stayed there. On four real completed
prints it never fell below ~50% of its own baseline at any moment that counts.

WHAT IT CANNOT SEE, and the alert wording must not claim otherwise:
  * a print that is wrecked but still on the plate (spaghetti on top of an object is colourful),
  * a warped corner, a layer shift, an object that has come off but not left the picture,
  * a filament that is black, white or grey, or a print smaller than ~5% of the picture: there is no baseline,
    so it stays silent rather than guessing,
  * a failure in the first ~16 minutes of a recording (no baseline yet).
It also cannot tell "the object left" from "the camera is blocked or the lights went out": both say "the plate
looks empty on the camera", which is the honest sentence, and both are worth a look.

CONFOUNDERS: the toolhead crossing and a bed that slides in and out of view only change the number by a modest
factor (measured worst case 0.50-0.67 of baseline, against a threshold of 0.35). Overnight lighting on the A1
took the number from 20% to 11% (0.55) once. A paused printer takes no samples at all. The recording's own
state is respected: nothing here runs on a `paused`, `complete` or `error` frame.

NEVER RAISES INTO THE RECORDER, and never writes anywhere but the recorder's own flag table (an existing,
append-only timeline) -- no printer command exists in this file.
"""
from __future__ import annotations

import io
import logging
import os
import re
import statistics
import threading
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

log = logging.getLogger("printerpilot.plate_watch")

PLATE_ALERT_ID = "plate-empty"          # prefix of the alert id; `state.PLATE_CONDITION_PREFIX` mirrors it

SAT_MIN = 100                           # of 255
VAL_MIN = 40                            # of 255
DRAFT_SIZE = (200, 150)                 # JPEG decodes at the smallest 1/2^n scale that is still >= this

SAMPLE_GAP_S = 4.0                      # frames arrive every 5 s (1 s in a burst); keep one per ~5 s
RECENT = 8                              # samples that must ALL be low to fire (about 40 s)
BASELINE_SKIP = 68                      # samples between the baseline window and now (~6 min)
BASELINE_SPAN = 480                     # width of the baseline window (~40 min)
MIN_BASELINE_SAMPLES = 60               # ~5 min of evidence before a baseline counts
WARMUP_S = 10 * 60                      # ignore the start of a recording
MIN_BASELINE = 0.05                     # the object has to be at least this much of the picture to be missed
DROP_FRACTION = 0.35
RECOVER_FRACTION = 0.60
SEED_FRAMES = 1800                      # how far back to read on first sight after a hub restart

EMPTY_FLAG_PREFIX = "The plate looks empty on the camera while the printer says it is printing"
BACK_FLAG_PREFIX = "The plate looks occupied again on the camera"
_WAS = re.compile(r"was (\d+(?:\.\d+)?)%")

CLEARED_AFTER_TICKS = 6     # consecutive recorder ticks without the alert before an unresolved episode is closed


def episode_unresolved(flags: list[tuple[int, str, str]]) -> bool:
    """True when the newest plate flag among `flags` ((at_ms, kind, text), oldest first) says "empty" and no later
    flag says "occupied again". The alert's own wording (ALERT_TEXT) counts as "empty" too."""
    open_ = False
    for _at, _kind, text in flags:
        if text.startswith(EMPTY_FLAG_PREFIX) or text == ALERT_TEXT:
            open_ = True
        elif text.startswith(BACK_FLAG_PREFIX):
            open_ = False
    return open_


ALERT_TEXT = ("The build plate looks empty on the camera, but the printer still says it is printing. "
              "Worth a look at the camera now.")


def colour_fraction(jpeg: bytes | Path | str) -> float | None:
    """Fraction (0..1) of the picture that is colourful, or None for a frame that cannot be read (a truncated
    JPEG is real: one turned up in the very first control print)."""
    try:
        from PIL import Image, ImageChops
        im = Image.open(io.BytesIO(jpeg) if isinstance(jpeg, (bytes, bytearray)) else jpeg)
        im.draft("RGB", DRAFT_SIZE)
        _, s, v = im.convert("RGB").convert("HSV").split()
        mask = ImageChops.multiply(s.point(lambda x: 255 if x >= SAT_MIN else 0),
                                   v.point(lambda x: 255 if x >= VAL_MIN else 0))
        w, h = mask.size
        return mask.histogram()[255] / float(w * h)
    except Exception:
        return None


def baseline_of(samples: list[float], *, skip: int = BASELINE_SKIP, span: int = BASELINE_SPAN) -> float | None:
    """The yardstick: median of the samples from `skip+span` back to `skip` back. None until there are enough."""
    window = samples[-(skip + span):-skip] if len(samples) > skip else []
    return statistics.median(window) if len(window) >= MIN_BASELINE_SAMPLES else None


class _Track:
    def __init__(self, job_id: str, file: str | None):
        self.job_id = job_id
        self.file = file
        self.first_ms: int | None = None          # first frame of the recording (warm-up clock)
        self.last_kept_ms = 0
        self.samples: deque[float] = deque(maxlen=BASELINE_SKIP + BASELINE_SPAN + RECENT)
        self.fired: dict[str, Any] | None = None  # {"at": iso, "baseline": float, "now": float}
        self.seeded = False


class PlateWatch:
    """One per hub. `observe` is called with every frame the recorder writes (from a worker thread);
    `alerts_for` is read by the manager when it builds a printer's alert list."""

    def __init__(self, store: Any = None, *, enabled: bool | None = None, state: Any = None):
        self.store = store
        self.state = state               # HubState: `ai_check_on(pid)` is the phone's per-printer Off/On, read live
        self._forced = enabled           # None = follow PRINTERPILOT_PLATE_WATCH, read on every call
        self._lock = threading.RLock()
        self._tracks: dict[str, _Track] = {}
        self.last_error: str | None = None
        if self.enabled and store is not None:
            try:
                self._preload()
            except Exception as e:  # a bad read must not stop the hub starting
                self.last_error = f"preload: {type(e).__name__}: {e}"
                log.warning("plate watch could not read earlier episodes: %s", e)

    @property
    def enabled(self) -> bool:
        """Read from the environment on every call. NOTE what that does and does not buy: nothing outside a process can
        change its environment, so for the launchd-run hub the switch takes effect at the next hub start. It is
        read live only so that code inside the process (and the tests) cannot be left holding a stale answer."""
        if self._forced is not None:
            return self._forced
        return os.environ.get("PRINTERPILOT_PLATE_WATCH", "1") != "0"

    def _on_for(self, pid: str) -> bool:
        """The customer's per-printer "AI failure check" switch. DESIGN, not a placeholder: it is Off/On. A stored 0
        is Off; no stored value, or any non-zero value (60/300/900/3600 from existing phones), is On at this
        module's own ~5 s cadence. "How often" is not honoured because the check costs almost nothing."""
        if self.state is None:
            return True
        try:
            return bool(self.state.ai_check_on(pid))
        except Exception:
            return True                  # an unreadable setting must not silence the alert

    # ---- restart: an episode already announced must not vanish for a few seconds ------------------------
    def _preload(self) -> None:
        """Before the recorder closes the previous run's open recordings, pick up any plate-empty episode that was
        in force. Without it the alert would be absent from the list until the first frame after a restart, which
        the alert lifecycle reads as "recovered" and the notifier reads as a new episode."""
        for job_id, pid, file in self.store.open_job_rows():
            fired = self._fired_from_flags(job_id)
            if fired:
                tr = _Track(job_id, file)
                tr.fired = fired
                self._tracks[pid] = tr

    def _fired_from_flags(self, job_id: str) -> dict[str, Any] | None:
        last = None
        for at_ms, kind, text in self.store.flags_of(job_id):
            if text.startswith(EMPTY_FLAG_PREFIX):
                m = _WAS.search(text)
                last = {"at": datetime.fromtimestamp(at_ms / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                        "baseline": float(m.group(1)) / 100 if m else MIN_BASELINE, "now": 0.0}
            elif text.startswith(BACK_FLAG_PREFIX):
                last = None
        return last

    # ---- reads ----------------------------------------------------------------------------------------------
    def alerts_for(self, pid: str, file: str | None = None) -> list[dict[str, Any]]:
        """The alert dicts to show for this printer right now (empty when all is well). `file` is the printer's
        current file: an episode belongs to one print, so one for a different file is not shown."""
        with self._lock:
            if not self._on_for(pid):
                self._tracks.pop(pid, None)      # switched Off: the episode is over, the alert clears
                return []
            tr = self._tracks.get(pid)
            if not self.enabled or tr is None or tr.fired is None:
                return []
            if file is not None and tr.file is not None and file != tr.file:
                return []
            return [{"id": PLATE_ALERT_ID, "at": tr.fired["at"], "level": "error", "text": ALERT_TEXT}]

    def forget(self, pid: str) -> None:
        """The print ended (or the recording closed): the episode, if any, is over."""
        with self._lock:
            self._tracks.pop(pid, None)

    # ---- the write path (worker thread) ---------------------------------------------------------------------
    def observe(self, pid: str, job_id: str, file: str | None, at_ms: int, state: str, layer: int | None,
                jpeg: bytes) -> None:
        """One recorded frame. Never raises."""
        if not self.enabled or state != "printing" or not self._on_for(pid):
            return
        try:
            self._observe(pid, job_id, file, at_ms, layer, jpeg)
        except Exception as e:
            self.last_error = f"{pid}: {type(e).__name__}: {e}"
            log.exception("plate watch failed on a frame for %s", pid)

    def _observe(self, pid: str, job_id: str, file: str | None, at_ms: int, layer: int | None, jpeg: bytes) -> None:
        with self._lock:
            tr = self._tracks.get(pid)
            if tr is None or tr.job_id != job_id:
                tr = self._tracks[pid] = _Track(job_id, file)
            tr.file = file or tr.file
            if not tr.seeded:
                tr.seeded = True
                self._seed(tr, at_ms)
            if at_ms - tr.last_kept_ms < SAMPLE_GAP_S * 1000:
                return
            if tr.first_ms is None:
                tr.first_ms = at_ms
            tr.last_kept_ms = at_ms
        value = colour_fraction(jpeg)               # the expensive part, outside the lock
        if value is None:
            return
        with self._lock:
            if self._tracks.get(pid) is not tr:
                return
            if at_ms - (tr.first_ms or at_ms) >= WARMUP_S * 1000:
                tr.samples.append(value)
            self._judge(tr, pid, at_ms, layer)

    def _seed(self, tr: _Track, now_ms: int) -> None:
        """First frame of this recording since the hub started: rebuild the history from what is on disk, so a
        restart costs no blind spot. Thumbnails are used (they are what is stored; the measure is scale-free)."""
        if self.store is None:
            return
        try:
            lo = self.store.job_first_ms(tr.job_id)
            if lo is not None:
                tr.first_ms = lo
            if tr.fired is None:
                tr.fired = self._fired_from_flags(tr.job_id)
            last = 0
            for at_ms, state, path in self.store.seed_frames(tr.job_id, SEED_FRAMES, before_ms=now_ms):
                if state != "printing" or at_ms - last < SAMPLE_GAP_S * 1000 or at_ms - (lo or at_ms) < WARMUP_S * 1000:
                    continue
                v = colour_fraction(path) if path else None
                if v is not None:
                    last = at_ms
                    tr.samples.append(v)
            tr.last_kept_ms = max(tr.last_kept_ms, last)
        except Exception as e:
            self.last_error = f"seed: {type(e).__name__}: {e}"
            log.warning("plate watch could not rebuild history for %s: %s", tr.job_id, e)

    def _judge(self, tr: _Track, pid: str, at_ms: int, layer: int | None) -> None:
        s = list(tr.samples)
        if len(s) < RECENT:
            return
        recent = s[-RECENT:]
        if tr.fired is None:
            base = baseline_of(s)
            if base is None or base < MIN_BASELINE or not all(x < DROP_FRACTION * base for x in recent):
                return
            now = statistics.median(recent)
            tr.fired = {"at": datetime.fromtimestamp(at_ms / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                        "baseline": base, "now": now}
            self._flag(tr, at_ms, layer, "error",
                       f"{EMPTY_FLAG_PREFIX} (colour {now * 100:.0f}% of the picture, was {base * 100:.0f}%).")
        elif all(x >= RECOVER_FRACTION * tr.fired["baseline"] for x in recent):
            tr.fired = None
            self._flag(tr, at_ms, layer, "state", f"{BACK_FLAG_PREFIX}.")

    def _flag(self, tr: _Track, at_ms: int, layer: int | None, kind: str, text: str) -> None:
        if self.store is None:
            return
        try:
            self.store.add_flag(tr.job_id, datetime.fromtimestamp(at_ms / 1000, timezone.utc), layer, kind, text)
        except Exception as e:
            self.last_error = f"flag: {type(e).__name__}: {e}"
            log.warning("could not write the plate flag: %s", e)
