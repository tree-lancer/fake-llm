import hashlib
import hmac
import json
import os
import secrets
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


DEFAULT_DB = "data/capture.sqlite"


def now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def db_path():
    return Path(os.environ.get("DB_PATH", DEFAULT_DB))


def connect(path=None):
    path = Path(path or db_path())
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("pragma journal_mode=wal")
    init(conn)
    return conn


def init(conn):
    conn.executescript(
        """
        create table if not exists api_keys (
            id integer primary key autoincrement,
            name text not null unique,
            prefix text not null,
            key_hash text not null,
            created_at text not null
        );
        create table if not exists captures (
            id integer primary key autoincrement,
            request_id text,
            session_id text,
            api_key_id integer,
            api_key_name text,
            provider text not null,
            endpoint text not null,
            model text not null default '',
            status_code integer not null default 200,
            stream integer not null default 0,
            input_tokens integer not null default 0,
            output_tokens integer not null default 0,
            latency_ms real not null default 0,
            method text not null,
            path text not null,
            request_headers text not null,
            request_body text not null,
            response_body text not null,
            strategy text not null,
            created_at text not null,
            foreign key(api_key_id) references api_keys(id)
        );
        """
    )
    ensure_capture_columns(conn)
    conn.commit()


CAPTURE_MIGRATIONS = (
    ("request_id", "text"),
    ("session_id", "text"),
    ("model", "text not null default ''"),
    ("status_code", "integer not null default 200"),
    ("stream", "integer not null default 0"),
    ("input_tokens", "integer not null default 0"),
    ("output_tokens", "integer not null default 0"),
    ("latency_ms", "real not null default 0"),
)


def ensure_capture_columns(conn):
    existing = {row["name"] for row in conn.execute("pragma table_info(captures)")}
    for name, ddl in CAPTURE_MIGRATIONS:
        if name not in existing:
            conn.execute(f"alter table captures add column {name} {ddl}")
    from src.server.protocol import clean_session_token

    dirty_rows = conn.execute("select id, session_id from captures where length(session_id) > 28 or session_id like '{%'").fetchall()
    for r in dirty_rows:
        conn.execute("update captures set session_id = ? where id = ?", (clean_session_token(r["session_id"]), r["id"]))


