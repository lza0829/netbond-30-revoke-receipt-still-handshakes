#!/usr/bin/env python3
"""复跑校验 R3：带动熄臂 —— 有效计数与灯同跳（不留下亮灯有效证双花）。

独立干净库 + 种子 NB-1003（已入网·亮·凭证#1 有效）。
吊销请求不带 mode 覆盖，走 /api/配网规 的 revoke_mode=带动熄。
同一笔吊销、同一收口事务口径下：有效凭证 1→0 与灯 亮→熄 必须同跳，
入网态打回待入网；核读廊标「证灯同跳」；回执带被吊证 id。

运行：/workspace/.venv/bin/python scripts/rerun_b_lamp_sync_count_lamp_cojump.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from netbond_harness import (  # noqa: E402
    ARM_LAMP_SYNC,
    Check,
    seed_canonical,
    server,
    set_arm,
    snapshot,
)


def main() -> int:
    rep = Check("复跑R3 带动熄臂：有效计数与灯同跳（无双花）")
    with server() as c:
        seed = seed_canonical(c)
        rep.ok(seed["device"]["join_state"] == "已入网"
               and seed["lamp"]["lamp"] == "亮"
               and seed["cred"]["status"] == "有效",
               "复跑前置：种子 NB-1003 已入网·灯亮·凭证#1 有效")
        sum0 = c.get("/核读廊/摘要")
        rep.ok(sum0["有效凭证"] == 1 and sum0["在线灯亮"] == 1,
               "同跳前水位：有效凭证=1 且 亮灯=1", str(sum0))

        rules = set_arm(c, ARM_LAMP_SYNC)
        rep.ok(rules.get("revoke_mode") == ARM_LAMP_SYNC,
               "配网规 revoke_mode=带动熄 已落库", str(rules.get("revoke_mode")))
        lamp_ts0 = seed["lamp"]["updated_at"]

        receipt = c.post("/凭证匣/吊销", {"cred_id": 1})  # 规则口径驱动
        after = snapshot(c, 3, 1)
        sum1 = after["summary"]

        rep.ok(receipt.get("凭证id") == 1 and receipt.get("吊销单id"),
               "吊销回执带被吊证 id=1 与吊销单 id", str(receipt))
        rep.ok(receipt.get("arm") == ARM_LAMP_SYNC and receipt.get("核读标记") == "证灯同跳",
               "回执臂=带动熄且标记=证灯同跳", f"{receipt.get('arm')}/{receipt.get('核读标记')}")

        # —— 同跳：计数与灯在同一笔吊销后一起翻 ——
        rep.ok(after["cred_status"] == "已吊销", "凭证#1=已吊销（非有效共同前提）", after["cred_status"])
        rep.ok(after["device_valid_count"] == 0, "设备有效证计数 1→0", str(after["device_valid_count"]))
        rep.ok(sum1["有效凭证"] == 0, "全局有效凭证 1→0", str(sum1["有效凭证"]))
        rep.ok(after["lamp_state"] == "熄", "灯 亮→熄", after["lamp_state"])
        rep.ok(sum1["在线灯亮"] == 0, "全局亮灯数 1→0（与有效计数同跳）", str(sum1["在线灯亮"]))
        rep.ok(receipt.get("灯态") == "熄" and receipt.get("入网态") == "待入网"
               and receipt.get("有效计数归零") is True,
               "回执同时给出 灯=熄/入网态=待入网/计数归零（同跳一份回执可核）",
               str({k: receipt.get(k) for k in ("灯态", "入网态", "有效计数归零")}))
        rep.ok(after["lamp_updated_at"] != lamp_ts0, "灯行确实被收口写入（updated_at 跳变）",
               f"{lamp_ts0} -> {after['lamp_updated_at']}")
        rep.ok(after["join_state"] == "待入网", "入网态打回待入网（离线/待入网口径）", after["join_state"])

        # —— 双花检查：不存在「亮灯 + 有效证」 ——
        lit_with_valid = [
            x for x in after["creds"] if x["status"] == "有效"
        ] and after["lamp_state"] == "亮"
        rep.ok(not lit_with_valid,
               "双花核查：设备3 不存在「有效证仍在且灯仍亮」的组合")
        rep.ok(not any(l["device_id"] == 3 and l["lamp"] == "亮" for l in c.get("/在线灯")),
               "灯面核查：设备3 无亮灯行")

        marker = [r for r in after["complete_rows"] if "证灯同跳" in (r.get("projection") or "")]
        rep.ok(bool(marker) and any("#1" in r["projection"] for r in marker),
               "核读廊吊销完成行标「证灯同跳」且带被吊证 id",
               str([r["projection"] for r in marker]))
        order = after["orders"][0]
        rep.ok(order["arm"] == ARM_LAMP_SYNC and order["status"] == "已吊销",
               "吊销痕订单自洽：arm=带动熄 / status=已吊销")
        rep.ok(isinstance(c.get("/配网闸"), list) and isinstance(c.get("/轮换口"), list)
               and isinstance(c.get("/握手轨"), list) and isinstance(c.get("/回退痕"), list),
               "六路径旁读：配网闸/轮换口/握手轨/回退痕 均可达")

    ok = rep.finish()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
