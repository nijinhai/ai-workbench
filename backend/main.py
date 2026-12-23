import json
import threading
import os
from contextlib import asynccontextmanager
from collections import Counter
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from .db import ROOT, SCHEMA, connect, init, insert, rows
from .domain import snapshot, capture_valid, validation_errors
from .analysis import requested_model
from .worker import enqueue, run, uid, stamp
from .clock import parse_time
from . import audit, session
from .seed import load_seed as import_seed

@asynccontextmanager
async def lifespan(app):
    if session.enabled():
        session.initialize()
    else:
        init()
    stop = threading.Event()
    thread = threading.Thread(target=run,args=(stop,),daemon=True)
    thread.start()
    yield
    stop.set()
    thread.join(timeout=2)

app = FastAPI(title="AI 数据采集与分析工作台",version="1.0",lifespan=lifespan)
app.add_middleware(CORSMiddleware,allow_origins=["http://localhost:5173","http://127.0.0.1:5173"],
                   allow_methods=["GET","POST"],allow_headers=["Content-Type"],allow_credentials=True)

@app.middleware("http")
async def demo_scope(request:Request,call_next):
    if not session.enabled() or not request.url.path.startswith("/api/") or request.method=="OPTIONS":
        return await call_next(request)
    # Create a session only through bootstrap; other requests can never create one implicitly.
    try:
        row,new = session.resolve(request.cookies.get("workbench_demo"),request.client.host if request.client else "unknown",
                                  create=request.url.path=="/api/v1/session")
        if not row:
            return JSONResponse({"detail":"请先初始化演示会话"},status_code=409)
        with session.use(row["id"],row["generation"],row["mode"]):
            response=await call_next(request)
        if new:
            response.set_cookie("workbench_demo",row["id"],httponly=True,samesite="lax",
                                secure=os.getenv("DEMO_SECURE_COOKIE","0")=="1",max_age=48*3600,path="/")
        return response
    except ValueError as exc:
        return JSONResponse({"detail":str(exc)},status_code=429)


@app.get("/healthz")
def healthz():
    return {"status":"ok","service":"ai-workbench"}


@app.get("/api/v1/session")
def demo_session():
    row=session.settings()
    return {"demo":session.enabled(),"analysis_mode":row.get("mode",session.mode()),
            "auto_audit":bool(row.get("auto_audit")),"auto_compensate":bool(row.get("auto_compensate")),
            "live_remaining":max(0,session.limit("DEMO_SESSION_LIVE_LIMIT",80)-row.get("live_used",0))}


@app.post("/api/v1/session/reset")
def demo_reset():
    session.reset()
    return {"status":"reset"}


class SessionConfig(BaseModel):
    mode:str|None=None
    auto_audit:bool|None=None
    auto_compensate:bool|None=None


@app.post("/api/v1/session/config")
def demo_config(body:SessionConfig):
    session.configure(body.model_dump(exclude_none=True))
    return demo_session()


@app.post("/api/v1/import")
def load_seed():
    try:
        with connect() as c:
            return import_seed(c)
    except Exception:
        raise HTTPException(422,"种子数据导入失败")


def listing(c, brand="", asset="", platform="", date=""):
    tasks,caps,results,eff,invalid = snapshot(c)
    attempts = {}
    for a in rows(c,"task_attempts"):
        attempts.setdefault(a["task_key"],[]).append(a)
    jobs = {r["task_key"]:{k:v for k,v in dict(r).items() if k!="token"} for r in c.execute("SELECT * FROM jobs ORDER BY created")}
    assets = {a["asset_id"]:a for a in rows(c,"assets")}
    usable_captures = {cid for cid, cap in caps.items() if capture_valid(cap)}
    collected_keys = {caps[cid]["task_key"] for cid in usable_captures}
    analyzed_keys = {r["task_key"] for r in results
                     if r["capture_id"] in usable_captures and caps[r["capture_id"]]["task_key"] == r["task_key"]}
    out = []
    for k,t in tasks.items():
        if brand and t["brand_id"] != brand or asset and t["asset_id"] != asset or platform and t["platform"] != platform or date and t["business_date"] != date:
            continue
        a = sorted(attempts.get(k,[]),key=lambda x:x.get("attempt_no",0))
        j = jobs.get(k)
        status = j["state"] if j and j["state"] in ("queued","running","failed") else a[-1]["state"] if a else "missing"
        out.append(dict(t,asset_name=assets[t["asset_id"]]["asset_name"],status=status,
                        attempts=len(a),error=a[-1].get("error_code","") if a else "",
                        effective=k in eff, invalid=k in invalid,
                        collected=k in collected_keys, analyzed=k in analyzed_keys,
                        result=eff.get(k),job=j))
    return out

