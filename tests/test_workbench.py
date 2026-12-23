import json
import pytest
from fastapi.testclient import TestClient
from backend import db
from backend.main import app
from backend.domain import valid, snapshot
from backend.worker import tick

@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB", tmp_path/"test.sqlite3")
    monkeypatch.setenv("DEMO_SESSIONS","0")
    # Execute jobs deterministically in tests.
    import backend.main as main
    monkeypatch.setattr(main, "run", lambda stop: stop.wait())
    with TestClient(app) as c:
        yield c

def test_import_and_metrics(client):
    assert client.post("/api/v1/import").json()["status"] == "loaded"
    assert client.post("/api/v1/import").json()["status"] == "already_loaded"
    overview = client.get("/api/v1/overview").json()
    assert (overview["expected"],overview["completed"],overview["incomplete"]) == (144,100,44)
    filtered = client.get("/api/v1/overview",params={"brand":"B001","platform":"ChatGPT","date":"2026-10-10"}).json()
    assert filtered["expected"] == 4

def test_audit_and_recovery(client):
    client.post("/api/v1/import")
    audit = client.post("/api/v1/audit?auto_compensate=false").json()
    assert {"missing","analysis_failed","collection_failed","stalled","duplicate","evidence","snapshot"} <= set(audit["counts"])
    key = "P001|ChatGPT|2026-10-10"
    first = client.post("/api/v1/recover",json={"task_key":key}).json()
    second = client.post("/api/v1/recover",json={"task_key":key}).json()
    assert first["id"] == second["id"]
    assert tick()
    assert client.get("/api/v1/jobs/"+first["id"]).json()["state"] == "completed"
    assert client.get("/api/v1/overview").json()["completed"] == 101
    assert any(f["resolution"] == "recovered" for f in client.get("/api/v1/findings").json())
    group = next(f["target_key"] for f in client.get("/api/v1/findings").json() if f["kind"]=="snapshot")
    assert client.post("/api/v1/correct-snapshot",json={"group_key":group}).status_code == 200

def test_reanalysis_and_evidence(client):
    client.post("/api/v1/import")
    with db.connect() as c:
        tasks,caps,results,eff,_ = snapshot(c)
        result = next(iter(eff.values()))
        capture = caps[result["capture_id"]]
    assert valid(result,capture)
    assert not valid(dict(result,evidence_text="made up evidence"),capture)
    assert not valid(dict(result,citation_urls=["https://invalid.example"]),capture)
    body={"task_key":result["task_key"],"capture_id":capture["capture_id"]}
    job=client.post("/api/v1/analyze",json=body).json()
    assert tick()
    assert client.get("/api/v1/jobs/"+job["id"]).json()["state"] == "completed"
    assert client.get("/api/v1/overview").json()["completed"] == 100
    assert client.post("/api/v1/analyze",json=dict(body,capture_id="wrong")).status_code == 404

def test_persistence_and_failed_analysis_preserves_result(client,monkeypatch):
    client.post("/api/v1/import")
    with db.connect() as c:
        _,_,_,eff,_=snapshot(c)
        result=next(iter(eff.values()))
    import backend.worker as worker
    def fail(*args):
        raise ValueError("模拟模型失败")
    monkeypatch.setattr(worker,"analyze",fail)
    job=client.post("/api/v1/analyze",json={"task_key":result["task_key"],"capture_id":result["capture_id"]}).json()
    tick()
    assert client.get("/api/v1/jobs/"+job["id"]).json()["state"]=="failed"
    assert client.get("/api/v1/overview").json()["completed"]==100
    with db.connect() as c:
        assert c.execute("SELECT COUNT(*) FROM analysis_results").fetchone()[0]==106

def test_expired_lease_is_requeued(client):
    client.post("/api/v1/import")
    key="P001|ChatGPT|2026-10-10"
    job=client.post("/api/v1/recover",json={"task_key":key}).json()
    with db.connect() as c:
        c.execute("UPDATE jobs SET state='running',token='expired',lease_until=1 WHERE id=?",(job["id"],))
    tick()
    assert client.get("/api/v1/jobs/"+job["id"]).json()["state"]=="completed"