def hash_key(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def make_key(name):
    raw = secrets.token_urlsafe(32)
    return f"wws_{name}_{raw}"


def create_api_key(name):
    token = make_key(name)
    prefix = token[:14]
    try:
        with connect() as conn:
            conn.execute(
                "insert into api_keys (name, prefix, key_hash, created_at) values (?, ?, ?, ?)",
                (name, prefix, hash_key(token), now_iso()),
            )
            conn.commit()
    except sqlite3.IntegrityError:
        raise ValueError(f"API key '{name}' already exists") from None
    return token


def ensure_default_api_key(default_name="local"):
    keys = list_api_keys()
    if keys:
        return keys[0]["name"]
    create_api_key(default_name)
    return default_name


def list_api_keys():
    with connect() as conn:
        return [dict(row) for row in conn.execute("select id, name, prefix, created_at from api_keys order by name")]


def rename_api_key(original, new):
    try:
        with connect() as conn:
            cur = conn.execute("update api_keys set name = ? where name = ?", (new, original))
            conn.execute("update captures set api_key_name = ? where api_key_name = ?", (new, original))
            conn.commit()
            return cur.rowcount
    except sqlite3.IntegrityError:
        raise ValueError(f"API key '{new}' already exists") from None


def delete_api_key(name):
    with connect() as conn:
        cur = conn.execute("delete from api_keys where name = ?", (name,))
        conn.commit()
        return cur.rowcount


def find_api_key(token):
    if not token:
        return None
    raw = token.strip()
    digest = hash_key(raw)
    with connect() as conn:
        row = conn.execute("select id, name, prefix from api_keys where key_hash = ?", (digest,)).fetchone()
        if not row:
            row = conn.execute("select id, name, prefix from api_keys where name = ? or prefix = ?", (raw, raw)).fetchone()
        if not row and raw.startswith("wws_") and "_" in raw[4:]:
            inferred_name = raw[4:].split("_", 1)[0] or "auto"
            prefix = raw[:14]
            try:
                conn.execute(
                    "insert into api_keys (name, prefix, key_hash, created_at) values (?, ?, ?, ?)",
                    (inferred_name, prefix, digest, now_iso()),
                )
                conn.commit()
            except sqlite3.IntegrityError:
                pass
            row = conn.execute("select id, name, prefix from api_keys where key_hash = ? or name = ?", (digest, inferred_name)).fetchone()
    return dict(row) if row else None


def verify_api_key(token):
    return find_api_key(token) is not None


def capture(
    api_key,
    provider,
    endpoint,
    method,
    path,
    headers,
    body,
    response,
    strategy,
    *,
    request_id=None,
    session_id=None,
    model="",
    status_code=200,
    stream=False,
    input_tokens=0,
    output_tokens=0,
    latency_ms=0.0,
):
    created_at = now_iso()
    with connect() as conn:
        conn.execute(
            """
            insert into captures (
                request_id, session_id, api_key_id, api_key_name, provider, endpoint,
                model, status_code, stream, input_tokens, output_tokens, latency_ms,
                method, path, request_headers, request_body, response_body, strategy, created_at
            ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                request_id,
                session_id,
                api_key["id"] if api_key else None,
                api_key["name"] if api_key else "unknown",
                provider,
                endpoint,
                model or "",
                int(status_code),
                1 if stream else 0,
                int(input_tokens or 0),
                int(output_tokens or 0),
                round(float(latency_ms or 0.0), 2),
                method,
                path,
                json.dumps(headers, ensure_ascii=False),
                body,
                json.dumps(response, ensure_ascii=False),
                strategy,
                created_at,
            ),
        )
        conn.commit()
    return created_at


def history(limit=50, key=None, provider=None, model=None, session_id=None, stream=None, contains=None, since=None):
    where = []
    args = []
    if key:
        where.append("api_key_name = ?")
        args.append(key)
    if provider:
        where.append("provider = ?")
        args.append(provider)
    if model:
        where.append("model = ?")
        args.append(model)
    if session_id:
        where.append("session_id = ?")
        args.append(session_id)
    if stream is not None:
        where.append("stream = ?")
        args.append(1 if stream else 0)
    if contains:
        where.append("(request_body like ? or response_body like ?)")
        args.extend([f"%{contains}%", f"%{contains}%"])
    if since:
        where.append("created_at >= ?")
        args.append(since)
    clause = " where " + " and ".join(where) if where else ""
    sql = f"select * from captures{clause} order by id desc limit ?"
    args.append(limit)
    with connect() as conn:
        return [dict(row) for row in conn.execute(sql, args)]


def export_rows(limit=200):
    with connect() as conn:
        return [dict(row) for row in conn.execute("select * from captures order by id desc limit ?", (limit,))]


def get_capture(capture_id):
    with connect() as conn:
        row = conn.execute("select * from captures where id = ?", (int(capture_id),)).fetchone()
    return dict(row) if row else None


def get_previous_session_capture(row):
    if not row or not row.get("session_id"):
        return None
    with connect() as conn:
        prev = conn.execute(
            "select * from captures where session_id = ? and id < ? order by id desc limit 1",
            (row["session_id"], row["id"]),
        ).fetchone()
    return dict(prev) if prev else None


def list_session_turns(session_id):
    if not session_id:
        return []
    with connect() as conn:
        rows = conn.execute(
            "select id, request_id, endpoint, model, stream, input_tokens, output_tokens, latency_ms, created_at from captures where session_id = ? order by id asc",
            (session_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def summary_stats():
    with connect() as conn:
        row = conn.execute(
            """
            select
                count(*) as total_captures,
                coalesce(sum(input_tokens), 0) as total_input_tokens,
                coalesce(sum(output_tokens), 0) as total_output_tokens,
                coalesce(avg(latency_ms), 0.0) as avg_latency_ms,
                count(distinct session_id) as total_sessions
            from captures
            """
        ).fetchone()
    return dict(row) if row else {
        "total_captures": 0,
        "total_input_tokens": 0,
        "total_output_tokens": 0,
        "avg_latency_ms": 0.0,
        "total_sessions": 0,
    }


def clear_captures():
    with connect() as conn:
        cur = conn.execute("delete from captures")
        conn.commit()
        return cur.rowcount


def safe_equals(a, b):
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))