@app.get("/api/v1/options")
def options():
    with connect() as c:
        return {"assets":rows(c,"assets"),"connectors":rows(c,"connectors"),
                "analysis_mode":session.mode(),
                "analysis_model":requested_model(session.mode()),
                "dates":sorted({t["business_date"] for t in rows(c,"expected_tasks")})}

def stage_matches(task, stage):
    return {
        "all": True, "collected": task["collected"], "uncollected": not task["collected"],
        "analyzed": task["analyzed"], "unanalyzed": task["collected"] and not task["analyzed"],
        "invalid_result": task["analyzed"] and not task["effective"],
        "effective": task["effective"], "ineffective": not task["effective"],
    }[stage]


@app.get("/api/v1/tasks")
def tasks(brand:str="",asset:str="",platform:str="",date:str="",stage:str="all"):
    if stage not in {"all","collected","uncollected","analyzed","unanalyzed","invalid_result","effective","ineffective"}:
        raise HTTPException(422,"未知链路阶段")
    with connect() as c:
        c.execute("BEGIN")
        return [t for t in listing(c,brand,asset,platform,date) if stage_matches(t,stage)]


def metrics(items):
    done = [x for x in items if x["effective"]]
    n = len(items)
    return {"expected":n,"completed":len(done),"incomplete":n-len(done),
            "completion_rate":len(done)/n if n else 0,
            "mention_rate":sum(x["result"]["brand_mentioned"] for x in done)/len(done) if done else None,
            "recommendation_rate":sum(x["result"]["recommended"] for x in done)/len(done) if done else None,
            "collected":sum(x["collected"] for x in items),
            "analyzed":sum(x["analyzed"] for x in items),
            "gaps": {stage:sum(stage_matches(t,stage) for t in items)
                     for stage in ("uncollected","unanalyzed","invalid_result")}}


@app.get("/api/v1/overview")
def overview(brand:str="",asset:str="",platform:str="",date:str=""):
    with connect() as c:
        c.execute("BEGIN")
        items = listing(c,brand,asset,platform,date)
        assets = {a["asset_id"]:a for a in rows(c,"assets")}
        current = audit.inspect(c)
        keys = {t["task_key"] for t in items}
        abnormal_keys = {f["target_key"] for f in current if f["target_type"]=="task" and f["target_key"] in keys and f["resolution"] in ("pending","queued","manual","failed")}
    platforms = {p:metrics([t for t in items if t["platform"]==p]) for p in dict.fromkeys(t["platform"] for t in items)}
    asset_metrics = [dict(asset_id=a,asset_name=assets[a]["asset_name"],asset_type=assets[a]["asset_type"],
                          brand_id=assets[a]["brand_id"],brand_name=assets[a]["brand_name"],
                          **metrics([t for t in items if t["asset_id"]==a]))
                     for a in dict.fromkeys(t["asset_id"] for t in items)]
    dates = sorted({t["business_date"] for t in items})
    trends = [dict(date=d,**metrics([t for t in items if t["business_date"]==d])) for d in dates]
    return dict(metrics(items), platforms=platforms, assets=asset_metrics, dates=dates, trends=trends,
                abnormal=len(abnormal_keys))


