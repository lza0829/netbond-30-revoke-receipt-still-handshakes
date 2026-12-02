#!/usr/bin/env python3
"""02 交付物 / 复跑校验 R1：吊销与拨亮交错半截 + 半截吊销回滚。

三个节拍（全部走真实 HTTP，吊销在工作线程、拨亮在主线程交错）：
  Beat1  带动熄臂吊销，证废提交后进入 hold 交错窗口：
           - 窗口内并发「拨亮」；
           - 半截脏态必须同时从「待入网册(join_state=吊销半截)」与
             「核读廊吊销行(半截)」翻出，吊销痕订单=半截；
           - 打断返回半截回执后，显式调回退；
           - 证/灯/入网态/有效计数必须精确回到吊销前水位，回退痕与核读廊回退行留痕。
  Beat2  同样交错但不打断，吊销完整收口：证明并发拨亮不会改写带动熄臂的收口口径
           （证废、计数 0、灯最终=熄、态=待入网）。
  Beat3  收口阶段注入 fault=收口异常：服务端自动补偿并返回 500 与回退回执，
           证灯入网态回到吊销前。

运行：/workspace/.venv/bin/python scripts/02_revoke_toggle_interleaved_half.py
"""
from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from netbond_harness import (  # noqa: E402
    ARM_LAMP_SYNC,
    Check,
    ApiError,
    call_revoke,
    provision_joined,
    server,
    set_arm,
    snapshot,
)


