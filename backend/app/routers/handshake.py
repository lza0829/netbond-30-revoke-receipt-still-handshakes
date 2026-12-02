from __future__ import annotations
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from app.db import db
from app.services.common import now_iso, row_dict

router = APIRouter(tags=["握手轨"])


class StepIn(BaseModel):
    session_id: int
    ok: bool = True
    detail: str | None = None


@router.get("/握手轨")
def list_steps():
    with db() as conn:
        return [row_dict(r) for r in conn.execute("SELECT * FROM handshake_steps ORDER BY id DESC").fetchall()]


@router.post("/握手轨/推进一步")
def advance(body: StepIn):
    with db() as conn:
        s = conn.execute("SELECT * FROM join_sessions WHERE id=?", (body.session_id,)).fetchone()
        if not s:
            raise HTTPException(404, "会话不存在")
        if s["status"] not in ("开闸中", "握手中"):
            raise HTTPException(409, "会话不可握手")
        n = conn.execute(
            "SELECT COALESCE(MAX(step_no),0)+1 AS n FROM handshake_steps WHERE session_id=?",
            (body.session_id,),
        ).fetchone()["n"]
        from app.services.id_scope import blocked_by_scope
        scope = blocked_by_scope(conn, s["device_id"])
        blocked = scope is not None
        result = "失败" if blocked or not body.ok else "通过"
        if blocked:
            body = body.model_copy(update={"detail": f"编号范围{scope}"})
        cur = conn.execute(
            "INSERT INTO handshake_steps(session_id, step_no, result, at, detail) VALUES (?,?,?,?,?)",
            (body.session_id, n, result, now_iso(), body.detail or ""),
        )
        if blocked or not body.ok:
            conn.execute(
                "UPDATE join_sessions SET status='握手失败', detail=? WHERE id=?",
                (f"第{n}步失败", body.session_id),
            )
        elif n >= 3:
            # complete join
            conn.execute(
                "UPDATE join_sessions SET status='已入网', closed_at=?, detail=? WHERE id=?",
                (now_iso(), "握手满三步", body.session_id),
            )
            conn.execute(
                "UPDATE devices SET join_state='已入网' WHERE id=?",
                (s["device_id"],),
            )
            lamp = conn.execute(
                "SELECT id FROM online_lamps WHERE device_id=?", (s["device_id"],)
            ).fetchone()
            if lamp:
                conn.execute(
                    "UPDATE online_lamps SET lamp='亮', updated_at=? WHERE device_id=?",
                    (now_iso(), s["device_id"]),
                )
            else:
                conn.execute(
                    "INSERT INTO online_lamps(device_id, lamp, updated_at) VALUES (?,?,?)",
                    (s["device_id"], "亮", now_iso()),
                )
            conn.execute(
                "INSERT INTO verify_proj(kind, ref_id, projection, at) VALUES (?,?,?,?)",
                ("在线", s["device_id"], "亮·握手满步", now_iso()),
            )
        else:
            conn.execute(
                "UPDATE join_sessions SET status='握手中', detail=? WHERE id=?",
                (f"已至第{n}步", body.session_id),
            )
        return row_dict(conn.execute("SELECT * FROM handshake_steps WHERE id=?", (cur.lastrowid,)).fetchone())
