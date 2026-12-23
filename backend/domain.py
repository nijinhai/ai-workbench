import os
from urllib.parse import urlsplit
from .analysis import FIELDS, AnalysisResponseError, live, mock, requested_model
from .db import rows
from .clock import parse_time

def capture_valid(capture):
    return bool(capture and capture.get("payload_valid") and capture.get("http_status") == 200
                and (capture.get("raw_answer") or "").strip())


def validation_errors(result, capture):
    if not isinstance(result, dict):
        return [{"code": "structure", "message": "分析结构无效"}]
    if not capture_valid(capture):
        return [{"code": "capture", "message": "原始采集不可用"}]
    errors = []
    if result.get("task_key") != capture.get("task_key") or result.get("capture_id") != capture.get("capture_id"):
        errors.append({"code": "association", "message": "任务或采集关联不一致"})
    evidence = result.get("evidence_text")
    if not isinstance(evidence, str) or not evidence.strip() or evidence not in capture["raw_answer"]:
        errors.append({"code": "evidence", "message": "证据原文无法在原始回答中找到", "evidence_text": evidence})
    urls = result.get("citation_urls")
    if not isinstance(urls, list) or any(not isinstance(u, str) or u != capture.get("source_url") or not legal_url(u) for u in urls):
        errors.append({"code": "citation", "message": "引用来源不匹配", "citation_urls": urls,
                       "source_url": capture.get("source_url")})
    flags = result.get("risk_flags")
    if (not isinstance(result.get("brand_mentioned"), bool) or not isinstance(result.get("recommended"), bool)
            or not isinstance(result.get("summary"), str) or not result["summary"].strip() or not isinstance(flags, list)
            or any(not isinstance(flag, str) for flag in flags)):
        errors.append({"code": "structure", "message": "分析字段类型不符合要求"})
    if result.get("recommended") is True and result.get("brand_mentioned") is False:
        errors.append({"code":"structure","message":"未提及目标时不能标记为推荐"})
    return errors


def legal_url(url):
    try:
        parsed = urlsplit(url)
        return parsed.scheme in ("http","https") and bool(parsed.hostname) and not parsed.username and not parsed.password
    except ValueError:
        return False


def valid(result, capture):
    return isinstance(result,dict) and result.get("validation_status") != "failed" and not validation_errors(result, capture)

def snapshot(c):
    tasks = {r["task_key"]: r for r in rows(c, "expected_tasks")}
    captures = {r["capture_id"]: r for r in rows(c, "collection_records")}
    results = rows(c, "analysis_results")
    effective = {}
    invalid = set()
    for r in sorted(results, key=lambda x: (parse_time(x["analyzed_at"]), x.get("result_version") or 0, x["result_id"])):
        if valid(r, captures.get(r.get("capture_id"))):
            effective[r["task_key"]] = r
        else:
            invalid.add(r["task_key"])
    return tasks, captures, results, effective, invalid

def analyze(task, capture):
    if not capture_valid(capture) or task["task_key"] != capture.get("task_key"):
        raise ValueError("分析输入的采集记录无效或与业务任务不一致")
    from .session import mode as analysis_mode
    mode = analysis_mode()
    if mode == "mock":
        output = mock(task,capture)
        model = requested_model(mode)
        raw = {"content":output}
    elif mode == "live":
        try:
            output,model,raw = live(task,capture)
        except AnalysisResponseError as exc:
            # A received but unparseable provider response is persisted as an invalid result.
            return {"task_key":task["task_key"],"capture_id":capture["capture_id"],
                    "raw_model_response":exc.raw_response,
                    "_response_errors":[{"code":"structure","message":str(exc)}]},mode,exc.model
    else:
        raise ValueError("ANALYSIS_MODE must be mock or live")
    # Provider metadata, task IDs and status are always assigned by the application.
    result = {k:output[k] for k in FIELDS if isinstance(output,dict) and k in output}
    result.update(task_key=task["task_key"],capture_id=capture["capture_id"],raw_model_response=raw)
    if not isinstance(output,dict) or set(output) != set(FIELDS):
        result["_response_errors"] = [{"code":"structure","message":"模型 JSON 必须且仅包含六个约定字段"}]
    return result,mode,model