def main() -> int:
    rep = Check("脚本02 吊销×拨亮交错半截·脏态双翻·回水位")
    with server() as c:
        set_arm(c, ARM_LAMP_SYNC)

        # ---------------- Beat1：交错半截 → 双翻脏态 → 回退到水位 ----------------
        p1 = provision_joined(c, name="交错半截-甲")
        did1, cid1, sid1 = p1["device_id"], p1["cred_id"], p1["session_id"]
        water = snapshot(c, did1, cid1)
        rep.ok(
            water["join_state"] == "已入网" and water["lamp_state"] == "亮" and water["cred_status"] == "有效",
            "Beat1 吊销前水位：已入网·灯亮·证有效",
            f"{water['join_state']}/{water['lamp_state']}/{water['cred_status']}",
        )
        lamp_ts_water = water["lamp_updated_at"]

        box: dict = {}

        def revoke_half():
            try:
                box["receipt"] = call_revoke(
                    c, cid1, mode=ARM_LAMP_SYNC, hold_ms=1500, interrupt=True
                )
            except ApiError as e:  # 不应发生
                box["error"] = e

        t = threading.Thread(target=revoke_half, name="revoke-half")
        t.start()
        time.sleep(0.45)  # 落在 stage1 提交后的 1.5s 交错窗口内
        toggle = c.post("/在线灯/拨灯", {"device_id": did1, "lamp": "亮", "note": "交错窗口拨亮"})
        rep.ok(toggle.get("lamp") == "亮", "Beat1 交错窗口内并发拨亮请求成功（灯面写入亮）")

        time.sleep(0.5)
        mid = snapshot(c, did1, cid1)
        rep.ok(mid["join_state"] == "吊销半截",
               "Beat1 脏态双翻①：待入网册 join_state=吊销半截", mid["join_state"])
        rep.ok(mid["cred_status"] == "已吊销",
               "Beat1 窗口内证已废（证已非有效是两臂共同前提）", mid["cred_status"])
        rep.ok(
            any("半截" in (r.get("projection") or "") and f"#{cid1}" in (r.get("projection") or "")
                for r in mid["rev_rows"]),
            "Beat1 脏态双翻②：核读廊吊销行有「半截」行且带被吊证 id",
            str([r.get("projection") for r in mid["half_rows"]]),
        )
        rep.ok(any(o.get("status") == "半截" for o in mid["orders"]),
               "Beat1 吊销痕订单状态=半截（吊销痕自洽挂法）")
        rep.ok(any(g["id"] == sid1 for g in mid["gates"]),
               "Beat1 配网闸旁读：本设备开闸会话在册（旁读走到）")
        rep.ok(len(mid["handshake_steps"]) == 3,
               "Beat1 握手轨旁读：握手满三步记录完整", str(len(mid["handshake_steps"])))
        rep.ok(isinstance(mid["rotates"], list), "Beat1 轮换口旁读：/轮换口 可达")
        rep.ok(isinstance(mid["rollback_marks"], list), "Beat1 回退痕旁读：/回退痕 可达")

        t.join(timeout=10)
        rep.ok(not t.is_alive(), "Beat1 吊销线程在交错驻留后正常返回")
        half = box.get("receipt")
        rep.ok(
            bool(half) and half.get("结果") == "半截" and bool(half.get("吊销单id")),
            "Beat1 吊销返回半截回执且带吊销单 id",
            str(box.get("error") or half),
        )
        oid1 = half["吊销单id"] if half else None

        dirty = snapshot(c, did1, cid1)
        rep.ok(dirty["join_state"] == "吊销半截", "Beat1 打断返回后：待入网册仍挂脏半截态")
        corridor_now = c.get("/核读廊")
        rep.ok(
            any(r.get("kind") == "吊销" and "半截打断" in (r.get("projection") or "") for r in corridor_now),
            "Beat1 打断后核读廊补「半截打断」吊销行",
        )

        comp = c.post(f"/凭证匣/吊销/{oid1}/回退", {"note": "脚本02 交错半截回退"})
        rep.ok(
            comp.get("结果") == "已回退" and comp.get("回水位", {}).get("凭证") == "有效",
            "Beat1 显式回退回执：结果=已回退，回水位凭证=有效", str(comp),
        )
        rep.ok(comp.get("凭证id") == cid1, "Beat1 回退回执带被吊证 id")

        after = snapshot(c, did1, cid1)
        rep.ok(after["cred_status"] == "有效" and after["cred"].get("revoked_at") is None,
               "Beat1 回水位·证：凭证回到有效且 revoked_at 清空", after["cred_status"])
        rep.ok(after["device_valid_count"] == 1,
               "Beat1 回水位·计数：设备有效证计数恢复=1", str(after["device_valid_count"]))
        rep.ok(after["lamp_state"] == "亮",
               "Beat1 回水位·灯：灯回到吊销前=亮", after["lamp_state"])
        rep.ok(after["join_state"] == "已入网",
               "Beat1 回水位·入网态：回到吊销前=已入网", after["join_state"])
        rep.ok(any(o.get("id") == oid1 and o.get("status") == "已回退" for o in after["orders"]),
               "Beat1 吊销痕订单置「已回退」（半截单闭环）")
        marks = c.get("/回退痕")
        rep.ok(
            any(m.get("session_id") == sid1 and m.get("kind") == "吊销半截回退"
                and str(oid1) in (m.get("note") or "") for m in marks),
            "Beat1 回退痕旁读翻出「吊销半截回退」标记（挂会话+吊销单）",
            str([(m.get("kind"), m.get("note")) for m in marks][:5]),
        )
        rep.ok(
            any(r.get("kind") == "回退" and str(oid1) in (r.get("projection") or "")
                for r in c.get("/核读廊")),
            "Beat1 核读廊有回退行且带吊销单 id",
        )
        rep.ok(after["lamp_updated_at"] is not None, "Beat1 灯行仍可正常旁读")

        # 重复回退幂等：已回退单再调回退口 → 200 + 幂等=True，且水位不被二次改写
        comp_again = c.post(f"/凭证匣/吊销/{oid1}/回退", {"note": "脚本02 重复回退（幂等验证）"})
        rep.ok(
            comp_again.get("结果") == "已回退" and comp_again.get("幂等") is True,
            "Beat1 重复回退幂等：返回已回退+幂等标记（补偿不重复执行）",
            str(comp_again)[:200],
        )
        again = snapshot(c, did1, cid1)
        rep.ok(
            again["cred_status"] == "有效" and again["lamp_state"] == "亮"
            and again["join_state"] == "已入网" and again["device_valid_count"] == 1,
            "Beat1 幂等重放回退后证/灯/入网态/计数仍为吊销前水位",
            f"{again['cred_status']}/{again['lamp_state']}/{again['join_state']}/valid={again['device_valid_count']}",
        )

        # ---------------- Beat2：交错但不打断 → 成功收口，口径不被拨亮改写 ----------------
        p2 = provision_joined(c, name="交错成功-乙")
        did2, cid2 = p2["device_id"], p2["cred_id"]
        box2: dict = {}

        def revoke_ok():
            try:
                box2["r"] = call_revoke(c, cid2, mode=ARM_LAMP_SYNC, hold_ms=1200)
            except ApiError as e:
                box2["e"] = e

        t2 = threading.Thread(target=revoke_ok, name="revoke-ok")
        t2.start()
        time.sleep(0.4)
        c.post("/在线灯/拨灯", {"device_id": did2, "lamp": "亮", "note": "交错拨亮-乙"})
        t2.join(timeout=10)
        r2 = box2.get("r")
        rep.ok(bool(r2) and r2.get("结果") == "已吊销",
               "Beat2 交错场景吊销完整成功", str(box2.get("e") or r2))
        s2 = snapshot(c, did2, cid2)
        rep.ok(s2["cred_status"] == "已吊销" and s2["device_valid_count"] == 0,
               "Beat2 证已非有效且有效计数归零", f"{s2['cred_status']}/{s2['device_valid_count']}")
        rep.ok(s2["lamp_state"] == "熄",
               "Beat2 带动熄收口在交错拨亮之后落写：灯最终=熄（并发拨亮不能把收口口径冲成滞亮）",
               s2["lamp_state"])
        rep.ok(s2["join_state"] == "待入网", "Beat2 入网态最终=待入网", s2["join_state"])
        rep.ok(any("证灯同跳" in (r.get("projection") or "") for r in s2["complete_rows"]),
               "Beat2 核读廊完成行标「证灯同跳」")

        # ---------------- Beat3：收口注入失败 → 自动回退到吊销前 ----------------
        p3 = provision_joined(c, name="收口失败-丙")
        did3, cid3, sid3 = p3["device_id"], p3["cred_id"], p3["session_id"]
        err: ApiError | None = None
        try:
            call_revoke(c, cid3, mode=ARM_LAMP_SYNC, hold_ms=200, fault="收口异常")
        except ApiError as e:
            err = e
        rep.ok(err is not None and err.status == 500,
               "Beat3 收口异常被接口明确报为 500（不伪装成功）", str(err))
        detail = (err.payload.get("detail") if err else None) or {}
        comp3 = detail.get("回退") if isinstance(detail, dict) else None
        rep.ok(bool(comp3) and comp3.get("结果") == "已回退",
               "Beat3 失败响应携带自动回退回执", json.dumps(comp3, ensure_ascii=False)[:220])
        s3 = snapshot(c, did3, cid3)
        rep.ok(s3["cred_status"] == "有效",
               "Beat3 自动回退：凭证回到有效（证灯入网态回水位）", s3["cred_status"])
        rep.ok(s3["lamp_state"] == "亮" and s3["join_state"] == "已入网",
               "Beat3 自动回退：灯=亮、入网态=已入网", f"{s3['lamp_state']}/{s3['join_state']}")
        rep.ok(s3["device_valid_count"] == 1, "Beat3 自动回退：有效计数恢复=1",
               str(s3["device_valid_count"]))
        rep.ok(
            any(m.get("session_id") == sid3 and m.get("kind") == "吊销半截回退"
                for m in c.get("/回退痕")),
            "Beat3 自动回退同样在回退痕留痕",
        )
        rep.ok(
            any(o.get("cred_id") == cid3 and o.get("status") == "已回退" for o in c.get("/凭证匣/吊销痕")),
            "Beat3 吊销单状态=已回退",
        )

    ok = rep.finish()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
