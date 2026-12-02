from __future__ import annotations
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from app.db import db
from app.services.common import now_iso, row_dict

router = APIRouter(tags=["在线灯"])


class LampIn(BaseModel):
    device_id: int
    lamp: str
    note: str | None = None


@router.get("/在线灯")
def list_lamps():
    with db() as conn:
        return [row_dict(r) for r in conn.execute("SELECT * FROM online_lamps ORDER BY id").fetchall()]


@router.post("/在线灯/拨灯")
def set_lamp(body: LampIn):
    if body.lamp not in ("亮", "熄", "闪"):
        raise HTTPException(400, "灯态只能是亮/熄/闪")
    with db() as conn:
        d = conn.execute("SELECT * FROM devices WHERE id=?", (body.device_id,)).fetchone()
        if not d:
            raise HTTPException(404, "设备不存在")
        ts = now_iso()
        row = conn.execute("SELECT id FROM online_lamps WHERE device_id=?", (body.device_id,)).fetchone()
        if row:
            conn.execute(
                "UPDATE online_lamps SET lamp=?, updated_at=? WHERE device_id=?",
                (body.lamp, ts, body.device_id),
            )
        else:
            conn.execute(
                "INSERT INTO online_lamps(device_id, lamp, updated_at) VALUES (?,?,?)",
                (body.device_id, body.lamp, ts),
            )
        # 拨灯是灯轨旁路动作（不校验凭证/入网态），留核读痕以便与吊销收口对拍，
        # 但它绝不回写凭证或入网态 —— 无证拨亮/吊销后旁路拨亮另题，不得混账。
        conn.execute(
            "INSERT INTO verify_proj(kind, ref_id, projection, at) VALUES ('在线灯', ?, ?, ?)",
            (
                body.device_id,
                f"拨灯→{body.lamp}·设备{body.device_id}({d['join_state']})"
                + (f"·{body.note}" if body.note else ""),
                ts,
            ),
        )
        return row_dict(
            conn.execute("SELECT * FROM online_lamps WHERE device_id=?", (body.device_id,)).fetchone()
        )
