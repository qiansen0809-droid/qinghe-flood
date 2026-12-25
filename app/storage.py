"""SQLite access and transaction boundaries for the workbench."""
import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


def pack(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",",":"))


def digest(value):
    return hashlib.sha256(pack(value).encode()).hexdigest()


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def label(value):
    if not isinstance(value,str) or not 1<=len(value.strip())<=128:
        raise ValueError("名称须为1至128字符")
    return value.strip()


def required(row, label):
    if row is None:
        raise KeyError(label)
    return row


def audit_row(db,actor,action,subject):
    db.execute("INSERT INTO history(at,actor,action,subject) VALUES(?,?,?,?)",
               (timestamp(),label(actor),action,str(subject)))


SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
 event_id TEXT PRIMARY KEY, payload TEXT NOT NULL, raw_csv TEXT NOT NULL, updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS plans (
 id INTEGER PRIMARY KEY, name TEXT NOT NULL, version INTEGER NOT NULL, parameters TEXT NOT NULL,
 active INTEGER NOT NULL DEFAULT 0, deleted INTEGER NOT NULL DEFAULT 0, UNIQUE(name,version));
CREATE UNIQUE INDEX IF NOT EXISTS one_active ON plans(active) WHERE active=1;
CREATE TABLE IF NOT EXISTS runs (
 id INTEGER PRIMARY KEY, event_id TEXT NOT NULL, plan_id INTEGER NOT NULL REFERENCES plans(id),
 status TEXT NOT NULL, created TEXT NOT NULL, snapshot TEXT NOT NULL, result TEXT NOT NULL,
 snapshot_hash TEXT NOT NULL, result_hash TEXT NOT NULL, issued_at TEXT, issued_by TEXT);
