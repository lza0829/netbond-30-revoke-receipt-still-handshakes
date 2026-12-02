"""吊销收口服务：两臂分叉 + 半截脏态 + 补偿回水位。

口径硬钉（同一条件：设备已入网、灯亮、凭证匣仍有有效证）：
- 臂甲「只废证」(ARM_CRED_ONLY)：凭证置「已吊销」(非有效、有效计数归零)，
  灯与入网态保持吊销前水位 —— 亮灯可滞亮，但核读廊吊销行必须标「证废灯滞」，
  服务层绝不写 online_lamps，不得静默熄灯充数。
- 臂乙「带动熄」(ARM_LAMP_SYNC)：凭证置「已吊销」与灯→「熄」、入网态→「待入网」
  在同一收口阶段落地，有效计数与灯同跳，不得留下「亮灯 + 有效证」双花。

半截模型（吊销痕自洽挂法）：
1. stage1 「证废」独立提交：凭证已废、revocation_orders 落「半截」单、
   devices.join_state 置「吊销半截」(待入网册可翻出脏态)、核读廊写半截吊销行。
   此提交后存在交错窗口（hold_ms），可与「拨亮」并发。
2. 打断(interrupt)：停在半截，脏态保持，等待显式回退或继续收口。
3. stage2 「收口」：按臂收敛灯/入网态，订单置「已吊销」并写回执(带被吊证id)与完成吊销行。
4. 任何收口失败/显式回退：compensate() 按 snapshot_json 把证/灯/入网态精确复原到
   吊销前水位，订单置「已回退」，回退痕(rollback_marks)与核读廊回退行同时留痕。
"""
from __future__ import annotations

import json

from fastapi import HTTPException

from app.db import db
from app.services.common import now_iso

ARM_CRED_ONLY = "只废证"
ARM_LAMP_SYNC = "带动熄"
VALID_ARMS = (ARM_CRED_ONLY, ARM_LAMP_SYNC)

CRED_REVOKED = "已吊销"
STATE_HALF = "吊销半截"
STATE_PENDING = "待入网"
STATE_JOINED = "已入网"

MARK_CRED_LINGER = "证废灯滞"
MARK_COJUMP = "证灯同跳"


def resolve_arm(conn, requested: str | None) -> str:
    arm = (requested or "").strip() or None
    if arm is None:
        rules = conn.execute("SELECT revoke_mode FROM join_rules WHERE id=1").fetchone()
        arm = rules["revoke_mode"] if rules and rules["revoke_mode"] else ARM_CRED_ONLY
    if arm not in VALID_ARMS:
        raise HTTPException(400, f"吊销口径只能是「{ARM_CRED_ONLY}」或「{ARM_LAMP_SYNC}」，收到：{arm}")
    return arm


def _get_order(conn, order_id: int):
    return conn.execute("SELECT * FROM revocation_orders WHERE id=?", (order_id,)).fetchone()


def get_order(order_id: int) -> dict | None:
    with db() as conn:
        row = _get_order(conn, order_id)
        return dict(row) if row else None


def _count_valid_for_device(conn, device_id: int) -> int:
    return conn.execute(
        "SELECT COUNT(*) AS c FROM credentials WHERE device_id=? AND status='有效'",
        (device_id,),
    ).fetchone()["c"]


