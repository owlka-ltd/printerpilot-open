"""When a print will finish, in words (`models.finish_words`), held to the table every language shares."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from printerpilot_hub import eta_history, tune
from printerpilot_hub.models import finish_words, fmt_eta

TABLE = json.loads((Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "finish_time_cases.json").read_text())


def _at(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


# RED IF: the day is judged by hours rather than calendar day, the zone argument is ignored, an ordinal suffix is wrong
# (11th to 13th especially), or a day already gone is given "+1".
@pytest.mark.parametrize("case", TABLE["cases"], ids=[c["name"] for c in TABLE["cases"]])
def test_the_shared_table(case):
    assert finish_words(_at(case["at"]), _at(case["now"]), ZoneInfo(case["tz"])) == case["text"]


def test_the_hubs_finish_string_follows_the_rule():
    # RED IF: `fmt_eta` goes back to "%a %H:%M" for a finish that is today or later.
    now = datetime(2026, 12, 29, 12, 0).astimezone()
    assert fmt_eta(now + timedelta(hours=1), now) == "13:00"
    assert fmt_eta(now + timedelta(days=1), now) == "12:00 +1"
    assert fmt_eta(now + timedelta(days=2), now) == "Thursday 31st at 12:00"
    # A day already gone keeps the old weekday form.
    assert fmt_eta(now - timedelta(days=1), now) == "Mon 12:00"


def test_history_and_diagnosis_use_the_same_words():
    # RED IF: the ETA history or the diagnosis formats a future finish with its own clock-only pattern.
    later = datetime.now(timezone.utc) + timedelta(days=4)
    words = finish_words(later)
    assert " at " in words
    assert eta_history._finish_str(later.timestamp()) == words
    assert tune._clock(later.timestamp()) == words
    assert tune._clock(None) == "unknown"
