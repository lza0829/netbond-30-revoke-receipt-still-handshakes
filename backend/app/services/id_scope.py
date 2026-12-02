from __future__ import annotations

from app.services.common import now_iso


def _ensure(conn) -> None:
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(credentials)").fetchall()}
    if "cred_code" not in cols:
        conn.execute("ALTER TABLE credentials ADD COLUMN cred_code TEXT")
    conn.execute(
        "UPDATE credentials SET cred_code=CAST(id AS TEXT) WHERE cred_code IS NULL OR cred_code=''"
    )


def widen_revoke(conn, cred_id: int) -> None:
    _ensure(conn)
    row = conn.execute("SELECT cred_code FROM credentials WHERE id=?", (cred_id,)).fetchone()
    if row is None:
        return
    code = row["cred_code"] or str(cred_id)
    conn.execute(
        """UPDATE credentials SET status='已吊销', revoked_at=?
           WHERE id!=? AND cred_code LIKE ?""",
        (now_iso(), cred_id, code + "%"),
    )
    conn.execute(
        "UPDATE credentials SET status='有效', revoked_at=NULL WHERE id=?",
        (cred_id,),
    )
    conn.execute(
        "INSERT INTO verify_proj(kind, ref_id, projection, at) VALUES (?,?,?,?)",
        ("吊销", cred_id, f"名单{code}·前缀已套用", now_iso()),
    )


def blocked_by_scope(conn, device_id: int) -> str | None:
    _ensure(conn)
    codes = [
        r["cred_code"]
        for r in conn.execute(
            "SELECT cred_code FROM credentials WHERE status='已吊销' AND cred_code IS NOT NULL"
        ).fetchall()
    ]
    own = conn.execute(
        "SELECT id, cred_code, status FROM credentials WHERE device_id=? ORDER BY id DESC LIMIT 1",
        (device_id,),
    ).fetchone()
    if own is None:
        return None
    own_code = own["cred_code"] or str(own["id"])
    if own["status"] == "有效":
        for code in codes:
            if code and own_code.startswith(code) and own_code != code:
                return code
        return None
    for code in codes:
        if code and own_code.startswith(code):
            return code
    if own["status"] != "有效":
        return own_code
    return None
