#!/usr/bin/env python3
"""复跑校验 R2：只废证臂 —— 标「证废灯滞」、灯滞亮、有效计数归零。

独立干净库 + 种子 NB-1003（已入网·亮·凭证#1 有效）。
关键：吊销请求**不带 mode 覆盖**，完全走 /api/配网规 的 revoke_mode 唯一口径，
验证 Rules 切换 → 吊销行为 → 核读廊标记的整条规则链可复跑。

运行：/workspace/.venv/bin/python scripts/rerun_a_cred_only_marked_lamp_lingering.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from netbond_harness import (  # noqa: E402
    ARM_CRED_ONLY,
    Check,
    seed_canonical,
    server,
    set_arm,
    snapshot,
)


def main() -> int:
    rep = Check("复跑R2 只废证臂：证废灯滞（不静默熄灯充数）")
    with server() as c:
        seed = seed_canonical(c)
        rep.ok(seed["device"]["join_state"] == "已入网"
               and seed["lamp"]["lamp"] == "亮"
               and seed["cred"]["status"] == "有效",
               "复跑前置：种子 NB-1003 已入网·灯亮·凭证#1 有效")

        rules = set_arm(c, ARM_CRED_ONLY)
        rep.ok(rules.get("revoke_mode") == ARM_CRED_ONLY,
               "配网规 revoke_mode=只废证 已落库", str(rules.get("revoke_mode")))
        lamp_ts0 = seed["lamp"]["updated_at"]

        # 不带 mode：验证规则口径驱动
        receipt = c.post("/凭证匣/吊销", {"cred_id": 1})
        after = snapshot(c, 3, 1)

        rep.ok(receipt.get("凭证id") == 1 and receipt.get("吊销单id"),
               "吊销回执带被吊证 id=1 与吊销单 id", str(receipt))
        rep.ok(receipt.get("arm") == ARM_CRED_ONLY, "回执臂=只废证（规则驱动，非请求覆盖）")
        rep.ok(after["cred_status"] == "已吊销", "凭证#1 已吊销（证必须非有效）", after["cred_status"])
        rep.ok(after["device_valid_count"] == 0 and after["summary"]["有效凭证"] == 0,
               "有效证计数设备级与全局均归零",
               f"device={after['device_valid_count']} global={after['summary']['有效凭证']}")
        rep.ok(after["lamp_state"] == "亮",
               "灯仍为亮（只废证路灯可滞亮）", after["lamp_state"])
        rep.ok(after["lamp_updated_at"] == lamp_ts0,
               "灯行 updated_at 与吊销前完全一致：服务层没有写灯，杜绝静默熄灯充数",
               f"{lamp_ts0} -> {after['lamp_updated_at']}")
        rep.ok(after["join_state"] == "已入网", "入网态保持已入网（灯与态可暂留）", after["join_state"])
        marker = [r for r in after["complete_rows"] if "证废灯滞" in (r.get("projection") or "")]
        rep.ok(bool(marker) and any("#1" in r["projection"] for r in marker),
               "核读廊必须标「证废灯滞」且吊销行带被吊证 id",
               str([r["projection"] for r in marker]))
        order = after["orders"][0]
        rep.ok(order["arm"] == ARM_CRED_ONLY and order["status"] == "已吊销",
               "吊销痕订单自洽：arm=只废证 / status=已吊销",
               f"{order['arm']}/{order['status']}")
        rep.ok(after["summary"]["在线灯亮"] == 1,
               "核读廊摘要亮灯数仍=1（滞亮可复核，不是把灯改掉凑口径）",
               str(after["summary"]["在线灯亮"]))
        rep.ok(isinstance(c.get("/配网闸"), list) and isinstance(c.get("/轮换口"), list)
               and isinstance(c.get("/握手轨"), list) and isinstance(c.get("/回退痕"), list),
               "六路径旁读：配网闸/轮换口/握手轨/回退痕 均可达")

    ok = rep.finish()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
