"""Independent demo databases and a small, durable budget registry."""
import contextvars
import os
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager, closing
from pathlib import Path

from . import db

scope = contextvars.ContextVar("demo_scope", default=None)
lock = threading.RLock()


def enabled():
    return os.getenv("DEMO_SESSIONS","1") == "1"


def root():
    return Path(os.getenv("DEMO_DATA_DIR",str(db.ROOT/"demo-data")))


def registry():
    root().mkdir(parents=True,exist_ok=True)
    c=sqlite3.connect(root()/"registry.sqlite3",timeout=15)
    c.row_factory=sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.executescript("""
    CREATE TABLE IF NOT EXISTS sessions(
      id TEXT PRIMARY KEY, generation TEXT NOT NULL, touched REAL NOT NULL,
      mode TEXT NOT NULL, auto_audit INTEGER NOT NULL DEFAULT 0,
      auto_compensate INTEGER NOT NULL DEFAULT 0, last_audit REAL NOT NULL DEFAULT 0,
      last_compensate REAL NOT NULL DEFAULT 0, live_used INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS limits(scope TEXT NOT NULL, bucket TEXT NOT NULL, count INTEGER NOT NULL,
      PRIMARY KEY(scope,bucket));
    CREATE TABLE IF NOT EXISTS retired(path TEXT PRIMARY KEY, retired_at REAL NOT NULL);
    CREATE TABLE IF NOT EXISTS live_slots(id TEXT PRIMARY KEY, expires REAL NOT NULL);
    """)
    return c


def default_mode():
    return "live" if os.getenv("ANALYSIS_MODE","mock").lower()=="live" and all(os.getenv(k) for k in ("LLM_BASE_URL","LLM_API_KEY","LLM_MODEL")) else "mock"


def limit(name, default):
    return int(os.getenv(name,str(default)))


def path_for(sid,generation):
    return root()/sid/(generation+".sqlite3")


@contextmanager
def use(sid,generation,mode=None):
    token=scope.set({"id":sid,"generation":generation,"mode":mode or default_mode()})
    path_token=db.database_path.set(path_for(sid,generation))
    try:
        yield
    finally:
        db.database_path.reset(path_token)
        scope.reset(token)


def session_path():
    s=scope.get()
    return path_for(s["id"],s["generation"]) if s else None


def mode():
    s=scope.get()
    return s["mode"] if s else os.getenv("ANALYSIS_MODE","mock").lower()


def consume(c, key, bucket, maximum):
    row=c.execute("SELECT count FROM limits WHERE scope=? AND bucket=?",(key,bucket)).fetchone()
    if row and row[0]>=maximum:
        return False
    c.execute("INSERT INTO limits VALUES(?,?,1) ON CONFLICT(scope,bucket) DO UPDATE SET count=count+1",(key,bucket))
    return True


def initialize():
    from .seed import load_seed
    with lock:
        template=root()/f"seed-v{db.VERSION}.sqlite3"
        if template.exists():
            # Old data templates are never overwritten in place.
            with closing(sqlite3.connect(f"file:{template}?mode=ro&immutable=1",uri=True)) as c:
                if c.execute("PRAGMA user_version").fetchone()[0]==db.VERSION and c.execute("SELECT COUNT(*) FROM expected_tasks").fetchone()[0]:
                    return template
        tmp=root()/("template-"+secrets.token_hex(8)+".sqlite3")
        token=db.database_path.set(tmp)
        try:
            db.init()
            with closing(db.connect()) as c:
                load_seed(c)
                c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            db.database_path.reset(token)
        os.replace(tmp,template)
        return template


def prepare(sid,generation):
    template=initialize()
    dest=path_for(sid,generation)
    dest.parent.mkdir(parents=True,exist_ok=True)
    with closing(sqlite3.connect(f"file:{template}?mode=ro&immutable=1",uri=True)) as source,closing(sqlite3.connect(dest)) as out:
        source.backup(out)
    return dest