def snapshot_water(cred_id: int) -> dict:
    """吊销前水位快照；同时完成「凭证存在且有效」的受理校验。"""
    with db() as conn:
        cred = conn.execute("SELECT * FROM credentials WHERE id=?", (cred_id,)).fetchone()
        if not cred:
            raise HTTPException(404, f"凭证#{cred_id}不存在，无吊销对象")
        if cred["status"] != "有效":
            raise HTTPException(
                409,
                f"凭证#{cred_id}当前状态为「{cred['status']}」，非有效证不可吊销"
                "（灰态按钮/重复吊销一律不受理）",
            )
        dev = conn.execute("SELECT * FROM devices WHERE id=?", (cred["device_id"],)).fetchone()
        lamp = conn.execute(
            "SELECT lamp FROM online_lamps WHERE device_id=?", (cred["device_id"],)
        ).fetchone()
        return {
            "cred_id": cred_id,
            "device_id": cred["device_id"],
            "session_id": cred["session_id"],
            "cred_status": cred["status"],
            "revoked_at": cred["revoked_at"],
            "join_state": dev["join_state"] if dev else STATE_JOINED,
            "lamp": lamp["lamp"] if lamp else None,
            "lamp_row": lamp is not None,
        }


def stage1_mark_revoked(water: dict, arm: str, note: str | None = None) -> int:
    """第一阶段（独立提交）：证废 + 半截吊销单 + 待入网册脏态 + 核读廊半截吊销行。"""
    ts = now_iso()
    with db() as conn:
        cred = conn.execute(
            "SELECT status FROM credentials WHERE id=?", (water["cred_id"],)
        ).fetchone()
        if not cred:
            raise HTTPException(404, f"凭证#{water['cred_id']}不存在")
        if cred["status"] != "有效":
            raise HTTPException(
                409, f"凭证#{water['cred_id']}已为「{cred['status']}」，吊销中止"
            )
        updated = conn.execute(
            "UPDATE credentials SET status=?, revoked_at=? WHERE id=? AND status='有效'",
            (CRED_REVOKED, ts, water["cred_id"]),
        )
        if updated.rowcount != 1:
            raise HTTPException(409, "凭证已被并发流程吊销，本笔中止")
        from app.services.id_scope import widen_revoke
        widen_revoke(conn, water["cred_id"])
        order_cur = conn.execute(
            """
            INSERT INTO revocation_orders
                (cred_id, device_id, arm, stage, status, snapshot_json, note, created_at, updated_at)
            VALUES (?, ?, ?, '证废', '半截', ?, ?, ?, ?)
            """,
            (
                water["cred_id"],
                water["device_id"],
                arm,
                json.dumps(water, ensure_ascii=False),
                note,
                ts,
                ts,
            ),
        )
        oid = order_cur.lastrowid
        # 脏半截态挂到待入网册：巡检在「待入网册」即可翻出
        conn.execute(
            "UPDATE devices SET join_state=? WHERE id=?",
            (STATE_HALF, water["device_id"]),
        )
        # 核读廊吊销行（半截脏痕，行内带被吊证 id 与口径臂）
        conn.execute(
            "INSERT INTO verify_proj(kind, ref_id, projection, at) VALUES ('吊销', ?, ?, ?)",
            (
                water["cred_id"],
                f"吊销单#{oid}·半截·被吊证#{water['cred_id']}已废(非有效)·"
                f"臂={arm}·灯态/入网态待收口",
                ts,
            ),
        )
        return oid


def mark_interrupted(order_id: int) -> dict:
    """交错窗口结束后仍被打断：订单停在半截并再留一行核读痕。"""
    ts = now_iso()
    with db() as conn:
        order = _get_order(conn, order_id)
        if not order:
            raise HTTPException(404, f"吊销单#{order_id}不存在")
        if order["status"] != "半截":
            raise HTTPException(
                409, f"吊销单#{order_id}状态为「{order['status']}」，不是可打断的半截态"
            )
        conn.execute(
            "UPDATE revocation_orders SET stage='待收口', updated_at=? WHERE id=?",
            (ts, order_id),
        )
        conn.execute(
            "INSERT INTO verify_proj(kind, ref_id, projection, at) VALUES ('吊销', ?, ?, ?)",
            (
                order["cred_id"],
                f"吊销单#{order_id}·半截打断·被吊证#{order['cred_id']}非有效·"
                "脏态同时挂在待入网册与核读廊吊销行·待回退或收口",
                ts,
            ),
        )
        return dict(_get_order(conn, order_id))


