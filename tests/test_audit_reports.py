from fastapi.testclient import TestClient
import pytest
from backend import audit, db
from backend.main import app
from backend.worker import tick


@pytest.fixture
def api(tmp_path,monkeypatch):
    monkeypatch.setattr(db,"DB",tmp_path/"test.sqlite3")
    monkeypatch.setenv("DEMO_SESSIONS","0")
    import backend.main as main
    monkeypatch.setattr(main,"run",lambda stop:stop.wait())
    with TestClient(app) as client:
        client.post("/api/v1/import")
        yield client


def test_reports_repeat_and_history(api):
    first=api.post("/api/v1/audit").json()
    assert first["status"]=="completed" and first["task_count"]==144
    assert first["new_count"]==first["finding_count"]>0
    assert sum(s["finding_count"] for s in first["stages"])==first["finding_count"]
    second=api.post("/api/v1/audit").json()
    assert second["new_count"]==0 and second["pending_count"]>0
    assert second["resolved_count"]==0
    assert [r["id"] for r in api.get("/api/v1/audit/reports").json()]==[second["id"],first["id"]]
    assert api.get("/api/v1/audit/reports/"+first["id"]).json()["new_count"]==first["new_count"]
    with db.connect() as c:
        assert c.execute("SELECT count(*) FROM jobs").fetchone()[0]==0


def test_report_after_recovery(api):
    first=api.post("/api/v1/audit").json()
    f=next(f for f in first["findings"] if f["kind"]=="missing" and f["can_recover"])
    assert api.post("/api/v1/audit/recover",json={"finding_id":f["id"]}).json()["queued"]
    assert tick()
    second=api.post("/api/v1/audit").json()
    assert second["resolved_count"]>=1
    assert second["pending_count"]<first["pending_count"]


def test_inspection_failure_persisted_without_recovery(api,monkeypatch):
    def fail(*args,**kwargs):
        raise RuntimeError("inspection failure")
    monkeypatch.setattr(audit,"inspect",fail)
    response=api.post("/api/v1/audit")
    assert response.status_code==500
    report=response.json()
    assert report["status"]=="failed" and all(s["status"]=="not_completed" for s in report["stages"])
    assert api.get("/api/v1/audit/reports").json()[0]["id"]==report["id"]
    with db.connect() as c:
        assert c.execute("SELECT count(*) FROM jobs").fetchone()[0]==0
        assert c.execute("SELECT count(*) FROM audit_findings").fetchone()[0]==0


def test_concurrent_reports_do_not_duplicate_findings(api):
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=2) as pool:
        reports=list(pool.map(lambda _:api.post("/api/v1/audit").json(),range(2)))
    assert sorted(r["new_count"] for r in reports)==[0,max(r["finding_count"] for r in reports)]
    with db.connect() as c:
        assert c.execute("SELECT count(*) FROM audit_findings").fetchone()[0]==reports[0]["finding_count"]
        assert c.execute("SELECT count(*) FROM jobs").fetchone()[0]==0