def resolve(sid,ip,create=True):
    with lock, registry() as c:
        c.execute("BEGIN IMMEDIATE")
        now=time.time()
        row=c.execute("SELECT * FROM sessions WHERE id=?",(sid or "",)).fetchone()
        if row:
            if not consume(c,"request:"+sid,str(int(now//60)),limit("DEMO_REQUESTS_PER_MIN",240)):
                raise ValueError("请求过于频繁，请稍后重试")
            c.execute("UPDATE sessions SET touched=? WHERE id=?",(now,sid))
            return dict(row),False
        if not create:
            return None,False
        if not consume(c,"create:"+ip,str(int(now//3600)),limit("DEMO_CREATE_PER_IP_HOUR",12)):
            raise ValueError("演示会话创建过于频繁，请稍后重试")
        if c.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]>=limit("DEMO_MAX_SESSIONS",100):
            raise ValueError("演示会话已达容量上限，请稍后重试")
        sid,generation=secrets.token_urlsafe(32),secrets.token_hex(16)
        prepare(sid,generation)
        c.execute("INSERT INTO sessions(id,generation,touched,mode) VALUES(?,?,?,?)",(sid,generation,now,default_mode()))
        return dict(c.execute("SELECT * FROM sessions WHERE id=?",(sid,)).fetchone()),True


def settings():
    s=scope.get()
    if not s:
        return {"mode":mode(),"auto_audit":False,"auto_compensate":False}
    with registry() as c:
        row=c.execute("SELECT * FROM sessions WHERE id=?",(s["id"],)).fetchone()
        return dict(row) if row else {}


def reset():
    s=scope.get()
    if not s:
        raise ValueError("请启用演示会话")
    with lock,registry() as c:
        c.execute("BEGIN IMMEDIATE")
        row=c.execute("SELECT * FROM sessions WHERE id=?",(s["id"],)).fetchone()
        if not row or row["generation"]!=s["generation"]:
            return
        if not consume(c,"reset:"+s["id"],str(int(time.time()//60)),limit("DEMO_RESET_PER_MIN",5)):
            raise ValueError("重置过于频繁")
        generation=secrets.token_hex(16)
        prepare(s["id"],generation)
        c.execute("INSERT OR IGNORE INTO retired VALUES(?,?)",(str(path_for(s["id"],s["generation"])),time.time()))
        c.execute("""UPDATE sessions SET generation=?,auto_audit=0,auto_compensate=0,mode=?,
                   last_audit=0,last_compensate=0,touched=? WHERE id=?""",(generation,default_mode(),time.time(),s["id"]))


def configure(values):
    s=scope.get()
    if not s:
        raise ValueError("请启用演示会话")
    with registry() as c:
        c.execute("BEGIN IMMEDIATE")
        for k,v in values.items():
            if k=="mode":
                if v not in ("live","mock") or v=="live" and default_mode()!="live":
                    raise ValueError("Live 模型未配置")
            elif k not in ("auto_audit","auto_compensate") or not isinstance(v,bool):
                raise ValueError("无效配置")
            c.execute(f"UPDATE sessions SET {k}=? WHERE id=? AND generation=?",(v,s["id"],s["generation"]))


def still_current():
    s=scope.get()
    if not s:
        return True
    with registry() as c:
        return bool(c.execute("SELECT 1 FROM sessions WHERE id=? AND generation=?",(s["id"],s["generation"])).fetchone())


def submit_allowed():
    s=scope.get()
    if not s:
        return
    with registry() as c:
        c.execute("BEGIN IMMEDIATE")
        if not c.execute("SELECT 1 FROM sessions WHERE id=? AND generation=?",(s["id"],s["generation"])).fetchone():
            raise ValueError("演示数据已重置，请刷新")
        if not consume(c,"submit:"+s["id"],str(int(time.time()//60)),limit("DEMO_SUBMIT_PER_MIN",80)):
            raise ValueError("任务提交过于频繁，请稍后再试")


def reserve_live():
    s=scope.get()
    if not s:
        return
    with registry() as c:
        c.execute("BEGIN IMMEDIATE")
        row=c.execute("SELECT live_used FROM sessions WHERE id=? AND generation=?",(s["id"],s["generation"])).fetchone()
        if not row:
            raise ValueError("演示数据已重置，旧任务已取消")
        if row[0]>=limit("DEMO_SESSION_LIVE_LIMIT",80):
            raise ValueError("当前会话 Live 调用额度已用完，请切换 Mock 模式")
        now=time.time()
        c.execute("DELETE FROM live_slots WHERE expires<=?",(now,))
        if c.execute("SELECT COUNT(*) FROM live_slots").fetchone()[0]>=limit("DEMO_GLOBAL_LIVE_CONCURRENCY",1):
            raise ValueError("Live 模型调用正在排队，请稍后重试")
        if not consume(c,"global-live",time.strftime("%Y-%m-%d",time.gmtime()),limit("DEMO_DAILY_LIVE_LIMIT",400)):
            raise ValueError("全局每日 Live 调用额度已用完，请切换 Mock 模式")
        c.execute("UPDATE sessions SET live_used=live_used+1 WHERE id=?",(s["id"],))
        slot=secrets.token_hex(16)
        c.execute("INSERT INTO live_slots VALUES(?,?)",(slot,now+120))
        return slot


def release_live(slot):
    if slot:
        with registry() as c:
            c.execute("DELETE FROM live_slots WHERE id=?",(slot,))


def sessions():
    with registry() as c:
        return [dict(r) for r in c.execute("SELECT * FROM sessions ORDER BY touched DESC")]


def mark_schedule(field):
    s=scope.get()
    with registry() as c:
        c.execute(f"UPDATE sessions SET {field}=? WHERE id=? AND generation=?",(time.time(),s["id"],s["generation"]))


def cleanup():
    """Only called by the single worker between tasks."""
    cutoff=time.time()-limit("DEMO_SESSION_TTL_HOURS",48)*3600
    with lock,registry() as c:
        c.execute("BEGIN IMMEDIATE")
        c.execute("DELETE FROM limits WHERE (scope LIKE 'request:%' OR scope LIKE 'submit:%' OR scope LIKE 'reset:%') AND CAST(bucket AS INTEGER)<?",(int(time.time()//60)-120,))
        c.execute("DELETE FROM limits WHERE scope LIKE 'create:%' AND CAST(bucket AS INTEGER)<?",(int(time.time()//3600)-48,))
        for row in c.execute("SELECT * FROM sessions WHERE touched<?",(cutoff,)).fetchall():
            path=path_for(row["id"],row["generation"])
            with sqlite3.connect(path) as data:
                active=data.execute("SELECT 1 FROM jobs WHERE state IN ('queued','running') LIMIT 1").fetchone()
            if active:
                continue
            c.execute("DELETE FROM sessions WHERE id=?",(row["id"],))
            c.execute("INSERT OR IGNORE INTO retired VALUES(?,?)",(str(path),time.time()))
        for retired in c.execute("SELECT path FROM retired WHERE retired_at<?",(time.time()-3600,)).fetchall():
            path=Path(retired["path"])
            for suffix in ("","-wal","-shm"):
                Path(str(path)+suffix).unlink(missing_ok=True)
            c.execute("DELETE FROM retired WHERE path=?",(str(path),))
