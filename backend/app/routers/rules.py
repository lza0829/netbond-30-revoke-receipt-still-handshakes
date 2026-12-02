from __future__ import annotations
from fastapi import APIRouter
from pydantic import BaseModel
from app.db import db
from app.services.common import row_dict

router = APIRouter(tags=["配网规"])


class RulesIn(BaseModel):
    window_sec: int | None = None
    contend: str | None = None
    rollback_default: str | None = None
    rotate_policy: str | None = None
    revoke_mode: str | None = None


@router.get("/配网规")
def get_rules():
    with db() as conn:
        return row_dict(conn.execute("SELECT * FROM join_rules WHERE id=1").fetchone())


@router.post("/配网规")
def set_rules(body: RulesIn):
    with db() as conn:
        cur = conn.execute("SELECT * FROM join_rules WHERE id=1").fetchone()
        window_sec = body.window_sec if body.window_sec is not None else cur["window_sec"]
        contend = body.contend or cur["contend"]
        rollback_default = body.rollback_default or cur["rollback_default"]
        rotate_policy = body.rotate_policy or cur["rotate_policy"]
        revoke_mode = body.revoke_mode or cur["revoke_mode"]
        if revoke_mode not in ("只废证", "带动熄"):
            raise HTTPException(400, "吊销口径 revoke_mode 只能是「只废证」或「带动熄」")
        conn.execute(
            "UPDATE join_rules SET window_sec=?, contend=?, rollback_default=?, rotate_policy=?, revoke_mode=? WHERE id=1",
            (window_sec, contend, rollback_default, rotate_policy, revoke_mode),
        )
        return row_dict(conn.execute("SELECT * FROM join_rules WHERE id=1").fetchone())