@app.get("/api/v1/task")
def detail(key:str):
    with connect() as c:
        c.execute("BEGIN")
        item = next((x for x in listing(c) if x["task_key"]==key),None)
        if not item:
            raise HTTPException(404,"任务不存在")
        records = {table:[r for r in rows(c,table) if r["task_key"]==key]
                   for table in ("task_attempts","collection_records","analysis_results")}
        records["collection_records"].sort(key=lambda r:(parse_time(r["captured_at"]),r["capture_id"]))
        records["analysis_results"].sort(key=lambda r:(parse_time(r["analyzed_at"]),r["result_version"],r["result_id"]))
        records["task_attempts"].sort(key=lambda r:r["attempt_no"])
        for attempt in records["task_attempts"]:
            attempt.pop("lease_token",None)
        captures = {r["capture_id"]:r for r in records["collection_records"]}
        for result in records["analysis_results"]:
            errors = validation_errors(result,captures.get(result["capture_id"]))
            for issue in result.get("validation_issues") or []:
                if issue not in errors:
                    errors.append(issue)
            result["validation"] = {"passed":not errors and result.get("validation_status")!="failed","errors":errors}
            result["is_effective"] = bool(item["result"] and result["result_id"]==item["result"]["result_id"])
        for capture in records["collection_records"]:
            capture["usable"] = capture_valid(capture)
        return {"task":item,
                "can_recover":bool(c.execute("SELECT 1 FROM recovery_fixtures WHERE task_key=?",(key,)).fetchone()),
                **records}

class Action(BaseModel):
    task_key:str
    capture_id:str | None = None

@app.post("/api/v1/analyze")
def reanalyze(body:Action):
    with connect() as c:
        capture = c.execute("SELECT 1 FROM collection_records WHERE capture_id=? AND task_key=?",
                            (body.capture_id,body.task_key)).fetchone()
        if not capture:
            raise HTTPException(404,"原始回答不存在或不属于该任务")
        return enqueue(c,body.task_key,"analyze",body.capture_id)

@app.post("/api/v1/recover")
def recover(body:Action):
    with connect() as c:
        fixture = c.execute("SELECT 1 FROM recovery_fixtures WHERE task_key=?",(body.task_key,)).fetchone()
        if not fixture:
            raise HTTPException(422,"此任务没有离线补采样本")
        return enqueue(c,body.task_key,"recover")

@app.get("/api/v1/jobs/{job_id}")
def job_status(job_id:str):
    with connect() as c:
        r = c.execute("SELECT * FROM jobs WHERE id=?",(job_id,)).fetchone()
        if not r:
            raise HTTPException(404,"任务不存在")
        return {k:v for k,v in dict(r).items() if k!="token"}

@app.post("/api/v1/audit")
def audit_run(auto_compensate:bool=False):
    with connect() as c:
        report=audit.save(c)
        if report["status"]=="failed":
            return JSONResponse(report,status_code=500)
        return report

@app.get("/api/v1/audit/reports")
def audit_reports():
    with connect() as c:
        return audit.reports(c)


@app.get("/api/v1/audit/reports/{run_id}")
def audit_report(run_id:str):
    with connect() as c:
        result=audit.reports(c,run_id)
        if not result:
            raise HTTPException(404,"巡检报告不存在")
        return result[0]


@app.post("/api/v1/audit/compensate")
def audit_compensate():
    return {"queued":audit.compensate(manual=True)}

class FindingAction(BaseModel):
    finding_id:str

@app.post("/api/v1/audit/recover")
def audit_recover(body:FindingAction):
    try:
        return {"queued":audit.compensate(finding_id=body.finding_id,manual=True)}
    except ValueError as exc:
        raise HTTPException(422,str(exc))

@app.get("/api/v1/findings")
def findings(brand:str="",asset:str="",platform:str="",date:str="",current:bool=False,history:bool=False,category:str="all"):
    with connect() as c:
        tasks=listing(c,brand,asset,platform,date)
        keys={t["task_key"] for t in tasks}
        groups={"|".join(t[f] for f in ("brand_id","platform","business_date")) for t in tasks}
        saved=[dict(r) for r in c.execute("""SELECT f.*,a.created AS discovered_at,j.state AS job_state,j.error AS job_error,j.kind AS recovery_kind
            FROM audit_findings f JOIN audit_runs a ON a.id=f.run_id LEFT JOIN jobs j ON j.id=f.job_id ORDER BY f.rowid""")]
        indexed={(r["kind"],r["target_type"],r["target_key"]):r for r in saved}
        live=audit.inspect(c)
        if current or category!="all":
            records=[]
            for f in live:
                old=indexed.get((f["kind"],f["target_type"],f["target_key"]),{})
                records.append({**old,**f})
            if category=="recovery":
                records=[r for r in indexed.values() if r["resolution"] in ("recovered","corrected","queued","failed") or r.get("job_id")]
            elif category=="history":
                records=[r for r in records if r["resolution"]=="historical"]
            elif category=="reports":
                records=[r for r in records if r["target_type"]=="group"]
            elif category=="pending":
                records=[r for r in records if r["target_type"]=="task" and r["resolution"] in ("pending","queued","manual","failed")]
        else:
            records=saved if history else list(indexed.values())
        corrections={r["group_key"]:json.loads(r["payload"]) for r in c.execute("SELECT group_key,payload FROM snapshot_corrections ORDER BY created")}
        for f in records:
            if f["target_type"]=="group" and f["target_key"] in corrections:
                f["correction"]=corrections[f["target_key"]]
        return [f for f in records if (f["target_type"]=="task" and f["target_key"] in keys)
                or (f["target_type"]=="group" and f["target_key"] in groups)]