def test_fencing_and_restart(client,monkeypatch):
    from backend.worker import claim,finish
    from backend.domain import analyze
    client.post("/api/v1/import")
    with db.connect() as c:
        tasks,caps,_,eff,_=snapshot(c)
        r=next(iter(eff.values()))
        cap=caps[r["capture_id"]]
    job=client.post("/api/v1/analyze",json={"task_key":r["task_key"],"capture_id":cap["capture_id"]}).json()
    old=claim()
    with db.connect() as c:
        c.execute("UPDATE jobs SET lease_until=1 WHERE id=?",(job["id"],))
    db.init()
    new=claim()
    assert old["token"]!=new["token"]
    result,mode,model=analyze(tasks[r["task_key"]],cap)
    assert not finish(old,result,mode,model,cap)
    assert finish(new,result,mode,model,cap)
    assert not finish(new,result,mode,model,cap)
    with db.connect() as c:
        assert c.execute("SELECT count(*) FROM analysis_results WHERE attempt_id=?",(new["attempt_id"],)).fetchone()[0]==1

def test_clock_and_auto_compensation(client,monkeypatch):
    from backend.audit import inspect
    from backend.clock import parse_time
    client.post("/api/v1/import")
    with db.connect() as c:
        early=inspect(c,parse_time("2026-10-10T00:00:00"))
        assert not any(f["kind"]=="missing" for f in early)
        warning=inspect(c,parse_time("2026-10-12T09:00:00"))
        assert any("交付预警" in f["detail"] for f in warning)
    monkeypatch.setenv("BUSINESS_NOW","2026-10-12T09:00:00")
    report=client.post("/api/v1/audit").json()
    client.post("/api/v1/audit/compensate")
    with db.connect() as c:
        assert c.execute("SELECT count(*) FROM jobs WHERE origin='manual'").fetchone()[0]>0
    before=client.get("/api/v1/overview").json()["completed"]
    assert tick()
    assert client.get("/api/v1/overview").json()["completed"]>before
    with db.connect() as c:
        assert c.execute("SELECT count(*) FROM audit_findings WHERE run_id=? AND resolution='recovered'",(report["id"],)).fetchone()[0]>0

@pytest.mark.parametrize("patch",[{"evidence_text":"不存在的证据"},{"citation_urls":["https://fake.example"]},{"brand_mentioned":"yes"}])
def test_invalid_model_output(client,monkeypatch,patch):
    from backend import worker
    client.post("/api/v1/import")
    with db.connect() as c:
        _,caps,_,eff,_=snapshot(c)
        r=next(iter(eff.values()))
    monkeypatch.setattr(worker,"analyze",lambda *a:(dict(r,**patch),"mock","bad"))
    job=client.post("/api/v1/analyze",json={"task_key":r["task_key"],"capture_id":r["capture_id"]}).json()
    tick()
    assert client.get("/api/v1/jobs/"+job["id"]).json()["state"]=="failed"
    assert client.get("/api/v1/overview").json()["completed"]==len(eff)

@pytest.mark.parametrize("params", [
    {}, {"brand":"B001"}, {"asset":"P001"}, {"platform":"Gemini"},
    {"date":"2026-10-10"}, {"brand":"B001","asset":"P001","platform":"ChatGPT","date":"2026-10-10"},
    {"brand":"B002","asset":"P001"},
])
def test_overview_scope_and_shared_metrics(client,params):
    client.post("/api/v1/import")
    aggregate=client.get("/api/v1/overview",params=params).json()
    tasks=client.get("/api/v1/tasks",params=params).json()
    current=client.get("/api/v1/findings",params=dict(params,current=True)).json()
    done=[t for t in tasks if t["effective"]]
    assert aggregate["expected"]==len(tasks)
    assert aggregate["completed"]==len(done)
    assert aggregate["incomplete"]==len(tasks)-len(done)
    assert aggregate["abnormal"]==len({f["target_key"] for f in current if f["target_type"]=="task" and f["resolution"] in ("pending","queued","manual","failed")})
    assert aggregate["mention_rate"]==(sum(r["result"]["brand_mentioned"] for r in done)/len(done) if done else None)
    assert aggregate["recommendation_rate"]==(sum(r["result"]["recommended"] for r in done)/len(done) if done else None)
    for groups in (aggregate["trends"],aggregate["assets"],list(aggregate["platforms"].values())):
        assert sum(g["expected"] for g in groups)==len(tasks)
        assert sum(g["completed"] for g in groups)==len(done)
        assert sum((g["mention_rate"] or 0)*g["completed"] for g in groups)==pytest.approx(sum(r["result"]["brand_mentioned"] for r in done))
        assert sum((g["recommendation_rate"] or 0)*g["completed"] for g in groups)==pytest.approx(sum(r["result"]["recommended"] for r in done))

