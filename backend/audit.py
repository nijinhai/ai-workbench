"""Inspect and reconcile durable findings; recovery is explicitly triggered."""
import os
import json
import logging
from datetime import timezone
import time
from collections import Counter
from datetime import datetime, time as daytime, timedelta
from .db import rows, connect
from .domain import snapshot, valid, capture_valid
from .clock import business_now, business_zone, parse_time
from .worker import uid, stamp, enqueue

ACTIONABLE = {"missing","collection_failed","analysis_failed","stalled","evidence","completed_without_result","delivery_overdue"}
OPEN = {"pending","queued","manual","failed",None}


def recovery_plan(c,key,caps=None):
    caps = caps if caps is not None else {r["capture_id"]:r for r in rows(c,"collection_records")}
    candidates=[r for r in caps.values() if r["task_key"]==key and capture_valid(r)]
    if candidates:
        chosen=max(candidates,key=lambda r:parse_time(r["captured_at"]))
        return "analyze",chosen["capture_id"]
    if c.execute("SELECT 1 FROM recovery_fixtures WHERE task_key=?",(key,)).fetchone():
        return "recover",None
    return None


def historical_metrics(tasks,caps,results,group,cutoff):
    chosen={}
    for r in sorted(results,key=lambda x:(parse_time(x["analyzed_at"]),x.get("result_version") or 0,x["result_id"])):
        if r["task_key"] in group and parse_time(r["analyzed_at"])<=cutoff and valid(r,caps.get(r.get("capture_id"))):
            chosen[r["task_key"]]=r
    done=list(chosen.values())
    return {"expected_tasks":len(group),"completed":len(done),
            "mention_rate":sum(r["brand_mentioned"] for r in done)/len(done) if done else None}


def inspect(c,now=None):
    now=now or business_now()
    tasks,caps,results,effective,invalid=snapshot(c)
    by_key={}
    for a in rows(c,"task_attempts"):
        by_key.setdefault(a["task_key"],[]).append(a)
    jobs={j["task_key"]:dict(j) for j in c.execute("SELECT * FROM jobs ORDER BY created,id")}
    corrections={r["group_key"] for r in c.execute("SELECT group_key FROM snapshot_corrections")}
    findings=[]
    warning=timedelta(hours=float(os.getenv("DELIVERY_WARNING_HOURS","24")))
    stale=timedelta(seconds=float(os.getenv("ATTEMPT_STALE_SECONDS","7200")))
    max_tries=int(os.getenv("AUTO_MAX_ATTEMPTS","3"))
    def add(kind,typ,key,detail,resolution="pending",plan=None):
        findings.append(dict(kind=kind,target_type=typ,target_key=key,detail=detail,resolution=resolution,
                             recovery_kind=plan[0] if plan else None,can_recover=bool(plan)))
    for key,t in tasks.items():
        due=parse_time(t["analysis_due_at"])
        start=datetime.combine(datetime.fromisoformat(t["business_date"]).date()+timedelta(days=1),daytime.min,business_zone())
        phase="已逾期" if now>=due else "交付预警" if due-now<=warning else "分析期"
        a=sorted(by_key.get(key,[]),key=lambda x:x["attempt_no"])
        latest=a[-1] if a else None
        job=jobs.get(key)
        active=bool(job and job["state"] in ("queued","running"))
        expired=bool(active and job["state"]=="running" and (job["lease_until"] or 0)<=time.time())
        plan=recovery_plan(c,key,caps) if key not in effective else None
        retries=c.execute("SELECT count(*) FROM jobs WHERE task_key=? AND origin='auto'",(key,)).fetchone()[0]
        resolution="queued" if active else "manual" if not plan or retries>=max_tries else "pending"
        if expired:
            add("stalled","task",key,"运行作业租约已过期，等待重新领取","queued",plan)
        # Only explicit replay/concurrency markers or overlapping live claims are duplicate anomalies.
        markers=[x for x in a if x.get("error_code") in ("REPLAY_DUPLICATE","CONCURRENT_ATTEMPT")]
        live=[x for x in a if x.get("job_id") and x["state"]=="running"]
        if markers:
            add("duplicate","task",key,"历史重复投递/并发标记："+ "、".join(sorted({x["error_code"] for x in markers})),"historical")
        if len(live)>1:
            add("duplicate_active","task",key,"发现多个正在运行的执行尝试","manual")
        if key in effective:
            if key in invalid:
                add("evidence_history","task",key,"历史分析校验失败，当前已有有效结果","historical")
            if latest and latest["state"] in ("analysis_failed","collection_failed","timed_out"):
                add("execution_history","task",key,"历史执行失败，当前有效结果仍可使用","historical")
            continue
        if active:
            if now>=due and not expired:
                add("delivery_overdue","task",key,"超过交付期限，恢复正在执行","queued",plan)
            continue
        historical_stale=any(x["state"] in ("running","queued") and not x.get("job_id")
                              and x.get("queued_at") and now-parse_time(x["queued_at"])>=stale for x in a)
        if historical_stale:
            add("stalled","task",key,"历史执行超过阶段时限",resolution,plan)
        if key in invalid:
            add("evidence","task",key,"分析结构或证据不一致",resolution,plan)
        elif latest and latest["state"] in ("collection_failed","analysis_failed","timed_out"):
            kind=latest["state"] if latest["state"]!="timed_out" else "stalled"
            if kind!="stalled" or not historical_stale:
                add(kind,"task",key,phase+"，"+(latest.get("error_code") or latest["state"]),resolution,plan)
        elif latest and latest["state"]=="completed":
            add("completed_without_result","task",key,"历史执行已标记完成，但缺少有效业务结果",resolution,plan)
        elif not historical_stale and now>=start and (now>=due-warning):
            add("missing","task",key,phase+"，缺少有效结果",resolution,plan)
    for s in rows(c,"metric_snapshots"):
        group={k for k,t in tasks.items() if all(t.get(f)==s.get(f) for f in ("brand_id","platform","business_date"))}
        actual=historical_metrics(tasks,caps,results,group,parse_time(s["generated_at"]))
        reported=s.get("reported_mention_rate")
        mismatch=(reported is None)!=(actual["mention_rate"] is None) or (reported is not None and actual["mention_rate"] is not None and abs(float(reported)-actual["mention_rate"])>0.0001)
        # Empty report rate on groups without samples is legitimate.
        if s["expected_tasks"]!=actual["expected_tasks"] or s["reported_completed"]!=actual["completed"] or mismatch:
            key="|".join(s[f] for f in ("brand_id","platform","business_date"))
            add("snapshot","group",key,f"快照完成 {s['reported_completed']}，当时有效明细 {actual['completed']}","corrected" if key in corrections else "manual")
    return findings


