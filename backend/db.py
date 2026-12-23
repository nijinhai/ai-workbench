"""SQLite schema and transactional migration from the original payload schema."""
import contextvars
import json
import os
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = Path(os.getenv("WORKBENCH_DB", str(ROOT / "workbench.sqlite3")))
VERSION = 4
database_path = contextvars.ContextVar("database_path",default=None)

def current_db():
    return database_path.get() or DB

# SQL types and constraints are deliberately explicit. JSON is limited to arrays
# and optional provider output.
TABLES = {
    "connectors": """connector_id TEXT PRIMARY KEY NOT NULL, platform TEXT NOT NULL UNIQUE,
      connector_type TEXT, collection_mode TEXT, endpoint TEXT, auth_mode TEXT,
      rate_limit_per_minute INTEGER CHECK(rate_limit_per_minute>0), enabled INTEGER CHECK(enabled IN (0,1)), note TEXT""",
    "assets": """asset_id TEXT PRIMARY KEY NOT NULL, asset_type TEXT NOT NULL CHECK(asset_type IN ('brand','product')),
      asset_name TEXT NOT NULL, brand_id TEXT NOT NULL REFERENCES assets(asset_id) DEFERRABLE INITIALLY DEFERRED,
      brand_name TEXT, industry TEXT, official_domain TEXT, reference_claim TEXT,
      active INTEGER CHECK(active IN (0,1)), tenant_id TEXT NOT NULL""",
    "intents": """intent_id TEXT PRIMARY KEY NOT NULL, asset_id TEXT NOT NULL REFERENCES assets(asset_id),
      intent_type TEXT, question TEXT NOT NULL, scenario TEXT, language TEXT""",
    "expected_tasks": """task_key TEXT PRIMARY KEY NOT NULL, asset_id TEXT NOT NULL REFERENCES assets(asset_id),
      brand_id TEXT NOT NULL REFERENCES assets(asset_id), tenant_id TEXT NOT NULL,
      intent_id TEXT NOT NULL REFERENCES intents(intent_id), platform TEXT NOT NULL REFERENCES connectors(platform),
      business_date TEXT NOT NULL, question TEXT NOT NULL, analysis_due_at TEXT NOT NULL, priority TEXT,
      UNIQUE(asset_id,platform,business_date), CHECK(task_key=asset_id||'|'||platform||'|'||business_date)""",
    "jobs": """id TEXT PRIMARY KEY NOT NULL, task_key TEXT NOT NULL REFERENCES expected_tasks(task_key),
      kind TEXT NOT NULL CHECK(kind IN ('analyze','recover')), capture_id TEXT REFERENCES collection_records(capture_id),
      state TEXT NOT NULL CHECK(state IN ('queued','running','completed','failed')),
      token TEXT, lease_until REAL, created REAL NOT NULL, error TEXT, origin TEXT NOT NULL DEFAULT 'manual'""",
    "task_attempts": """attempt_id TEXT PRIMARY KEY NOT NULL, task_key TEXT NOT NULL REFERENCES expected_tasks(task_key),
      attempt_no INTEGER NOT NULL, state TEXT NOT NULL, queued_at TEXT, finished_at TEXT, retry_count INTEGER,
      error_code TEXT, worker_id TEXT, source_mode TEXT, job_id TEXT REFERENCES jobs(id),
      lease_token TEXT, analysis_mode TEXT, model_name TEXT, UNIQUE(task_key,attempt_no)""",
    "collection_records": """capture_id TEXT PRIMARY KEY NOT NULL, task_key TEXT NOT NULL REFERENCES expected_tasks(task_key),
      asset_id TEXT REFERENCES assets(asset_id), platform TEXT, business_date TEXT, intent_id TEXT REFERENCES intents(intent_id),
      question TEXT, raw_answer TEXT, source_url TEXT, source_kind TEXT, captured_at TEXT,
      http_status INTEGER, payload_valid INTEGER CHECK(payload_valid IN (0,1)),
      attempt_id TEXT REFERENCES task_attempts(attempt_id), UNIQUE(capture_id,task_key)""",
    "analysis_results": """result_id TEXT PRIMARY KEY NOT NULL, task_key TEXT NOT NULL REFERENCES expected_tasks(task_key),
      capture_id TEXT NOT NULL, model_mode TEXT, model_name TEXT,
      brand_mentioned INTEGER CHECK(brand_mentioned IN (0,1)), recommended INTEGER CHECK(recommended IN (0,1)),
      sentiment TEXT, citation_urls TEXT NOT NULL CHECK(json_valid(citation_urls) AND json_type(citation_urls)='array'),
      evidence_text TEXT, summary TEXT, risk_flags TEXT NOT NULL CHECK(json_valid(risk_flags) AND json_type(risk_flags)='array'),
      analyzed_at TEXT NOT NULL, result_version INTEGER NOT NULL, attempt_id TEXT REFERENCES task_attempts(attempt_id),
      raw_model_response TEXT CHECK(raw_model_response IS NULL OR json_valid(raw_model_response)),
      validation_status TEXT CHECK(validation_status IN ('passed','failed')),
      validation_issues TEXT CHECK(validation_issues IS NULL OR json_valid(validation_issues)),
      FOREIGN KEY(capture_id,task_key) REFERENCES collection_records(capture_id,task_key)""",
    "metric_snapshots": """_id TEXT PRIMARY KEY NOT NULL, brand_id TEXT NOT NULL REFERENCES assets(asset_id),
      platform TEXT NOT NULL REFERENCES connectors(platform), business_date TEXT NOT NULL, expected_tasks INTEGER,
      reported_completed INTEGER, reported_mention_rate REAL, generated_at TEXT NOT NULL""",
    "recovery_fixtures": """task_key TEXT PRIMARY KEY NOT NULL REFERENCES expected_tasks(task_key),
      recovery_mode TEXT, raw_answer TEXT, source_url TEXT, expected_mentioned INTEGER CHECK(expected_mentioned IN (0,1)), notes TEXT""",
    "audit_runs": """id TEXT PRIMARY KEY NOT NULL, created TEXT NOT NULL, clock_at TEXT, auto_compensate INTEGER""",
    "audit_findings": """id TEXT PRIMARY KEY NOT NULL, run_id TEXT NOT NULL REFERENCES audit_runs(id),
      kind TEXT NOT NULL, target_type TEXT NOT NULL, target_key TEXT NOT NULL, detail TEXT NOT NULL,
      resolution TEXT, job_id TEXT REFERENCES jobs(id), resolved_at TEXT, last_seen_at TEXT""",
    "snapshot_corrections": """id TEXT PRIMARY KEY NOT NULL, group_key TEXT NOT NULL, created TEXT NOT NULL,
      payload TEXT NOT NULL CHECK(json_valid(payload))""",
}
JSON_FIELDS = {"citation_urls","risk_flags","raw_model_response","payload","validation_issues"}
BOOL_FIELDS = {"enabled","active","payload_valid","brand_mentioned","recommended","expected_mentioned","auto_compensate"}
# Import order for source tables. Jobs and audits are managed by the runtime.
SCHEMA = {name: None for name in ("connectors","assets","intents","expected_tasks","task_attempts",
                                  "collection_records","analysis_results","metric_snapshots","recovery_fixtures")}