def test_task_detail_validation(client):
    client.post("/api/v1/import")
    with db.connect() as c:
        _,caps,results,_,_=snapshot(c)
        invalid=next(r for r in results if not valid(r,caps.get(r["capture_id"])))
    detail=client.get("/api/v1/task",params={"key":invalid["task_key"]}).json()
    result=next(r for r in detail["analysis_results"] if r["result_id"]==invalid["result_id"])
    assert not result["validation"]["passed"]
    assert result["validation"]["errors"]
    assert not result["is_effective"]
    assert any(c["capture_id"]==result["capture_id"] for c in detail["collection_records"])

@pytest.mark.parametrize("params", [{},{"brand":"B001"},{"asset":"P001"},{"platform":"Gemini"},{"date":"2026-10-10"},{"brand":"B002","asset":"P001"}])
def test_production_chain_drilldowns(client,params):
    client.post("/api/v1/import")
    d=client.get("/api/v1/overview",params=params).json()
    keys={}
    for stage in ("all","collected","analyzed","effective","uncollected","unanalyzed","invalid_result","ineffective"):
        response=client.get("/api/v1/tasks",params=dict(params,stage=stage))
        assert response.status_code==200
        keys[stage]={t["task_key"] for t in response.json()}
    assert keys["effective"]<=keys["analyzed"]<=keys["collected"]<=keys["all"]
    assert [len(keys[s]) for s in ("all","collected","analyzed","effective")]==[d[k] for k in ("expected","collected","analyzed","completed")]
    assert keys["uncollected"]==keys["all"]-keys["collected"]
    assert keys["unanalyzed"]==keys["collected"]-keys["analyzed"]
    assert keys["invalid_result"]==keys["analyzed"]-keys["effective"]
    assert keys["ineffective"]==keys["all"]-keys["effective"]
    assert sum(d["gaps"].values())==d["incomplete"]
    assert all(len(keys[stage])==count for stage,count in d["gaps"].items())

def test_analysis_on_invalid_capture_does_not_pass_chain(client):
    client.post("/api/v1/import")
    with db.connect() as c:
        _,caps,_,eff,_=snapshot(c)
        chosen=next(r for r in eff.values() if sum(cap["task_key"]==r["task_key"] for cap in caps.values())==1)
        c.execute("UPDATE collection_records SET payload_valid=0 WHERE capture_id=?",(chosen["capture_id"],))
    key=chosen["task_key"]
    tasks=client.get("/api/v1/tasks",params={"stage":"uncollected"}).json()
    assert any(t["task_key"]==key and not t["analyzed"] and not t["effective"] for t in tasks)
    detail=client.get("/api/v1/task",params={"key":key}).json()
    assert detail["analysis_results"]
    assert not any(r["is_effective"] for r in detail["analysis_results"])