CREATE TABLE IF NOT EXISTS history (
 id INTEGER PRIMARY KEY, at TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL, subject TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS messages (
 id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL UNIQUE REFERENCES runs(id), level TEXT NOT NULL,
 message TEXT NOT NULL, created TEXT NOT NULL, read_at TEXT);
"""


class SQLiteStore:
    def __init__(self, db_path):
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)

    @contextmanager
    def connection(self,write=False):
        db=sqlite3.connect(self.path, timeout=30)
        db.row_factory=sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def seed_plan(self, parameters):
        with self.connection(True) as db:
            if not db.execute("SELECT 1 FROM plans LIMIT 1").fetchone():
                db.execute("INSERT INTO plans(name,version,parameters,active) VALUES(?,1,?,1)",
                           ("一期率定参数", pack(parameters)))
                audit_row(db, "system", "seed_plan", 1)

    def event_sources(self):
        with self.connection() as db:
            return db.execute("SELECT event_id, raw_csv, payload FROM events").fetchall()

    def put_event(self, event_id, raw, doc, actor, *, previous=None, create_only=False):
        with self.connection(True) as db:
            if create_only or previous is not None:
                current = db.execute("SELECT payload,raw_csv FROM events WHERE event_id=?", (event_id,)).fetchone()
                if create_only and current:
                    return
                if previous is not None and (not current or current["payload"] != previous["payload"]
                                             or current["raw_csv"] != previous["raw_csv"]):
                    return
            db.execute("INSERT INTO events(event_id,payload,raw_csv,updated) VALUES(?,?,?,?) "
                       "ON CONFLICT(event_id) DO UPDATE SET payload=excluded.payload,raw_csv=excluded.raw_csv,updated=excluded.updated",
                       (event_id,pack(doc),raw,timestamp()))
            audit_row(db,actor,"ingest",event_id)
            return dict(event_id=event_id,**{k:doc[k] for k in ("count","quality","issues")})

    def events(self):
        with self.connection() as db:
            rows=db.execute("SELECT event_id,payload,updated FROM events ORDER BY event_id").fetchall()
        out=[]
        for row in rows:
            doc=json.loads(row["payload"])
            out.append(dict(event_id=row["event_id"], updated=row["updated"],
                            **{k:doc[k] for k in ("count","quality","issues")}))
        return out

    def event_detail(self,event_id):
        with self.connection() as db:
            row=required(db.execute("SELECT * FROM events WHERE event_id=?",(event_id,)).fetchone(),event_id)
            return {"event_id":event_id,"updated":row["updated"],**json.loads(row["payload"])}

    @staticmethod
    def _plan(row):
        return dict(id=row["id"], name=row["name"], version=row["version"],
                    parameters=json.loads(row["parameters"]), active=bool(row["active"]), deleted=bool(row["deleted"]))

    def plans(self):
        with self.connection() as db:
            return [self._plan(row) for row in db.execute("SELECT * FROM plans WHERE deleted=0 ORDER BY id DESC")]

    def save_plan(self, name, p, actor):
        with self.connection(True) as db:
            ver=db.execute("SELECT COALESCE(MAX(version),0)+1 FROM plans WHERE name=?",(name,)).fetchone()[0]
            pid=db.execute("INSERT INTO plans(name,version,parameters) VALUES(?,?,?)",(name,ver,pack(p))).lastrowid
            audit_row(db,actor,"create_plan_version",pid)
            return self._plan(db.execute("SELECT * FROM plans WHERE id=?",(pid,)).fetchone())

    def activate(self,plan_id,actor="operator"):
        with self.connection(True) as db:
            required(db.execute("SELECT id FROM plans WHERE id=? AND deleted=0",(plan_id,)).fetchone(),plan_id)
            db.execute("UPDATE plans SET active=0 WHERE active=1")
            db.execute("UPDATE plans SET active=1 WHERE id=?",(plan_id,))
            audit_row(db,actor,"activate",plan_id)
            return self._plan(db.execute("SELECT * FROM plans WHERE id=?",(plan_id,)).fetchone())

    def delete_plan(self,plan_id,actor="operator"):
        with self.connection(True) as db:
            plan=required(db.execute("SELECT * FROM plans WHERE id=? AND deleted=0",(plan_id,)).fetchone(),plan_id)
            if plan["active"]:
                raise ValueError("先切换到其他方案，再删除当前启用的版本")
            db.execute("UPDATE plans SET deleted=1 WHERE id=?",(plan_id,))
            audit_row(db,actor,"delete_plan",plan_id)
            return {"id":plan_id,"deleted":True}

    def inputs(self, event_id, plan_id):
        with self.connection() as db:
            db.execute("BEGIN")
            row=required(db.execute("SELECT * FROM events WHERE event_id=?",(event_id,)).fetchone(),event_id)
            event=json.loads(row["payload"])
            source_hash=hashlib.sha256(row["raw_csv"].encode()).hexdigest()
            plan=required(db.execute("SELECT * FROM plans WHERE deleted=0 AND " +
                    ("active=1" if plan_id is None else "id=?"), () if plan_id is None else (plan_id,)).fetchone(),"方案")
            return event, source_hash, self._plan(plan)

    def save_run(self, snapshot, result, actor):
        event_id = snapshot["event_id"]
        with self.connection(True) as db:
            run_id=db.execute("INSERT INTO runs(event_id,plan_id,status,created,snapshot,result,snapshot_hash,result_hash) "
                              "VALUES(?,?,'draft',?,?,?,?,?)",(event_id,snapshot["plan_id"],timestamp(),pack(snapshot),pack(result),
                              digest(snapshot),digest(result))).lastrowid
            audit_row(db,actor,"forecast",run_id)
            if result["warning"]!="正常":
                msg=f"{event_id} 预计在 {result['peak_time']} 达到 {result['peak']:.1f} m³/s，触及{result['warning']}阈值"
                db.execute("INSERT INTO messages(run_id,level,message,created) VALUES(?,?,?,?)",
                           (run_id,result["warning"],msg,timestamp()))
                audit_row(db,"system","notify",run_id)
        return self.detail(run_id)

    @staticmethod
    def _summary(row):
        return {k:row[k] for k in ("id","event_id","plan_id","status","created","issued_at","issued_by","snapshot_hash","result_hash")}

    def runs(self):
        with self.connection() as db:
            return [self._summary(row) for row in db.execute(
                "SELECT id,event_id,plan_id,status,created,issued_at,issued_by,snapshot_hash,result_hash FROM runs ORDER BY id DESC")]

    def detail(self,run_id):
        with self.connection() as db:
            row=required(db.execute("SELECT * FROM runs WHERE id=?",(run_id,)).fetchone(),run_id)
            return {**self._summary(row),"snapshot":json.loads(row["snapshot"]),"result":json.loads(row["result"])}

    def issue(self,run_id,actor="operator"):
        with self.connection(True) as db:
            row=required(db.execute("SELECT status FROM runs WHERE id=?",(run_id,)).fetchone(),run_id)
            if row["status"]=="draft":
                db.execute("UPDATE runs SET status='issued',issued_by=?,issued_at=? WHERE id=?",(label(actor),timestamp(),run_id))
                audit_row(db,actor,"issue",run_id)
        return self.detail(run_id)

    def record_replay(self, actor, run_id):
        with self.connection(True) as db:
            audit_row(db, actor, "replay", run_id)

    def notifications(self):
        with self.connection() as db:
            return [dict(row) for row in db.execute("SELECT * FROM messages ORDER BY id DESC")]

    def read_notification(self,notification_id,actor="operator"):
        with self.connection(True) as db:
            row=required(db.execute("SELECT * FROM messages WHERE id=?",(notification_id,)).fetchone(),notification_id)
            if row["read_at"] is None:
                db.execute("UPDATE messages SET read_at=? WHERE id=?",(timestamp(),notification_id))
                audit_row(db,actor,"read_notification",notification_id)
            return dict(db.execute("SELECT * FROM messages WHERE id=?",(notification_id,)).fetchone())

    def audit(self):
        with self.connection() as db:
            return [dict(row) for row in db.execute("SELECT * FROM history ORDER BY id DESC")]