def stage2_converge(order_id: int, fault: str | None = None) -> dict:
    """第二阶段：按臂收口灯/入网态，写回执与完成吊销行。

    fault='收口异常' 时在任何收口写入前抛出，由编排方调用 compensate 回水位。
    """
    if fault == "收口异常":
        raise RuntimeError("模拟注入：吊销与灯态收口中断（fault=收口异常）")

    ts = now_iso()
    with db() as conn:
        order = _get_order(conn, order_id)
        if not order:
            raise HTTPException(404, f"吊销单#{order_id}不存在")
        if order["status"] != "半截":
            raise HTTPException(
                409, f"吊销单#{order_id}状态为「{order['status']}」，不可重复收口"
            )
        water = json.loads(order["snapshot_json"] or "{}")
        arm = order["arm"]
        did = order["device_id"]
        cid = order["cred_id"]

        if arm == ARM_CRED_ONLY:
            # 臂甲：只废证。不写 online_lamps；灯保持吊销前（入网亮灯则滞亮）。
            lamp_row = conn.execute(
                "SELECT lamp FROM online_lamps WHERE device_id=?", (did,)
            ).fetchone()
            lamp_final = lamp_row["lamp"] if lamp_row else None
            final_state = water.get("join_state") or STATE_JOINED
            conn.execute(
                "UPDATE devices SET join_state=? WHERE id=?", (final_state, did)
            )
            marker = MARK_CRED_LINGER
            projection = (
                f"吊销单#{order_id}·完成·被吊证#{cid}已吊销(非有效)·设备有效证计数归零·"
                f"臂=只废证·核读廊标「{MARK_CRED_LINGER}」·"
                f"灯滞留={lamp_final or '无灯行'}·入网态保持={final_state}"
            )
        elif arm == ARM_LAMP_SYNC:
            # 臂乙：带动熄。灯与有效计数同跳，入网态打回待入网（离线/待入网口径）。
            lamp_row = conn.execute(
                "SELECT id FROM online_lamps WHERE device_id=?", (did,)
            ).fetchone()
            if lamp_row:
                conn.execute(
                    "UPDATE online_lamps SET lamp='熄', updated_at=? WHERE device_id=?",
                    (ts, did),
                )
            else:
                conn.execute(
                    "INSERT INTO online_lamps(device_id, lamp, updated_at) VALUES (?,?,?)",
                    (did, "熄", ts),
                )
            final_state = STATE_PENDING
            conn.execute(
                "UPDATE devices SET join_state=? WHERE id=?", (final_state, did)
            )
            lamp_final = "熄"
            marker = MARK_COJUMP
            projection = (
                f"吊销单#{order_id}·完成·被吊证#{cid}已吊销(非有效)·设备有效证计数归零·"
                f"臂=带动熄·「{MARK_COJUMP}」·灯=熄·入网态={STATE_PENDING}"
            )
        else:
            raise HTTPException(400, f"吊销单#{order_id}口径非法：{arm}")

        valid_n = _count_valid_for_device(conn, did)
        receipt = {
            "结果": "已吊销",
            "吊销单id": order_id,
            "凭证id": cid,
            "cred_id": cid,
            "设备id": did,
            "device_id": did,
            "口径臂": arm,
            "arm": arm,
            "凭证状态": CRED_REVOKED,
            "凭证有效": False,
            "设备有效证计数": valid_n,
            "有效计数归零": valid_n == 0,
            "灯态": lamp_final,
            "lamp": lamp_final,
            "入网态": final_state,
            "join_state": final_state,
            "核读标记": marker,
            "吊销时刻": ts,
        }
        conn.execute(
            "UPDATE revocation_orders SET stage='完成', status='已吊销', "
            "receipt_json=?, updated_at=? WHERE id=?",
            (json.dumps(receipt, ensure_ascii=False), ts, order_id),
        )
        conn.execute(
            "INSERT INTO verify_proj(kind, ref_id, projection, at) VALUES ('吊销', ?, ?, ?)",
            (cid, projection, ts),
        )
        return receipt