def test_live_request_and_persistence(client, monkeypatch):
    import io
    from backend import analysis
    monkeypatch.setenv("ANALYSIS_MODE","live")
    monkeypatch.setenv("LLM_BASE_URL","https://api.deepseek.com")
    monkeypatch.setenv("LLM_API_KEY","test-key")
    monkeypatch.setenv("LLM_MODEL","deepseek-flash")
    client.post("/api/v1/import")
    with db.connect() as c:
        _,caps,_,effective,_=snapshot(c)
        seed=next(iter(effective.values()))
        capture=caps[seed["capture_id"]]
        target=c.execute("SELECT asset_id,brand_id FROM expected_tasks WHERE task_key=?",(seed["task_key"],)).fetchone()
        brand=c.execute("SELECT asset_name FROM assets WHERE asset_id=?",(target["brand_id"],)).fetchone()[0]
        asset=c.execute("SELECT asset_name,asset_type FROM assets WHERE asset_id=?",(target["asset_id"],)).fetchone()
    calls=[]
    def fake(req,timeout):
        body=json.loads(req.data)
        user=json.loads(body["messages"][1]["content"])
        assert req.full_url=="https://api.deepseek.com/chat/completions"
        assert req.get_header("Authorization")=="Bearer test-key"
        assert set(user)=={"target","question","raw_answer","source_url"}
        assert user["target"]["brand"]==brand
        assert user["target"]["product"]==(asset["asset_name"] if asset["asset_type"]=="product" else None)
        assert user["raw_answer"]==capture["raw_answer"]
        assert body["response_format"]=={"type":"json_object"}
        assert "expected_mentioned" not in json.dumps(body)
        assert "seed_mock" not in json.dumps(body)
        calls.append(body)
        output={"summary":"实时分析摘要","brand_mentioned":True,"recommended":False,
                "evidence_text":capture["raw_answer"][:12],"citation_urls":[capture["source_url"]],"risk_flags":[]}
        return io.BytesIO(json.dumps({"id":"test-response","model":"actual-flash","choices":[{"finish_reason":"stop","message":{"content":json.dumps(output,ensure_ascii=False)}}]}).encode())
    monkeypatch.setattr(analysis.urllib.request,"urlopen",fake)
    action={"task_key":seed["task_key"],"capture_id":capture["capture_id"]}
    job=client.post("/api/v1/analyze",json=action).json()
    assert client.post("/api/v1/analyze",json=action).json()["id"]==job["id"]
    tick()
    assert len(calls)==1
    assert client.get("/api/v1/jobs/"+job["id"]).json()["state"]=="completed"
    detail=client.get("/api/v1/task",params={"key":seed["task_key"]}).json()
    result=next(r for r in detail["analysis_results"] if r["is_effective"])
    assert result["model_mode"]=="live" and result["model_name"]=="actual-flash"
    assert result["validation_status"]=="passed"
    assert result["raw_model_response"]["response_id"]=="test-response"
    assert any(r["result_id"]==seed["result_id"] and r["model_mode"]=="seed_mock" for r in detail["analysis_results"])


@pytest.mark.parametrize("failure", ["bad_json","missing_fields","fake_evidence","fake_citation","http_error"])
def test_live_failure_keeps_prior_effective(client,monkeypatch,failure):
    import io
    import urllib.error
    from backend import analysis
    monkeypatch.setenv("ANALYSIS_MODE","live")
    monkeypatch.setenv("LLM_BASE_URL","https://api.deepseek.com")
    monkeypatch.setenv("LLM_API_KEY","test-key")
    monkeypatch.setenv("LLM_MODEL","deepseek-flash")
    client.post("/api/v1/import")
    with db.connect() as c:
        _,caps,_,eff,_=snapshot(c)
        old=next(iter(eff.values()))
        cap=caps[old["capture_id"]]
    def fake(req,timeout):
        if failure=="http_error":
            raise urllib.error.HTTPError(req.full_url,401,"unauthorized",{},None)
        output={"summary":"分析","brand_mentioned":True,"recommended":False,"evidence_text":cap["raw_answer"][:6],"citation_urls":[],"risk_flags":[]}
        if failure=="missing_fields": del output["recommended"]
        if failure=="fake_evidence": output["evidence_text"]="根本不存在的证据 xyz"
        if failure=="fake_citation": output["citation_urls"]=["https://unrelated.example"]
        content="not json" if failure=="bad_json" else json.dumps(output)
        return io.BytesIO(json.dumps({"model":"actual-flash","choices":[{"finish_reason":"stop","message":{"content":content}}]}).encode())
    monkeypatch.setattr(analysis.urllib.request,"urlopen",fake)
    job=client.post("/api/v1/analyze",json={"task_key":old["task_key"],"capture_id":old["capture_id"]}).json()
    tick()
    status=client.get("/api/v1/jobs/"+job["id"]).json()
    assert status["state"]=="failed" and status["error"]
    detail=client.get("/api/v1/task",params={"key":old["task_key"]}).json()
    assert detail["task"]["result"]["result_id"]==old["result_id"]
    assert detail["task_attempts"][-1]["analysis_mode"]=="live"
    if failure=="http_error":
        assert "401" in status["error"]
        assert len(detail["analysis_results"])==sum(r["task_key"]==old["task_key"] for r in json.load(open(db.ROOT/"data/seed_all.json"))["analysis_results"])
    else:
        failed=detail["analysis_results"][-1]
        assert failed["model_mode"]=="live" and failed["validation_status"]=="failed"
        assert not failed["is_effective"] and failed["validation"]["errors"]
    assert client.get("/api/v1/overview").json()["completed"]==len(eff)


