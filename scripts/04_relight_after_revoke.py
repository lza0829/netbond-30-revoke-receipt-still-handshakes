#!/usr/bin/env python3
"""04 交付物：吊销后再拨亮（旁路拨亮）+ 与「无证拨亮」严格分账。

灯轨 /在线灯/拨灯 是旁路动作：不校验凭证、不回写入网态。本脚本钉死三种
「灯亮但名下无有效证」形态的区别，杜绝混账：

  形态甲  带动熄臂吊销成功（证废·计数0·灯熄·态待入网）→ 旁路再拨亮：
          灯回「亮」，但凭证仍已吊销、计数仍 0、入网态仍「待入网」；
          即「吊销后旁路拨亮」，不是两臂里的任何一种收口态。
  形态乙  只废证臂吊销种子 #1：灯本就滞留「亮」、态保持「已入网」，
          核读廊标「证废灯滞」——这是口径内的灯滞，不是旁路拨亮。
  形态丙  无证拨亮另题：只登记待入网册、从不下发凭证的设备，直接拨亮；
          它从来没有凭证、核读廊没有任何吊销行。不得与吊销后灯态混账。

另核：对已吊销证再次吊销 → 409；对不存在凭证吊销 → 404。

运行：/workspace/.venv/bin/python scripts/04_relight_after_revoke.py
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
    call_revoke,
    provision_joined,
    server,
    set_arm,
    snapshot,
    uid,
)


def main() -> int:
    rep = Check("脚本04 吊销后再拨亮（旁路）· 与无证拨亮分账")
    with server() as c:
        # ---------- 形态甲：带动熄吊销 → 旁路拨亮 ----------
        p1 = provision_joined(c, name="吊销后旁路拨亮-甲")
        d1, c1 = p1["device_id"], p1["cred_id"]
        set_arm(c, ARM_LAMP_SYNC)
        r1 = call_revoke(c, c1)
        s1r = snapshot(c, d1, c1)
        rep.ok(r1["结果"] == "已吊销" and s1r["lamp_state"] == "熄"
               and s1r["join_state"] == "待入网" and s1r["cred_status"] == "已吊销",
               "甲-前置：带动熄吊销收口为 证废/灯熄/待入网",
               f"{s1r['cred_status']}/{s1r['lamp_state']}/{s1r['join_state']}")

        relight = c.post("/在线灯/拨灯", {"device_id": d1, "lamp": "亮", "note": "吊销后旁路拨亮"})
        rep.ok(relight["lamp"] == "亮", "甲-动作：吊销后旁路拨亮返回灯=亮")
        s1 = snapshot(c, d1, c1)
        rep.ok(s1["lamp_state"] == "亮", "甲-观测：灯被旁路拨成亮", s1["lamp_state"])
        rep.ok(s1["cred_status"] == "已吊销" and s1["device_valid_count"] == 0,
               "甲-分账①：拨亮不复活凭证——证仍已吊销、有效计数仍=0",
               f"{s1['cred_status']}/{s1['device_valid_count']}")
        rep.ok(s1["join_state"] == "待入网",
               "甲-分账②：拨亮不带动入网态——仍待入网（不会被拨回已入网）", s1["join_state"])
        relight_rows = [r for r in c.get("/核读廊") if r.get("kind") == "在线灯"
                        and f"设备{d1}" in (r.get("projection") or "") and "拨灯→亮" in (r.get("projection") or "")]
        rep.ok(len(relight_rows) >= 1, "甲-留痕：核读廊有本次旁路拨亮的在线灯行")
        revoke_rows_d1 = [r for r in s1["rev_rows"] if "完成" in (r.get("projection") or "")]
        rep.ok(bool(revoke_rows_d1), "甲-历史：该设备存在带动熄完成吊销行（与后来的拨亮行并存）")

        # ---------- 形态乙：只废证臂的口径内灯滞（种子 NB-1003 / 凭证#1） ----------
        set_arm(c, ARM_CRED_ONLY)
        seed_lamp_ts = next(l["updated_at"] for l in c.get("/在线灯") if l["device_id"] == 3)
        r2 = call_revoke(c, 1)  # 走配网规唯一口径
        s2 = snapshot(c, 3, 1)
        rep.ok(r2["arm"] == ARM_CRED_ONLY and s2["cred_status"] == "已吊销",
               "乙-动作：只废证臂吊销种子凭证#1 成功")
        rep.ok(s2["lamp_state"] == "亮" and s2["lamp_updated_at"] == seed_lamp_ts,
               "乙-观测：只废证口径灯滞亮且灯行未被写（非旁路拨亮、非静默熄灯）",
               f"{s2['lamp_state']}/{s2['lamp_updated_at']} vs {seed_lamp_ts}")
        rep.ok(s2["join_state"] == "已入网", "乙-观测：入网态保持已入网", s2["join_state"])
        rep.ok(any("证废灯滞" in (r.get("projection") or "") for r in s2["complete_rows"]),
               "乙-核读廊必须标「证废灯滞」")

        # ---------- 形态丙：无证拨亮（另题对照） ----------
        d3 = c.post("/待入网册", {"name": "无证拨亮-丙", "serial": "NB-NOCRED-" + uid(6)})["id"]
        before_creds = [x for x in c.get("/凭证匣") if x["device_id"] == d3]
        rep.ok(before_creds == [], "丙-前置：该设备从未下发凭证（凭证匣无行）", str(before_creds))
        lt = c.post("/在线灯/拨灯", {"device_id": d3, "lamp": "亮", "note": "无证拨亮另题"})
        s3 = snapshot(c, d3)
        rep.ok(lt["lamp"] == "亮" and s3["lamp_state"] == "亮", "丙-动作：无证设备也可旁路拨亮")
        rep.ok(s3["join_state"] == "待入网", "丙-观测：入网态=待入网（从未入网）", s3["join_state"])
        rep.ok(s3["device_valid_count"] == 0 and s3["cred"] is None,
               "丙-观测：有效计数 0 且根本没有凭证行")
        corridor_all = c.get("/核读廊")
        rev_for_d3 = [
            r for r in corridor_all if r.get("kind") == "吊销"
            and any(f"#{x['id']}" in (r.get("projection") or "") for x in s3["creds"])
        ]
        rep.ok(not s3["orders"] and not rev_for_d3,
               "丙-分账：该设备无吊销单、核读廊无任何针对其凭证的吊销行（无证可吊，与吊销后灯态严格区分）",
               f"orders={len(s3['orders'])} rev_rows={len(rev_for_d3)}")
        rep.ok(any(r.get("kind") == "在线灯" and f"设备{d3}" in (r.get("projection") or "") for r in c.get("/核读廊")),
               "丙-留痕：核读廊只有在线灯拨亮行")

        # ---------- 三种亮灯形态对拍表 ----------
        rep.table(
            ["亮灯形态", "凭证行", "凭证状态", "有效计数", "入网态", "核读廊吊销行", "灯为何亮"],
            [
                ["甲 吊销后旁路拨亮", f"#{c1}", "已吊销", "0", "待入网", "有(证灯同跳完成行)", "人工旁路拨亮"],
                ["乙 只废证灯滞", "#1", "已吊销", "0", "已入网", "有(证废灯滞完成行)", "口径内滞留未收口"],
                ["丙 无证拨亮", "无", "—", "0(无凭证)", "待入网", "无", "旁路拨灯(另题)"],
            ],
        )
        rep.ok(s1["lamp_state"] == "亮" and s1["join_state"] == "待入网" and s1["cred_status"] == "已吊销",
               "分账结论甲：吊销后再拨亮 = 亮灯 + 证废 + 待入网（不得记成只废证灯滞，因入网态不同）")
        rep.ok(s2["lamp_state"] == "亮" and s2["join_state"] == "已入网" and s2["cred_status"] == "已吊销",
               "分账结论乙：只废证灯滞 = 亮灯 + 证废 + 已入网（口径内，核读廊已标）")
        rep.ok(s3["lamp_state"] == "亮" and s3["join_state"] == "待入网" and s3["cred"] is None,
               "分账结论丙：无证拨亮 = 亮灯 + 无凭证 + 待入网（无吊销痕，另题）")

        # ---------- 负向：灰态/重复/不存在 ----------
        try:
            call_revoke(c, c1)
            rep.ok(False, "对已吊销的甲证再次吊销应 409")
        except ApiError as e:
            rep.ok(e.status == 409, "负向①：已吊销证重复吊销 → 409（灰态不作过关）", f"HTTP {e.status}")
        try:
            call_revoke(c, 999999)
            rep.ok(False, "对不存在凭证吊销应 404")
        except ApiError as e:
            rep.ok(e.status == 404, "负向②：不存在的凭证 id 吊销 → 404", f"HTTP {e.status}")

        # 轮换口/配网闸等旁读再走一遍，确认本脚本全程路径覆盖
        rep.ok(isinstance(c.get("/配网闸"), list) and isinstance(c.get("/轮换口"), list)
               and isinstance(c.get("/握手轨"), list) and isinstance(c.get("/回退痕"), list),
               "路径覆盖：配网闸/轮换口/握手轨/回退痕 旁读全部 200 可达")

    ok = rep.finish()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