STAGES = (
    ("tasks","任务完整性检查",{"missing","completed_without_result","delivery_overdue"}),
    ("collection","采集完整性检查",{"collection_failed"}),
    ("analysis","分析完整性检查",{"analysis_failed"}),
    ("validation","结果有效性检查",{"evidence","evidence_history"}),
    ("execution","执行可靠性检查",{"stalled","duplicate","duplicate_active","execution_history"}),
    ("reports","报表一致性检查",{"snapshot"}),
)


def report_table(c):
    # Optional runtime table also works with existing version-4 session databases.
    c.execute("""CREATE TABLE IF NOT EXISTS audit_run_reports (
        run_id TEXT PRIMARY KEY REFERENCES audit_runs(id), trigger TEXT NOT NULL,
        started_at TEXT NOT NULL, finished_at TEXT NOT NULL, duration_ms REAL NOT NULL,
        scope TEXT NOT NULL, task_count INTEGER NOT NULL, status TEXT NOT NULL,
        report TEXT NOT NULL CHECK(json_valid(report)))""")


def store_report(c, report):
    report_table(c)
    c.execute("INSERT INTO audit_run_reports VALUES(?,?,?,?,?,?,?,?,?)",
              (report["id"],report["trigger"],report["started_at"],report["finished_at"],
               report["duration_ms"],report["scope"],report["task_count"],report["status"],json.dumps(report,ensure_ascii=False)))


def reports(c, run_id=None, limit=20):
    if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='audit_run_reports'").fetchone():
        return []
    if run_id:
        rows=c.execute("SELECT report FROM audit_run_reports WHERE run_id=?",(run_id,))
    else:
        rows=c.execute("SELECT report FROM audit_run_reports ORDER BY rowid DESC LIMIT ?",(limit,))
    return [json.loads(r[0]) for r in rows]