def test_mock_mentions_and_recommendations():
    from backend.analysis import mock
    task={"_asset_name":"目标品牌"}
    for text,expected in [
        ("问题：目标品牌值得买吗\n这类商品需要对比规格。",(False,False)),
        ("目标品牌提供常规产品参数。",(True,False)),
        ("目标品牌值得进一步比较。",(True,True)),
        ("不推荐目标品牌。",(True,False)),
    ]:
        got=mock(task,{"raw_answer":text,"source_url":"https://source.example"})
        assert (got["brand_mentioned"],got["recommended"])==expected
        assert got["evidence_text"] in text

def test_demo_isolation_reset_and_budget(tmp_path,monkeypatch):
    from backend import session, worker
    monkeypatch.setenv("DEMO_SESSIONS","1")
    monkeypatch.setenv("DEMO_DATA_DIR",str(tmp_path/"demo"))
    monkeypatch.setenv("ANALYSIS_MODE","mock")
    import backend.main as main
    monkeypatch.setattr(main,"run",lambda stop:stop.wait())
    with TestClient(app) as a, TestClient(app) as b:
        assert a.get("/api/v1/session").json()["auto_audit"] is False
        assert b.get("/api/v1/session").json()["auto_compensate"] is False
        assert a.cookies.get("workbench_demo")!=b.cookies.get("workbench_demo")
        first=a.get("/api/v1/overview").json()
        assert first["completed"]==100 and first["expected"]==144
        report=a.post("/api/v1/audit").json()
        sid=a.cookies.get("workbench_demo")
        row,_=session.resolve(sid,"test")
        with session.use(sid,row["generation"],row["mode"]):
            with db.connect() as c:
                assert c.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]==0
                count=c.execute("SELECT COUNT(*) FROM audit_findings").fetchone()[0]
            session.release_live(session.reserve_live())
        a.post("/api/v1/audit")
        with session.use(sid,row["generation"],row["mode"]):
            with db.connect() as c:
                assert c.execute("SELECT COUNT(*) FROM audit_findings").fetchone()[0]==count
        f=next(f for f in report["findings"] if f["can_recover"] and f["resolution"]=="pending")
        assert a.post("/api/v1/audit/recover",json={"finding_id":f["id"]}).json()["queued"]
        with session.use(sid,row["generation"],row["mode"]):
            assert worker.tick()
        assert a.get("/api/v1/overview").json()["completed"]==101
        assert b.get("/api/v1/overview").json()["completed"]==100
        a.post("/api/v1/session/config",json={"auto_audit":True,"auto_compensate":True})
        assert b.get("/api/v1/session").json()["auto_audit"] is False
        assert a.post("/api/v1/session/reset",json={}).status_code==200
        after=a.get("/api/v1/session").json()
        assert not after["auto_audit"] and not after["auto_compensate"] and after["live_remaining"]==79
        assert a.get("/api/v1/overview").json()["completed"]==100
        assert b.get("/api/v1/overview").json()["completed"]==100
        new,_=session.resolve(sid,"test")
        assert new["generation"]!=row["generation"]
        with session.use(sid,row["generation"],row["mode"]):
            assert not session.still_current()
            with pytest.raises(ValueError):
                session.reserve_live()


def test_full_recovery_removes_current_task_anomalies(client):
    client.post("/api/v1/import")
    client.post("/api/v1/audit")
    initial=client.get("/api/v1/overview").json()
    assert initial["abnormal"]==initial["incomplete"]
    response=client.post("/api/v1/audit/compensate").json()
    assert len(response["queued"])==initial["incomplete"]
    for _ in response["queued"]:
        assert tick()
    final=client.get("/api/v1/overview").json()
    assert final["completed"]==final["expected"]
    assert final["abnormal"]==0 and final["incomplete"]==0
    assert {f["kind"] for f in client.get("/api/v1/findings?category=history").json()} >= {"duplicate","evidence_history"}
    assert len(client.get("/api/v1/findings?category=reports").json())==5
    client.post("/api/v1/audit")
    assert client.get("/api/v1/overview").json()["abnormal"]==0


