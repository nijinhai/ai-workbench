"""Business time can be frozen for demonstrations. Leases always use real time."""
import os
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

def business_zone():
    return ZoneInfo(os.getenv("BUSINESS_TZ", "Asia/Shanghai"))

def parse_time(value):
    dt = datetime.fromisoformat(value.replace("Z","+00:00"))
    return dt.replace(tzinfo=business_zone()) if dt.tzinfo is None else dt

def business_now():
    frozen = os.getenv("BUSINESS_NOW")
    return parse_time(frozen) if frozen else datetime.now(business_zone())

def utc_stamp():
    return datetime.now(timezone.utc).isoformat()
