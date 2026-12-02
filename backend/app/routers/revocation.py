from __future__ import annotations

import time

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.services import revoke as svc

router = APIRouter(tags=["凭证匣·吊销"])


class RevokeIn(BaseModel):
    cred_id: int
    mode: str | None = None          # 只废证 | 带动熄；缺省取配网规.revoke_mode
    hold_ms: int = 0                 # 证废提交后、灯态收口前的交错驻留窗口
    interrupt: bool = False          # True=停在半截脏态（模拟交错打断），不做收口
    fault: str | None = None         # '收口异常'=收口阶段注入失败，触发自动回退
    note: str | None = None


class RollbackIn(BaseModel):
    note: str | None = None


@router.get("/凭证匣/吊销痕")
def list_revocation_orders():
    """吊销痕（吊销单）旁读：半截/已吊销/已回退全生命周期。"""
    return svc.list_orders()


@router.post("/凭证匣/吊销")
def revoke_credential(body: RevokeIn):
    # 受理校验 + 吊销前水位（非有效证在此直接 409，灰态不受理）
    water = svc.snapshot_water(body.cred_id)
    from app.db import db

    with db() as conn:
        arm = svc.resolve_arm(conn, body.mode)

    # 阶段一：证废 + 半截脏态（独立提交，随后才有可观测的交错窗口）
    order_id = svc.stage1_mark_revoked(water, arm, body.note)

    hold = max(0, min(int(body.hold_ms or 0), 10000))
    if hold:
        # 同步端点跑在 anyio 线程池，sleep 不阻塞事件循环，
        # 此窗口内另一个请求可并发拨灯 / 旁读脏态。
        time.sleep(hold / 1000.0)

    if body.interrupt:
        order = svc.mark_interrupted(order_id)
        return {
            "结果": "半截",
            "吊销单id": order_id,
            "凭证id": body.cred_id,
            "cred_id": body.cred_id,
            "设备id": water["device_id"],
            "arm": arm,
            "口径臂": arm,
            "状态": order["status"],
            "阶段": order["stage"],
            "说明": "吊销停在证废后的半截态；脏态已从待入网册与核读廊吊销行同时挂出",
            "脏态面": ["待入网册.devices.join_state=吊销半截", "核读廊.kind=吊销 半截行"],
            "后续": f"POST /api/凭证匣/吊销/{order_id}/回退 回吊销前水位，或继续收口",
        }

    try:
        receipt = svc.stage2_converge(order_id, fault=body.fault)
    except Exception as exc:  # 收口中途失败：必须回到吊销前
        comp = svc.compensate(order_id, reason=f"收口失败自动回退：{exc}")
        raise HTTPException(
            status_code=500,
            detail={
                "错误": "吊销与灯态收口若中途失败，已退回吊销前水位",
                "异常": str(exc),
                "回退": comp,
            },
        ) from exc
    return receipt


@router.post("/凭证匣/吊销/{order_id}/回退")
def rollback_revocation_order(order_id: int, body: RollbackIn | None = None):
    order = svc.get_order(order_id)
    if order is None:
        raise HTTPException(404, f"吊销单#{order_id}不存在")
    if order["status"] == "已吊销":
        raise HTTPException(
            409,
            f"吊销单#{order_id}已按「{order['arm']}」完成收口（证/灯/态已落地），"
            "不是半截态，不走半截回退；如需更正请走重新下发/轮换",
        )
    note = (body.note if body and body.note else None) or "巡检触发：半截吊销回退到吊销前"
    return svc.compensate(order_id, reason=note)
