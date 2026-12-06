"""Tests assume one fixed local time zone: several build times from naive local datetimes and compare them with fixed dates."""
import os
import time

os.environ["TZ"] = "Europe/Zurich"
if hasattr(time, "tzset"):
    time.tzset()