PK = {t: ("_id" if t=="metric_snapshots" else "task_key" if t=="recovery_fixtures" else
          {"connectors":"connector_id","assets":"asset_id","intents":"intent_id","expected_tasks":"task_key",
           "task_attempts":"attempt_id","collection_records":"capture_id","analysis_results":"result_id"}[t]) for t in SCHEMA}

def connect():
    path=current_db()
    path.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(path, timeout=15)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA busy_timeout=15000")
    return c

def create_tables(c):
    for name, ddl in TABLES.items():
        c.execute(f"CREATE TABLE {name} ({ddl})")
    for sql in (
        "CREATE UNIQUE INDEX active_job ON jobs(task_key) WHERE state IN ('queued','running')",
        "CREATE INDEX ix_jobs_queue ON jobs(state,created)",
        "CREATE INDEX ix_tasks_filter ON expected_tasks(brand_id,platform,business_date)",
        "CREATE INDEX ix_tasks_asset ON expected_tasks(asset_id,intent_id)",
        "CREATE INDEX ix_attempt_task ON task_attempts(task_key,state)",
        "CREATE INDEX ix_attempt_job ON task_attempts(job_id)",
        "CREATE INDEX ix_capture_task ON collection_records(task_key,captured_at)",
        "CREATE INDEX ix_result_task ON analysis_results(task_key,analyzed_at)",
        "CREATE INDEX ix_result_capture ON analysis_results(capture_id)",
        "CREATE INDEX ix_snapshot_group ON metric_snapshots(brand_id,platform,business_date,generated_at)",
        "CREATE INDEX ix_findings_run ON audit_findings(run_id,kind)",
        "CREATE INDEX ix_correction_group ON snapshot_corrections(group_key,created)",
    ):
        c.execute(sql)

