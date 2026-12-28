"""Wave 69: the length of one logged activity can be put right in place (Jarvis: "correction: the run was 40 minutes,
not 32"). Only a live row, only the minutes, with an audit row."""

from __future__ import annotations

import pytest
from webhelpers import Site

RUN = {"activity": "run", "minutes": "32", "notes": "5 km"}


def test_the_minutes_change_in_place(site: Site) -> None:
    site.web.post("/log/activity", RUN)
    (row,) = site.rows("activity_log")
    assert site.web.post(f"/log/activity/{row['id']}/minutes", {"minutes": "40"}).status_code == 303
    (now,) = site.rows("activity_log")
    assert now["duration_min"] == 40
    assert [now[k] for k in ("activity_as_stated", "notes", "original_text")] == [
        row[k] for k in ("activity_as_stated", "notes", "original_text")
    ]
    last = site.rows("audit_log")[-1]
    assert (last["table_name"], last["row_id"], last["action"]) == ("activity_log", row["id"], "update")


@pytest.mark.parametrize("minutes", ["0", "-5", "1441", "abc", ""])
def test_a_bad_length_changes_nothing(site: Site, minutes: str) -> None:
    site.web.post("/log/activity", RUN)
    (row,) = site.rows("activity_log")
    site.web.post(f"/log/activity/{row['id']}/minutes", {"minutes": minutes})
    assert site.rows("activity_log")[0]["duration_min"] == 32


def test_a_missing_or_deleted_row_is_refused(site: Site) -> None:
    audits = len(site.rows("audit_log"))
    site.web.post("/log/activity/99/minutes", {"minutes": "40"})
    assert site.rows("activity_log") == [] and len(site.rows("audit_log")) == audits