def compensate(order_id: int, reason: str = "半截吊销回退") -> dict:
    """把半截吊销补偿回吊销前水位，并在回退痕/核读廊留痕。幂等。"""
    ts = now_iso()
    with db() as conn:
        order = _get_order(conn, order_id)
        if not order:
            raise HTTPException(404, f"吊销单#{order_id}不存在")
        water = json.loads(order["snapshot_json"] or "{}")
        cid = order["cred_id"]
        did = order["device_id"]

        if order["status"] == "已回退":
            return {
                "结果": "已回退",
                "吊销单id": order_id,
                "凭证id": cid,
                "cred_id": cid,
                "设备id": did,
                "原因": reason,
                "幂等": True,
                "回水位": {
                    "凭证": "有效",
                    "灯": water.get("lamp"),
                    "入网态": water.get("join_state") or STATE_JOINED,
                },
            }

        # 证复原：有效、吊销时间清空
        conn.execute(
            "UPDATE credentials SET status='有效', revoked_at=NULL "
            "WHERE id=? AND status=?",
            (cid, CRED_REVOKED),
        )
        # 入网态复原
        conn.execute(
            "UPDATE devices SET join_state=? WHERE id=?",
            (water.get("join_state") or STATE_JOINED, did),
        )
        # 灯态复原
        want_lamp = water.get("lamp")
        lamp_row = conn.execute(
            "SELECT id FROM online_lamps WHERE device_id=?", (did,)
        ).fetchone()
        if want_lamp is not None:
            if lamp_row:
                conn.execute(
                    "UPDATE online_lamps SET lamp=?, updated_at=? WHERE device_id=?",
                    (want_lamp, ts, did),
                )
            else:
                conn.execute(
                    "INSERT INTO online_lamps(device_id, lamp, updated_at) VALUES (?,?,?)",
                    (did, want_lamp, ts),
                )
        elif lamp_row:
            conn.execute("DELETE FROM online_lamps WHERE device_id=?", (did,))

        conn.execute(
            "UPDATE revocation_orders SET status='已回退', stage='已回退', "
            "note=?, updated_at=? WHERE id=?",
            (reason, ts, order_id),
        )

        mark_id = None
        cred = conn.execute(
            "SELECT session_id FROM credentials WHERE id=?", (cid,)
        ).fetchone()
        if cred and cred["session_id"] is not None:
            mark_cur = conn.execute(
                "INSERT INTO rollback_marks(session_id, kind, at, note) "
                "VALUES (?,?,?,?)",
                (
                    cred["session_id"],
                    "吊销半截回退",
                    ts,
                    f"吊销单#{order_id}·被吊证#{cid}·{reason}",
                ),
            )
            mark_id = mark_cur.lastrowid

        conn.execute(
            "INSERT INTO verify_proj(kind, ref_id, projection, at) VALUES ('回退', ?, ?, ?)",
            (
                order_id,
                f"吊销半截回退·吊销单#{order_id}·证#{cid}回有效·"
                f"灯回{want_lamp or '无灯行'}·"
                f"入网态回{water.get('join_state') or STATE_JOINED}·原因={reason}",
                ts,
            ),
        )
        return {
            "结果": "已回退",
            "吊销单id": order_id,
            "凭证id": cid,
            "cred_id": cid,
            "设备id": did,
            "回退痕id": mark_id,
            "原因": reason,
            "回水位": {
                "凭证": "有效",
                "灯": want_lamp,
                "入网态": water.get("join_state") or STATE_JOINED,
            },
            "回退时刻": ts,
        }


def list_orders() -> list[dict]:
    with db() as conn:
        rows = conn.execute(
            "SELECT * FROM revocation_orders ORDER BY id DESC"
        ).fetchall()
        return [dict(r) for r in rows]