@app.get("/api/v1/audit/status")
def audit_status():
    with connect() as c:
        records=audit.inspect(c)
        last=c.execute("SELECT created FROM audit_runs ORDER BY rowid DESC LIMIT 1").fetchone()
    return {"last_run_at":last[0] if last else None,
            "pending_tasks":len({r["target_key"] for r in records if r["target_type"]=="task" and r["resolution"] in ("pending","manual","failed")}),
            "recovering_tasks":len({r["target_key"] for r in records if r["target_type"]=="task" and r["resolution"]=="queued"}),
            "report_differences":sum(r["target_type"]=="group" and r["resolution"]!="corrected" for r in records)}


class Group(BaseModel):
    group_key:str

@app.post("/api/v1/correct-snapshot")
def correct_snapshot(body:Group):
    from .domain import snapshot
    with connect() as c:
        c.execute("BEGIN IMMEDIATE")
        groups = body.group_key.split("|")
        if len(groups) != 3:
            raise HTTPException(422,"分组键格式错误")
        brand,platform,date = groups
        tasks,caps,results,_,_ = snapshot(c)
        keys = [k for k,t in tasks.items() if (t["brand_id"],t["platform"],t["business_date"]) == (brand,platform,date)]
        if not keys:
            raise HTTPException(404,"统计分组不存在")
        original=next((r for r in rows(c,"metric_snapshots") if (r["brand_id"],r["platform"],r["business_date"])==(brand,platform,date)),None)
        if not original:
            raise HTTPException(404,"历史快照不存在")
        payload=dict(brand_id=brand,platform=platform,business_date=date,generated_at=original["generated_at"],
                     original={"completed":original["reported_completed"],"mention_rate":original["reported_mention_rate"]},
                     **audit.historical_metrics(tasks,caps,results,set(keys),parse_time(original["generated_at"])))
        if c.execute("SELECT 1 FROM snapshot_corrections WHERE group_key=?",(body.group_key,)).fetchone():
            return payload
        # A correction initiated from the live view must also have a persisted discovery.
        latest = c.execute("SELECT id FROM audit_runs ORDER BY rowid DESC LIMIT 1").fetchone()
        recorded = latest and c.execute("SELECT 1 FROM audit_findings WHERE run_id=? AND kind='snapshot' AND target_key=?", (latest["id"],body.group_key)).fetchone()
        if not recorded:
            finding = next((f for f in audit.inspect(c) if f["kind"]=="snapshot" and f["target_key"]==body.group_key),None)
            if finding:
                run_id = uid()
                c.execute("INSERT INTO audit_runs(id,created,clock_at,auto_compensate) VALUES(?,?,?,0)",
                          (run_id,stamp(),audit.business_now().isoformat()))
                c.execute("INSERT INTO audit_findings(id,run_id,kind,target_type,target_key,detail) VALUES(?,?,?,?,?,?)",
                          (uid(),run_id,"snapshot","group",body.group_key,finding["detail"]))
        c.execute("INSERT INTO snapshot_corrections VALUES(?,?,?,?)",(uid(),body.group_key,stamp(),json.dumps(payload,ensure_ascii=False)))
        c.execute("UPDATE audit_findings SET resolution='corrected',resolved_at=? WHERE target_type='group' AND target_key=?",(stamp(),body.group_key))
        return payload

if (ROOT/"frontend"/"dist").exists():
    app.mount("/", StaticFiles(directory=ROOT/"frontend"/"dist", html=True),name="frontend")
