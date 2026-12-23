"""Persistent job queue. Each lease claim creates one execution attempt."""
import contextvars
import logging
import os
import threading
import time
import uuid
from .db import connect, insert, rows
from .domain import analyze, validation_errors
from .analysis import FIELDS, requested_model
from . import session
from .clock import utc_stamp as stamp

def uid():
    return uuid.uuid4().hex

def lease_seconds():
    return max(1.0, float(os.getenv("JOB_LEASE_SECONDS","90")))

def enqueue(c, key, kind, capture_id=None, finding_id=None, origin=None):
    # Serialize check-and-insert across workers and API processes.
    if not session.still_current():
        raise ValueError("演示数据已重置，请刷新")
    if not c.in_transaction:
        c.execute("BEGIN IMMEDIATE")
    if not c.execute("SELECT 1 FROM expected_tasks WHERE task_key=?", (key,)).fetchone():
        raise ValueError("任务不存在")
    if kind not in ("analyze","recover"):
        raise ValueError("未知作业类型")
    if kind == "analyze" and not c.execute(
        "SELECT 1 FROM collection_records WHERE capture_id=? AND task_key=?",(capture_id,key)).fetchone():
        raise ValueError("原始回答与任务不匹配")
    existing = c.execute("SELECT id,state FROM jobs WHERE task_key=? AND state IN ('queued','running')",(key,)).fetchone()
    if existing:
        job = dict(existing)
    else:
        if not finding_id:
            session.submit_allowed()
        job = {"id":uid(),"state":"queued"}
        c.execute("INSERT INTO jobs(id,task_key,kind,capture_id,state,created,origin) VALUES(?,?,?,?,?,?,?)",
                  (job["id"],key,kind,capture_id,"queued",time.time(),origin or ("auto" if finding_id else "manual")))
    c.execute("""UPDATE audit_findings SET job_id=?,resolution='queued'
        WHERE target_type='task' AND target_key=? AND kind IN
        ('missing','collection_failed','analysis_failed','stalled','evidence','completed_without_result','delivery_overdue')
        AND (resolution IS NULL OR resolution IN ('pending','manual','failed','queued'))""",(job["id"],key))
    if finding_id:
        c.execute("UPDATE audit_findings SET job_id=?,resolution='queued' WHERE id=?",(job["id"],finding_id))
    c.commit()
    return job

def claim():
    with connect() as c:
        c.execute("BEGIN IMMEDIATE")
        now=time.time()
        expired=c.execute("SELECT id,token FROM jobs WHERE state='running' AND lease_until<=?",(now,)).fetchall()
        for j in expired:
            c.execute("""UPDATE task_attempts SET state='timed_out',finished_at=?,error_code='lease_expired'
              WHERE job_id=? AND lease_token=? AND state='running'""",(stamp(),j["id"],j["token"]))
            c.execute("UPDATE jobs SET state='queued',token=NULL,lease_until=NULL,error='lease_expired' WHERE id=?",(j["id"],))
        j=c.execute("SELECT * FROM jobs WHERE state='queued' ORDER BY created,id LIMIT 1").fetchone()
        if not j:
            return None
        token=uid()
        attempt="ATT-"+uid()
        n=c.execute("SELECT COALESCE(MAX(attempt_no),0)+1 FROM task_attempts WHERE task_key=?",(j["task_key"],)).fetchone()[0]
        c.execute("UPDATE jobs SET state='running',token=?,lease_until=?,error=NULL WHERE id=?",(token,now+lease_seconds(),j["id"]))
        insert(c,"task_attempts",dict(attempt_id=attempt,task_key=j["task_key"],attempt_no=n,state="running",
          queued_at=stamp(),retry_count=n-1,worker_id="local-worker",source_mode=j["kind"],job_id=j["id"],lease_token=token,
          analysis_mode=session.mode(),model_name=requested_model(session.mode())))
        return dict(j,token=token,attempt_id=attempt)

def owns(c,j):
    return bool(c.execute("""SELECT 1 FROM jobs WHERE id=? AND token=? AND state='running'
      AND lease_until>?""",(j["id"],j["token"],time.time())).fetchone())

def renew(j):
    with connect() as c:
        c.execute("BEGIN IMMEDIATE")
        if not owns(c,j):
            return False
        c.execute("UPDATE jobs SET lease_until=? WHERE id=? AND token=?",(time.time()+lease_seconds(),j["id"],j["token"]))
        return True

def heartbeat(j,stop):
    while not stop.wait(lease_seconds()/3):
        try:
            if not renew(j):
                return
        except Exception:
            logging.exception("lease renewal failed")
            return

def persist_capture(j, capture):
    if not capture.get("raw_answer") or not capture.get("payload_valid") or capture.get("http_status") != 200:
        raise ValueError("采集结果校验失败")
    with connect() as c:
        c.execute("BEGIN IMMEDIATE")
        if not owns(c,j):
            return False
        insert(c,"collection_records",dict(capture,attempt_id=j["attempt_id"]))
        return True

