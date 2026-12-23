from .db import rows
from .worker import uid, stamp

def collect_fixture(c, task):
    """Replay an offline connector fixture as a new immutable observation."""
    fixture = next((r for r in rows(c,"recovery_fixtures") if r["task_key"] == task["task_key"]), None)
    if not fixture or not fixture.get("raw_answer") or not fixture.get("source_url"):
        raise ValueError("缺少可用的离线补采样本")
    return dict(capture_id="CAP-"+uid(), task_key=task["task_key"], asset_id=task["asset_id"],
        platform=task["platform"], business_date=task["business_date"], intent_id=task["intent_id"],
        question=task["question"], raw_answer=fixture["raw_answer"], source_url=fixture["source_url"],
        source_kind="simulated_recovery", captured_at=stamp(), http_status=200, payload_valid=True)
