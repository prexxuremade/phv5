import sqlite3, json
from pathlib import Path
DB=Path("phv5_data.sqlite3")

def connect():
    c=sqlite3.connect(DB); c.row_factory=sqlite3.Row; c.execute("PRAGMA foreign_keys=ON"); return c

def _columns(c, table): return {r[1] for r in c.execute(f"PRAGMA table_info({table})")}

def init_db():
    with connect() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT, sport TEXT, home TEXT, away TEXT, game_date TEXT,
            market_spread REAL, market_total REAL, projection TEXT, gate TEXT,
            audit_json TEXT, primary_projection TEXT, checker_report TEXT, source_mode TEXT, data_mode TEXT)""")
        additions={"audit_json":"TEXT","primary_projection":"TEXT","checker_report":"TEXT","source_mode":"TEXT","data_mode":"TEXT"}
        cols=_columns(c,"runs")
        for name, typ in additions.items():
            if name not in cols: c.execute(f"ALTER TABLE runs ADD COLUMN {name} {typ}")
        c.execute("CREATE TABLE IF NOT EXISTS results (id INTEGER PRIMARY KEY AUTOINCREMENT, run_id INTEGER, actual_home REAL, actual_away REAL, FOREIGN KEY(run_id) REFERENCES runs(id))")
        c.execute("""CREATE TABLE IF NOT EXISTS feed_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT, fetched_at TEXT, sport TEXT, endpoint TEXT,
            data_mode TEXT, status_code INTEGER, elapsed_ms INTEGER, payload_json TEXT)""")
        # Add canonical normalized storage to existing installations without dropping history.
        snap_cols=_columns(c,"feed_snapshots")
        for name, typ in {"canonical_json":"TEXT", "feed":"TEXT", "record_count":"INTEGER"}.items():
            if name not in snap_cols: c.execute(f"ALTER TABLE feed_snapshots ADD COLUMN {name} {typ}")

def save_run(r):
    audit=r.get("audit",{})
    with connect() as c:
        cur=c.execute("""INSERT INTO runs(created_at,sport,home,away,game_date,market_spread,market_total,projection,gate,
            audit_json,primary_projection,checker_report,source_mode,data_mode) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (r["created_at"],r["sport"],r["home"],r["away"],r["game_date"],r.get("market_spread"),r.get("market_total"),
             json.dumps(r["projection"]),json.dumps(r["gate"]),json.dumps(audit),json.dumps(r.get("primary_projection")),
             json.dumps(r.get("checker_report")),r.get("source_mode","MANUAL"),r.get("data_mode", r.get("projection",{}).get("data_mode","MANUAL_OR_IMPORTED"))))
        r["id"]=cur.lastrowid

def save_feed_snapshot(result, adapted=None):
    """Persist raw provider payload and normalized canonical records together."""
    payload = result.records
    canonical_records = (adapted or {}).get("records", [])
    feed = (adapted or {}).get("feed")
    with connect() as c:
        cur=c.execute("""INSERT INTO feed_snapshots
            (fetched_at,sport,endpoint,data_mode,status_code,elapsed_ms,payload_json,canonical_json,feed,record_count)
            VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (result.fetched_at,result.sport,result.endpoint,result.data_mode,result.status_code,result.elapsed_ms,
             json.dumps(payload),json.dumps(canonical_records),feed,len(canonical_records)))
        return cur.lastrowid

def load_feed_snapshots(limit=50):
    with connect() as c: rows=c.execute("SELECT id,fetched_at,sport,endpoint,data_mode,status_code,elapsed_ms,feed,record_count FROM feed_snapshots ORDER BY id DESC LIMIT ?",(limit,)).fetchall()
    return [dict(x) for x in rows]

def load_feed_snapshot(snapshot_id):
    with connect() as c:
        row=c.execute("SELECT * FROM feed_snapshots WHERE id=?",(snapshot_id,)).fetchone()
    if not row: return None
    out=dict(row)
    for key in ("payload_json","canonical_json"):
        try: out[key]=json.loads(out[key]) if out.get(key) else []
        except (TypeError,ValueError): out[key]=[]
    return out

def load_runs():
    with connect() as c: rows=c.execute("SELECT id,created_at,sport,home,away,game_date,market_spread,market_total,source_mode FROM runs ORDER BY id DESC").fetchall()
    return [dict(x) for x in rows]

def load_run_detail(run_id):
    with connect() as c: row=c.execute("SELECT * FROM runs WHERE id=?",(run_id,)).fetchone()
    if not row: return None
    out=dict(row)
    for key in ("projection","gate","audit_json","primary_projection","checker_report"):
        raw=out.get(key)
        if raw:
            try: out[key]=json.loads(raw)
            except ValueError: pass
    return out

def save_result(run_id,h,a):
    with connect() as c:
        row=c.execute("SELECT data_mode,source_mode,projection,gate FROM runs WHERE id=?",(run_id,)).fetchone()
        if not row: raise ValueError("Run ID not found.")
        projection=json.loads(row["projection"] or "{}")
        mode=str(row["data_mode"] or projection.get("data_mode") or "UNKNOWN").upper()
        if mode == "TEST_SCRAMBLED": raise ValueError("TEST_SCRAMBLED runs cannot be settled or included in calibration.")
        if str(row["source_mode"] or "").upper() == "TEST_SCRAMBLED": raise ValueError("TEST_SCRAMBLED runs cannot be settled or included in calibration.")
        c.execute("INSERT INTO results(run_id,actual_home,actual_away) VALUES(?,?,?)",(run_id,h,a))

def load_results():
    with connect() as c: rows=c.execute("SELECT r.id,r.sport,r.home,r.away,r.projection,r.data_mode,r.source_mode,x.actual_home,x.actual_away FROM runs r JOIN results x ON r.id=x.run_id ORDER BY x.id DESC").fetchall()
    out=[]
    for row in rows:
        p=json.loads(row["projection"])
        modes={str(row["data_mode"] or "").upper(),str(row["source_mode"] or "").upper(),str(p.get("data_mode") or "").upper()}
        if "TEST_SCRAMBLED" in modes:
            continue
        out.append({"run_id":row["id"],"sport":row["sport"],"home":row["home"],"away":row["away"],
                    "pred_home":p.get("home_score"),"pred_away":p.get("away_score"),"actual_home":row["actual_home"],"actual_away":row["actual_away"],
                    "margin_error":abs((p.get("home_score",0)-p.get("away_score",0))-(row["actual_home"]-row["actual_away"])),
                    "total_error":abs(p.get("home_score",0)+p.get("away_score",0)-row["actual_home"]-row["actual_away"])})
    return out