def finish(j, result=None, mode=None, model=None, capture=None, error=None):
    with connect() as c:
        c.execute("BEGIN IMMEDIATE")
        if not owns(c,j):
            return False
        if error is None:
            from .db import decode
            if not capture or capture.get("task_key")!=j["task_key"]:
                raise ValueError("分析输入与业务任务不一致")
            stored = c.execute("SELECT * FROM collection_records WHERE capture_id=? AND task_key=?",
                               (capture["capture_id"],j["task_key"])).fetchone()
            if not stored:
                raise ValueError("采集记录尚未持久化")
            issues = validation_errors(result,decode(stored))
            if isinstance(result,dict):
                issues += result.get("_response_errors",[])
            else:
                result = {}
            # Preserve every received response, including schema/evidence failures. Invalid
            # scalar/array values are represented as NULL/empty in typed columns; the raw
            # model response preserves what was actually returned.
            values = {k:result.get(k) for k in FIELDS}
            for k in ("summary","evidence_text"):
                if not isinstance(values[k],str):
                    values[k] = None
            for k in ("brand_mentioned","recommended"):
                if not isinstance(values[k],bool):
                    values[k] = None
            for k in ("citation_urls","risk_flags"):
                if not isinstance(values[k],list) or any(not isinstance(v,str) for v in values[k]):
                    values[k] = []
            if issues:
                error = "分析校验失败："+"；".join(dict.fromkeys(e["message"] for e in issues))
            insert(c,"analysis_results",dict(values,result_id="ANA-"+uid(),task_key=j["task_key"],
                capture_id=capture["capture_id"],model_mode=mode,model_name=model,
                analyzed_at=stamp(),result_version=c.execute("SELECT COALESCE(MAX(result_version),0)+1 FROM analysis_results WHERE capture_id=?",(capture["capture_id"],)).fetchone()[0],
                attempt_id=j["attempt_id"],raw_model_response=result.get("raw_model_response"),
                validation_status="failed" if issues else "passed",validation_issues=issues))
        state="failed" if error else "completed"
        c.execute("UPDATE task_attempts SET state=?,finished_at=?,error_code=?,analysis_mode=COALESCE(?,analysis_mode),model_name=COALESCE(?,model_name) WHERE attempt_id=?",
                  ("analysis_failed" if error else "completed",stamp(),error,mode,model,j["attempt_id"]))
        c.execute("UPDATE jobs SET state=?,error=?,token=NULL,lease_until=NULL WHERE id=?",
                  (state,error,j["id"]))
        c.execute("""UPDATE audit_findings SET resolution=?,resolved_at=?
          WHERE job_id=? OR (target_type='task' AND target_key=? AND kind IN ('missing','collection_failed','analysis_failed','stalled','evidence','completed_without_result','delivery_overdue') AND (resolution IS NULL OR resolution IN ('pending','queued','manual','failed')) AND ?=0)""",("failed" if error else "recovered",stamp(),j["id"],j["task_key"],int(bool(error))))
        return True

def tick():
    j=claim()
    if not j:
        return False
    stop=threading.Event()
    ctx=contextvars.copy_context()
    thread=threading.Thread(target=ctx.run,args=(heartbeat,j,stop),daemon=True)
    thread.start()
    try:
        with connect() as c:
            task=dict(c.execute("SELECT * FROM expected_tasks WHERE task_key=?",(j["task_key"],)).fetchone())
            task["_asset"]=dict(c.execute("SELECT * FROM assets WHERE asset_id=?",(task["asset_id"],)).fetchone())
            task["_asset_name"]=task["_asset"]["asset_name"]
            task["_brand"]=dict(c.execute("SELECT * FROM assets WHERE asset_id=?",(task["brand_id"],)).fetchone())
            if j["kind"]=="recover":
                from .collector import collect_fixture
                capture=collect_fixture(c,task)
            else:
                capture=next((r for r in rows(c,"collection_records") if r["capture_id"]==j["capture_id"]),None)
        if not capture:
            raise ValueError("原始回答不存在")
        if not session.still_current():
            return True
        if j["kind"]=="recover" and not persist_capture(j,capture):
            return True
        result,mode,model=analyze(task,capture)
        finish(j,result,mode,model,capture)
    except Exception as exc:
        finish(j,error=str(exc)[:500] or type(exc).__name__)
    finally:
        stop.set()
        thread.join(timeout=2)
    return True

def run(stop):
    next_cleanup=time.monotonic()+60
    while not stop.is_set():
        try:
            if session.enabled():
                if time.monotonic()>=next_cleanup:
                    session.cleanup()
                    next_cleanup=time.monotonic()+60
                did_work=False
                for item in session.sessions():
                    if stop.is_set():
                        break
                    with session.use(item["id"],item["generation"],item["mode"]):
                        if not session.still_current():
                            continue
                        from . import audit
                        now=time.time()
                        if item["auto_audit"] and now-item["last_audit"]>=max(1,float(os.getenv("AUDIT_INTERVAL_SECONDS","60"))):
                            with connect() as c:
                                audit.save(c,auto=True)
                            session.mark_schedule("last_audit")
                        if item["auto_compensate"] and now-item["last_compensate"]>=max(1,float(os.getenv("AUTO_COMPENSATE_INTERVAL_SECONDS","5"))):
                            audit.compensate()
                            session.mark_schedule("last_compensate")
                        did_work=tick() or did_work
                if not did_work:
                    stop.wait(0.5)
            elif not tick():
                stop.wait(0.5)
        except Exception:
            logging.exception("worker loop")
            stop.wait(1)
