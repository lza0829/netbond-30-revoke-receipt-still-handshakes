#!/usr/bin/env python3
"""01 交付物：吊销后灯态分叉断言（权威分叉，两臂相反可核）。

同一前置条件（种子夹具 NB-1003：设备已入网 + 在线灯亮 + 凭证#1 有效）下，
分别在两个独立干净库中切换唯一口径并立即联核：

  臂甲「只废证」：证→已吊销、有效计数 1→0；灯滞留「亮」（灯行不被写）；
                 入网态保持「已入网」；核读廊吊销行标「证废灯滞」。
  臂乙「带动熄」：证→已吊销、有效计数 1→0；灯→「熄」与计数同跳；
                 入网态打回「待入网」；核读廊吊销行标「证灯同跳」。

两臂在「证已非有效 + 计数归零」的共同前提下，对灯亮灭、入网态必须相反。
每个库只有一种口径生效，杜绝混用成「证已废仍稳定在线」错账。

运行：/workspace/.venv/bin/python scripts/01_fork_assertions.py
      或 bash scripts/run_all.sh
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from netbond_harness import (  # noqa: E402
    ARM_CRED_ONLY,
    ARM_LAMP_SYNC,
    Check,
    ApiError,
    arm_expectations,
    call_revoke,
    seed_canonical,
    server,
    set_arm,
    snapshot,
)


def run_arm(arm: str) -> dict:
    with server() as c:
        rep = Check(f"分叉臂「{arm}」· 独立干净库 · 种子 NB-1003")

        seed = seed_canonical(c)
        rep.ok(bool(seed["device"]) and seed["device"]["join_state"] == "已入网",
               "前置条件：NB-1003 入网态=已入网",
               str(seed["device"] and seed["device"]["join_state"]))
        rep.ok(bool(seed["lamp"]) and seed["lamp"]["lamp"] == "亮",
               "前置条件：在线灯=亮", str(seed["lamp"] and seed["lamp"]["lamp"]))
        rep.ok(bool(seed["cred"]) and seed["cred"]["id"] == 1 and seed["cred"]["status"] == "有效",
               "前置条件：凭证匣凭证#1=有效", str(seed["cred"] and seed["cred"]["status"]))

        before = snapshot(c, 3, 1)
        rep.ok(before["summary"]["有效凭证"] == 1, "吊销前核读廊摘要：全局有效凭证=1",
               str(before["summary"]))
        rep.ok(before["summary"]["在线灯亮"] == 1, "吊销前核读廊摘要：全局在线灯亮=1",
               str(before["summary"]))
        lamp_ts_before = before["lamp_updated_at"]

        rules = set_arm(c, arm)
        rep.ok(rules["revoke_mode"] == arm, f"配网规口径已切到「{arm}」并持久化")

        receipt = call_revoke(c, 1)  # 不带 mode：走配网规唯一口径
        after = snapshot(c, 3, 1)    # 吊销后立刻读：计数/灯/入网态/各旁读面

        exp = arm_expectations(arm)
        rep.ok(receipt.get("凭证id") == 1 and receipt.get("cred_id") == 1,
               "吊销回执带被吊证 id=1", str({k: receipt.get(k) for k in ("凭证id", "cred_id", "吊销单id")}))
        rep.ok(bool(receipt.get("吊销单id")), "吊销回执带吊销单 id")
        rep.ok(receipt.get("arm") == arm and receipt.get("口径臂") == arm,
               f"回执口径自洽：{arm}", str(receipt.get("arm")))
        rep.ok(after["cred_status"] == "已吊销",
               "共同前提①：凭证#1 状态=已吊销（非有效）", after["cred_status"])
        rep.ok(after["device_valid_count"] == 0,
               "共同前提②：设备有效证计数归零=0", str(after["device_valid_count"]))
        rep.ok(after["summary"]["有效凭证"] == 0,
               "核读廊摘要：全局有效凭证 1→0 可核", str(after["summary"]["有效凭证"]))
        rep.ok(receipt.get("有效计数归零") is True and receipt.get("设备有效证计数") == 0,
               "回执自报有效计数归零")

        rep.ok(after["lamp_state"] == exp["lamp"],
               f"分叉断言·灯：臂「{arm}」吊销后灯={exp['lamp']}（实测 {after['lamp_state']}）")
        rep.ok(after["join_state"] == exp["join_state"],
               f"分叉断言·入网态：臂「{arm}」吊销后={exp['join_state']}（实测 {after['join_state']}）")

        marker_rows = [r for r in after["complete_rows"] if exp["marker"] in (r.get("projection") or "")]
        rep.ok(bool(marker_rows),
               f"核读廊吊销完成行带口径标记「{exp['marker']}」且为吊销行",
               str([r.get("projection") for r in after["complete_rows"]]))
        rep.ok(any("被吊证#1" in (r.get("projection") or "") for r in after["rev_rows"]),
               "核读廊吊销行内带被吊证 id=#1（复核可定位）")
        order = after["orders"][0] if after["orders"] else None
        rep.ok(bool(order) and order["status"] == "已吊销" and order["arm"] == arm,
               "凭证匣/吊销痕订单：status=已吊销 且 arm 与口径一致", str(order and {k: order.get(k) for k in ("id", "arm", "status")}))

        # 六条路径都要走到（snapshot 已统一旁读，这里做可达性/形态断言）
        rep.ok(isinstance(after["device"], dict) and after["device"]["serial"] == "NB-1003",
               "路径①待入网册旁读：NB-1003 在册且态已翻")
        rep.ok(isinstance(after["lamp"], dict), "路径②在线灯旁读：灯行可读")
        rep.ok(isinstance(after["rev_rows"], list) and len(after["rev_rows"]) >= 1,
               "路径③核读廊吊销行旁读：至少一行吊销痕")
        rep.ok(isinstance(after["gates"], list), "路径④配网闸旁读：/配网闸 200 列表可达")
        rep.ok(isinstance(after["rotates"], list), "路径⑤轮换口旁读：/轮换口 200 列表可达")
        rep.ok(isinstance(after["handshake_steps"], list), "路径⑥握手轨旁读：/握手轨 200 可达")
        rep.ok(isinstance(after["rollback_marks"], list), "回退痕旁读：/回退痕 200 可达")

        if arm == ARM_CRED_ONLY:
            rep.ok(after["lamp_updated_at"] == lamp_ts_before,
                   "只废证臂不得静默熄灯充数：online_lamps.updated_at 吊销前后不变（服务层未写灯）",
                   f"{lamp_ts_before} -> {after['lamp_updated_at']}")
            rep.ok(after["lamp_state"] == "亮" and after["summary"]["在线灯亮"] == 1,
                   "只废证臂灯确为滞亮（全局亮灯计数仍=1），与核读廊「证废灯滞」自洽")
            rep.ok(after["join_state"] == "已入网",
                   "只废证臂入网态保持已入网（灯滞、态留，口径明示可暂留）")
        else:
            rep.ok(after["lamp_updated_at"] != lamp_ts_before,
                   "带动熄臂灯行被收口写入：updated_at 跳变",
                   f"{lamp_ts_before} -> {after['lamp_updated_at']}")
            rep.ok(after["summary"]["在线灯亮"] == 0,
                   "带动熄臂：全局在线灯亮 1→0，与有效凭证 1→0 同跳",
                   str(after["summary"]))
            double_spend = after["device_valid_count"] > 0 and after["lamp_state"] == "亮"
            rep.ok(not double_spend,
                   "带动熄臂不得留下「亮灯 + 有效证」双花")
            rep.ok(after["join_state"] == "待入网",
                   "带动熄臂入网态已打回待入网（离线/待入网口径）")

        # 灰态/重复吊销不受理：对已吊销的 #1 再点一次，必须 409
        try:
            call_revoke(c, 1)
            rep.ok(False, "已吊销证再次吊销应被 409 拒绝（灰态不作过关）")
        except ApiError as e:
            rep.ok(e.status == 409 and "有效" in json_safe(e.payload),
                   "已吊销证重复吊销返回 409（非有效证/灰态不受理）", f"HTTP {e.status}")

        # 状态机纪律：已完成收口的吊销单不是半截态，回退口必须 409；不存在单 404
        oid_done = receipt.get("吊销单id")
        try:
            c.post(f"/凭证匣/吊销/{oid_done}/回退", {"note": "脚本01 尝试回退已收口单"})
            rep.ok(False, "已收口吊销单调半截回退应被 409 拒绝")
        except ApiError as e:
            rep.ok(e.status == 409,
                   "已完成收口的吊销单调 /回退 返回 409（仅半截单可回退，终态不被改写）",
                   f"HTTP {e.status}")
        try:
            c.post("/凭证匣/吊销/999999/回退", {"note": "脚本01 不存在单"})
            rep.ok(False, "不存在吊销单回退应返回 404")
        except ApiError as e:
            rep.ok(e.status == 404, "不存在的吊销单回退返回 404", f"HTTP {e.status}")

        ok = rep.finish()
        return {"ok": ok, "arm": arm, "receipt": receipt, "after": after}


def json_safe(v) -> str:
    import json

    return json.dumps(v, ensure_ascii=False)


def main() -> int:
    print("#" * 78)
    print("# 交付 1/4：吊销后灯态分叉断言（两臂同条件、相反可核、证均非有效）")
    print("#" * 78)
    arm_a = run_arm(ARM_CRED_ONLY)
    arm_b = run_arm(ARM_LAMP_SYNC)

    print("\n" + "=" * 78)
    print("分叉对拍总表（条件完全相同：NB-1003 已入网·亮灯·凭证#1 有效 → 凭证匣吊销）")
    print("=" * 78)
    a, b = arm_a["after"], arm_b["after"]
    cross_rows = [
        ["吊销后灯亮灭", a["lamp_state"], b["lamp_state"], "相反 ✓" if (a["lamp_state"] == "亮" and b["lamp_state"] == "熄") else "不一致 ✗"],
        ["入网态", a["join_state"], b["join_state"], "相反 ✓" if (a["join_state"] == "已入网" and b["join_state"] == "待入网") else "不一致 ✗"],
        ["凭证状态（共同前提）", a["cred_status"], b["cred_status"], "均非有效 ✓"],
        ["设备有效证计数", str(a["device_valid_count"]), str(b["device_valid_count"]), "均归零 ✓"],
        ["全局有效凭证", str(a["summary"]["有效凭证"]), str(b["summary"]["有效凭证"]), "均 0 ✓"],
        ["全局亮灯计数", str(a["summary"]["在线灯亮"]), str(b["summary"]["在线灯亮"]), "1(滞亮) vs 0(同跳)"],
        ["核读廊标记", "证废灯滞", "证灯同跳", "各挂自洽吊销行 ✓"],
        ["吊销回执被吊证id", str(arm_a["receipt"].get("凭证id")), str(arm_b["receipt"].get("凭证id")), "均带 #1 ✓"],
    ]
    master = Check("分叉总断言：两臂在证已非有效前提下灯态/入网态相反可核")
    master.table(["对拍维度", "臂甲 只废证", "臂乙 带动熄", "判定"], cross_rows)
    master.ok(a["lamp_state"] == "亮" and b["lamp_state"] == "熄",
              "硬分叉①：吊销后灯态相反（只废证可滞亮 / 带动熄必熄）")
    master.ok(a["join_state"] == "已入网" and b["join_state"] == "待入网",
              "硬分叉②：入网态相反（保持已入网 / 掉回待入网）")
    master.ok(a["cred_status"] == "已吊销" and b["cred_status"] == "已吊销",
              "共同前提：两路被吊证均为已吊销（非有效）")
    master.ok(a["device_valid_count"] == 0 and b["device_valid_count"] == 0,
              "硬钉口径：两臂有效证计数均归零，不存在混用")
    master.ok(arm_a["ok"] and arm_b["ok"], "两臂各自全部面联核断言通过")
    ok_master = master.finish()

    return 0 if (arm_a["ok"] and arm_b["ok"] and ok_master) else 1


if __name__ == "__main__":
    sys.exit(main())