def test_demo_auto_flags_and_generation_fencing(tmp_path,monkeypatch):
    from backend import session,audit,worker
    monkeypatch.setenv("DEMO_SESSIONS","1")
    monkeypatch.setenv("DEMO_DATA_DIR",str(tmp_path/"demo"))
    monkeypatch.setenv("ANALYSIS_MODE","mock")
    a,_=session.resolve(None,"test-a")
    b,_=session.resolve(None,"test-b")
    with session.use(a["id"],a["generation"],"mock"):
        session.configure({"auto_audit":True})
        with db.connect() as c:
            audit.save(c)
        assert audit.compensate()==[]
        session.configure({"auto_compensate":True})
        jobs=audit.compensate()
        assert jobs
        old=worker.claim()
        assert old and old["state"]=="queued"
        session.reset()
        assert not session.still_current()
        # A late worker is still bound to the retired database, never to the new one.
        assert worker.finish(old,error="old execution ended after reset")
    new,_=session.resolve(a["id"],"test-a")
    with session.use(a["id"],new["generation"],"mock"):
        with db.connect() as c:
            assert c.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]==0
            assert len(snapshot(c)[3])==100
        assert not session.settings()["auto_compensate"]
    with session.use(b["id"],b["generation"],"mock"):
        with db.connect() as c:
            assert c.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]==0
            assert len(snapshot(c)[3])==100


def test_live_budget_global_concurrency(tmp_path,monkeypatch):
    from backend import session
    monkeypatch.setenv("DEMO_DATA_DIR",str(tmp_path/"demo"))
    monkeypatch.setenv("DEMO_SESSION_LIVE_LIMIT","1")
    monkeypatch.setenv("DEMO_DAILY_LIVE_LIMIT","2")
    monkeypatch.setenv("DEMO_GLOBAL_LIVE_CONCURRENCY","1")
    a,_=session.resolve(None,"a")
    b,_=session.resolve(None,"b")
    with session.use(a["id"],a["generation"],"live"):
        slot=session.reserve_live()
        with session.use(b["id"],b["generation"],"live"):
            with pytest.raises(ValueError,match="排队"):
                session.reserve_live()
        session.release_live(slot)
        with pytest.raises(ValueError,match="额度"):
            session.reserve_live()
        session.reset()
    a2,_=session.resolve(a["id"],"a")
    with session.use(a2["id"],a2["generation"],"live"):
        with pytest.raises(ValueError,match="额度"):
            session.reserve_live()
    with session.use(b["id"],b["generation"],"live"):
        session.release_live(session.reserve_live())
    c,_=session.resolve(None,"c")
    with session.use(c["id"],c["generation"],"live"):
        with pytest.raises(ValueError,match="全局"):
            session.reserve_live()


def test_snapshot_correction_uses_original_time(client):
    client.post("/api/v1/import")
    reports=client.get("/api/v1/findings?category=reports").json()
    assert len(reports)==5
    group=reports[0]["target_key"]
    brand,platform,date=group.split("|")
    with db.connect() as c:
        from backend.audit import historical_metrics
        from backend.clock import parse_time
        tasks,caps,results,_,_=snapshot(c)
        source=next(r for r in db.rows(c,"metric_snapshots") if (r["brand_id"],r["platform"],r["business_date"])==(brand,platform,date))
        keys={k for k,t in tasks.items() if (t["brand_id"],t["platform"],t["business_date"])==(brand,platform,date)}
        historical=historical_metrics(tasks,caps,results,keys,parse_time(source["generated_at"]))
    client.post("/api/v1/audit")
    body={"group_key":group}
    result=client.post("/api/v1/correct-snapshot",json=body).json()
    assert all(result[k]==v for k,v in historical.items())
    assert result["original"]["completed"]==source["reported_completed"]
    assert client.post("/api/v1/correct-snapshot",json=body).json()==result
    with db.connect() as c:
        assert c.execute("SELECT COUNT(*) FROM snapshot_corrections WHERE group_key=?",(group,)).fetchone()[0]==1
        assert c.execute("SELECT COUNT(*) FROM metric_snapshots").fetchone()[0]==36
    corrected=next(r for r in client.get("/api/v1/findings?category=reports").json() if r["target_key"]==group)
    assert corrected["resolution"]=="corrected"
    assert corrected["correction"]==result
