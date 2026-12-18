"""Meta's activity log lands in English whatever language the connected Facebook login uses."""

import json
from datetime import datetime

from core.connect import meta_locale as L
from core.connect.meta_mcp import activity_rows

WINDOW = (datetime(2026, 12, 8, 17, 33), datetime(2026, 12, 18, 14, 0))


def test_dates_in_any_language():
    assert L.parse_datetime("12/16/2026 at 8:24 PM", WINDOW) == datetime(2026, 12, 16, 20, 24)
    assert L.parse_datetime("16/12/2026 அன்று, 8:24 PM மணிக்கு", WINDOW) == datetime(2026, 12, 16, 20, 24)
    assert L.parse_datetime("16/12/2026, 20:24", WINDOW) == datetime(2026, 12, 16, 20, 24)
    assert L.parse_datetime("12/16/2026 at 12:05 AM") == datetime(2026, 12, 16, 0, 5)


def test_day_month_order_follows_the_window_then_the_language():
    # 10/12 could be 10 Dec or 12 Oct: the dates we asked for decide
    assert L.parse_datetime("10/12/2026 அன்று, 9:00 AM மணிக்கு", WINDOW) == datetime(2026, 12, 10, 9, 0)
    assert L.parse_datetime("12/10/2026 at 9:00 AM", WINDOW) == datetime(2026, 12, 10, 9, 0)
    # no window: English "at" is month first, other languages day first
    assert L.parse_datetime("05/12/2026 at 9:00 PM") == datetime(2026, 5, 12, 21, 0)
    assert L.parse_datetime("05/12/2026 அன்று, 9:00 PM மணிக்கு") == datetime(2026, 12, 5, 21, 0)


def test_tamil_status_change_lands_in_english():
    extra = {"old_value": "செயல்பாட்டில்", "new_value": "செயற்படாநிலை",
             "run_status": {"old_value": 1, "new_value": 7}, "type": "run_status"}
    entry = {"event_type": "Ad set status updated", "actor_id": "1", "actor_name": "Owner", "object_id": "2",
             "object_name": "Lookalike", "application_name": "Power Editor",
             "datetime": "16/12/2026 அன்று, 8:24 PM மணிக்கு", "extra_data": json.dumps(extra)}
    raw = {"input": {"start_time": "2026-12-08T17:33:00+05:30"},
           "result_raw": json.dumps({"result": json.dumps([entry])})}
    [row] = activity_rows(raw)
    assert row["datetime_ist"] == "2026-12-16 20:24"
    assert (row["old_value"], row["new_value"]) == ("Active", "Inactive")


def test_english_text_is_left_alone():
    assert L.english_side("Brand Trust Static – Copy", {"type": "name"}, "old_value") == "Brand Trust Static – Copy"
    assert L.parse_datetime("no date here") is None