def save(c,auto=False,now=None):
    started=stamp()
    timer=time.perf_counter()
    run=uid()
    report={"id":run,"trigger":"auto" if auto else "manual","started_at":started,
            "scope":"全部任务","task_count":0,"status":"running","stages":[],
            "finding_count":0,"finding_task_count":0,"new_count":0,"pending_count":0,
            "pending_task_count":0,"resolved_count":0,"report_difference_count":0,"findings":[]}
    try:
        c.execute("BEGIN IMMEDIATE")
        report["task_count"]=c.execute("SELECT COUNT(*) FROM expected_tasks").fetchone()[0]
        c.execute("INSERT INTO audit_runs(id,created,clock_at,auto_compensate) VALUES(?,?,?,0)",
                  (run,started,(now or business_now()).isoformat()))
        previous=next((r for r in reports(c) if r["status"]=="completed"),None)
        findings=inspect(c,now)
        existing={(r["kind"],r["target_type"],r["target_key"]):dict(r) for r in
                  c.execute("SELECT * FROM audit_findings ORDER BY rowid")}
        seen=set()
        for f in findings:
            key=(f["kind"],f["target_type"],f["target_key"])
            seen.add(key)
            old=existing.get(key)
            f["is_new"]=old is None
            if old is None:
                report["new_count"]+=1
            if old:
                f["id"]=old["id"]
                state=f["resolution"]
                if old["resolution"] in ("recovered","corrected") and state in ("historical","corrected"):
                    state=old["resolution"]
                c.execute("UPDATE audit_findings SET detail=?,resolution=?,last_seen_at=? WHERE id=?",
                          (f["detail"],state,stamp(),f["id"]))
            else:
                f["id"]=uid()
                c.execute("""INSERT INTO audit_findings(id,run_id,kind,target_type,target_key,detail,resolution,last_seen_at)
                  VALUES(?,?,?,?,?,?,?,?)""",(f["id"],run,*key,f["detail"],f["resolution"],stamp()))
        _,_,_,effective,_=snapshot(c)
        for key,old in existing.items():
            if key not in seen and old["resolution"] in OPEN and key[0] in ACTIONABLE and key[2] in effective:
                c.execute("UPDATE audit_findings SET resolution='recovered',resolved_at=? WHERE id=?",(stamp(),old["id"]))
                report["resolved_count"]+=1
        # A worker may already have marked a finding recovered between inspections.
        # Compare with the previous report to count that resolution once.
        if previous:
            previously_open={(f["kind"],f["target_type"],f["target_key"]) for f in previous["findings"]
                             if f["resolution"] in OPEN and f["target_type"]=="task"}
            already_counted={key for key,old in existing.items()
                             if key not in seen and old["resolution"] in OPEN and key[0] in ACTIONABLE and key[2] in effective}
            report["resolved_count"]+=sum(key not in seen and key in existing
                and existing[key]["resolution"]=="recovered" and key not in already_counted for key in previously_open)
        pending=[f for f in findings if f["target_type"]=="task" and f["resolution"] in OPEN]
        report.update(status="completed",finding_count=len(findings),
                      finding_task_count=len({f["target_key"] for f in findings if f["target_type"]=="task"}),
                      pending_count=len(pending),pending_task_count=len({f["target_key"] for f in pending}),
                      report_difference_count=sum(f["target_type"]=="group" and f["resolution"]!="corrected" for f in findings),
                      findings=findings)
        for key,label,kinds in STAGES:
            matches=[f for f in findings if f["kind"] in kinds]
            report["stages"].append({"key":key,"label":label,"status":"completed","finding_count":len(matches)})
        report.update(finished_at=stamp(),duration_ms=round((time.perf_counter()-timer)*1000,2))
        store_report(c,report)
        c.commit()
        return {**report,"counts":dict(Counter(f["kind"] for f in findings))}
    except Exception as exc:
        c.rollback()
        logging.exception("audit inspection failed")
        # The shared inspection pass did not complete. Do not claim individual
        # checks succeeded or publish partial findings.
        report.update(status="failed",findings=[],finding_count=0,finding_task_count=0,new_count=0,
                      pending_count=0,pending_task_count=0,resolved_count=0,report_difference_count=0,
                      error="巡检执行失败，请查看服务日志",stages=[
                          {"key":k,"label":label,"status":"not_completed","finding_count":None}
                          for k,label,_ in STAGES])
        report.update(finished_at=stamp(),duration_ms=round((time.perf_counter()-timer)*1000,2))
        c.execute("INSERT INTO audit_runs(id,created,clock_at,auto_compensate) VALUES(?,?,?,0)",
                  (run,started,(now or business_now()).isoformat()))
        store_report(c,report)
        c.commit()
        return report


def compensate(run_id=None,manual=False,finding_id=None):
    """Shared recovery dispatcher. Only previously discovered, still-actionable findings."""
    from . import session
    max_tries=int(os.getenv("AUTO_MAX_ATTEMPTS","3"))
    cooldown=float(os.getenv("AUTO_RETRY_COOLDOWN_SECONDS","300"))
    with connect() as c:
        records=[dict(r) for r in c.execute("SELECT * FROM audit_findings WHERE target_type='task' ORDER BY rowid DESC")]
    queued=[]
    seen=set()
    for f in records:
        if finding_id and f["id"]!=finding_id:
            continue
        key=f["target_key"]
        if key in seen or f["kind"] not in ACTIONABLE or f["resolution"] not in OPEN:
            continue
        seen.add(key)
        with connect() as c:
            c.execute("BEGIN IMMEDIATE")
            current={x["target_key"]:x for x in inspect(c) if x["kind"] in ACTIONABLE}
            candidate=current.get(key)
            if not candidate or candidate["resolution"]=="queued":
                continue
            if not manual and session.scope.get() and not session.settings().get("auto_compensate"):
                break
            if c.execute("SELECT 1 FROM jobs WHERE task_key=? AND state IN ('queued','running')",(key,)).fetchone():
                continue
            count,last=c.execute("SELECT COUNT(*),MAX(created) FROM jobs WHERE task_key=? AND origin='auto'",(key,)).fetchone()
            if not manual and (count>=max_tries or (last and time.time()-last<cooldown)):
                continue
            plan=recovery_plan(c,key)
            if not plan:
                c.execute("UPDATE audit_findings SET resolution='manual' WHERE target_key=? AND resolution IN ('pending','failed')",(key,))
                continue
            if manual:
                session.submit_allowed()
            queued.append(enqueue(c,key,*plan,finding_id=f["id"],origin="manual" if manual else "auto"))
    return queued