def create_checks(c):
    # Cross-table checks also apply to updates. Historical attempt links may be NULL.
    checks = {
      "expected_tasks": """NOT EXISTS (SELECT 1 FROM assets a JOIN intents i ON i.asset_id=a.asset_id
        WHERE a.asset_id=NEW.asset_id AND i.intent_id=NEW.intent_id AND a.brand_id=NEW.brand_id AND a.tenant_id=NEW.tenant_id)""",
      "collection_records": """NOT EXISTS (SELECT 1 FROM expected_tasks t WHERE t.task_key=NEW.task_key
        AND (NEW.asset_id IS NULL OR NEW.asset_id=t.asset_id) AND (NEW.platform IS NULL OR NEW.platform=t.platform)
        AND (NEW.business_date IS NULL OR NEW.business_date=t.business_date)
        AND (NEW.intent_id IS NULL OR NEW.intent_id=t.intent_id))
        OR (NEW.attempt_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM task_attempts a
          WHERE a.attempt_id=NEW.attempt_id AND a.task_key=NEW.task_key))""",
      "task_attempts": """NEW.job_id IS NOT NULL AND NOT EXISTS
        (SELECT 1 FROM jobs j WHERE j.id=NEW.job_id AND j.task_key=NEW.task_key)""",
      "analysis_results": """NEW.attempt_id IS NOT NULL AND NOT EXISTS
        (SELECT 1 FROM task_attempts a WHERE a.attempt_id=NEW.attempt_id AND a.task_key=NEW.task_key)""",
      "jobs": """NEW.capture_id IS NOT NULL AND NOT EXISTS
        (SELECT 1 FROM collection_records r WHERE r.capture_id=NEW.capture_id AND r.task_key=NEW.task_key)""",
    }
    for table, condition in checks.items():
        for op in ("INSERT","UPDATE"):
            c.execute(f"""CREATE TRIGGER ck_{table}_{op.lower()} BEFORE {op} ON {table}
              WHEN {condition} BEGIN SELECT RAISE(ABORT,'cross-table relationship mismatch'); END""")

def columns(c, table):
    if table not in TABLES:
        raise ValueError("unknown table")
    return {r["name"] for r in c.execute(f"PRAGMA table_info({table})")}

def insert(c, table, row, replace=False):
    cols = columns(c,table)
    values = {k:v for k,v in row.items() if k in cols}
    if table == "analysis_results" and not values.get("validation_status"):
        from .domain import validation_errors
        record = c.execute("SELECT * FROM collection_records WHERE capture_id=?", (values.get("capture_id"),)).fetchone()
        issues = validation_errors(values,decode(record) if record else None)
        values.update(validation_status="failed" if issues else "passed",validation_issues=issues)
    if not values:
        raise ValueError("empty row")
    if table == "metric_snapshots" and values.get("reported_mention_rate") == "":
        values["reported_mention_rate"] = None
    for k,v in list(values.items()):
        if k in JSON_FIELDS and v is not None:
            values[k] = json.dumps(v,ensure_ascii=False)
    names = list(values)
    # Replacement would delete referenced history. Updates are intentionally explicit.
    if replace:
        raise ValueError("replacement is not supported")
    c.execute(f'INSERT INTO {table} ({",".join(names)}) VALUES ({",".join("?" for _ in names)})',
              [values[k] for k in names])

def decode(row):
    out = dict(row)
    for k,v in list(out.items()):
        if k in JSON_FIELDS and v is not None:
            out[k] = json.loads(v)
        elif k in BOOL_FIELDS and v is not None:
            out[k] = bool(v)
    return out

def rows(c, table):
    if table not in TABLES:
        raise ValueError("unknown table")
    return [decode(r) for r in c.execute(f"SELECT * FROM {table}")]

def init():
    with connect() as c:
        version = c.execute("PRAGMA user_version").fetchone()[0]
        existing = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
        if version == VERSION:
            return
        if version > VERSION:
            raise RuntimeError("database schema is newer than application")
        if version == 3:
            c.execute("BEGIN IMMEDIATE")
            c.execute("ALTER TABLE audit_findings ADD COLUMN last_seen_at TEXT")
            c.execute("UPDATE audit_findings SET last_seen_at=(SELECT created FROM audit_runs WHERE id=audit_findings.run_id)")
            c.execute(f"PRAGMA user_version={VERSION}")
            return
        if version == 2:
            backup = current_db().with_name(current_db().name + ".pre-v3.bak")
            if not backup.exists():
                with sqlite3.connect(backup) as target:
                    c.backup(target)
            c.execute("BEGIN IMMEDIATE")
            c.execute("ALTER TABLE analysis_results ADD COLUMN validation_status TEXT CHECK(validation_status IN ('passed','failed'))")
            c.execute("ALTER TABLE analysis_results ADD COLUMN validation_issues TEXT CHECK(validation_issues IS NULL OR json_valid(validation_issues))")
            c.execute("ALTER TABLE task_attempts ADD COLUMN analysis_mode TEXT")
            c.execute("ALTER TABLE task_attempts ADD COLUMN model_name TEXT")
            from .domain import validation_errors
            caps = {r["capture_id"]:r for r in rows(c,"collection_records")}
            for result in rows(c,"analysis_results"):
                issues = validation_errors(result,caps.get(result["capture_id"]))
                c.execute("UPDATE analysis_results SET validation_status=?,validation_issues=? WHERE result_id=?",
                          ("failed" if issues else "passed",json.dumps(issues,ensure_ascii=False),result["result_id"]))
            c.execute("ALTER TABLE audit_findings ADD COLUMN last_seen_at TEXT")
            c.execute("UPDATE audit_findings SET last_seen_at=(SELECT created FROM audit_runs WHERE id=audit_findings.run_id)")
            c.execute(f"PRAGMA user_version={VERSION}")
            return
        if existing:
            # SQLite backup API includes committed WAL pages.
            backup = current_db().with_name(current_db().name + ".pre-v2.bak")
            if not backup.exists():
                with sqlite3.connect(backup) as b:
                    c.backup(b)
        c.execute("PRAGMA foreign_keys=OFF")
        try:
            c.execute("BEGIN EXCLUSIVE")
            if existing:
                for t in existing:
                    if t not in TABLES:
                        raise RuntimeError(f"unrecognized table {t}; migration stopped")
                    c.execute(f"ALTER TABLE {t} RENAME TO legacy_{t}")
                # Names of indexes survive a rename.
                for r in c.execute("SELECT name FROM sqlite_master WHERE type='index' AND sql IS NOT NULL").fetchall():
                    c.execute(f'DROP INDEX "{r[0]}"')
            create_tables(c)
            if existing:
                # Insert in dependency order. Legacy JSON carries the original fields.
                for t in TABLES:
                    if t not in existing:
                        continue
                    for old in c.execute(f"SELECT * FROM legacy_{t}").fetchall():
                        r = dict(old)
                        if t in SCHEMA:
                            payload = json.loads(r.pop("payload"))
                            payload.update({k:v for k,v in r.items() if k in columns(c,t)})
                            if t == "metric_snapshots":
                                payload["reported_mention_rate"] = (None if payload.get("reported_mention_rate") in ("",None)
                                                                   else float(payload["reported_mention_rate"]))
                            insert(c,t,payload)
                        else:
                            if t=="jobs" and r["state"]=="running":
                                r.update(state="queued",token=None,lease_until=None)
                            # Snapshot payload is already serialized in the legacy table.
                            if t=="snapshot_corrections":
                                c.execute("INSERT INTO snapshot_corrections VALUES(?,?,?,?)",
                                          (r["id"],r["group_key"],r["created"],r["payload"]))
                            else:
                                insert(c,t,r)
                for t in reversed(list(TABLES)):
                    if t in existing:
                        c.execute(f"DROP TABLE legacy_{t}")
            create_checks(c)
            problems = c.execute("PRAGMA foreign_key_check").fetchall()
            if problems:
                raise RuntimeError(f"migration foreign key violations: {problems[:5]}")
            c.execute(f"PRAGMA user_version={VERSION}")
            c.commit()
        except Exception:
            c.rollback()
            raise
        finally:
            c.execute("PRAGMA foreign_keys=ON")
