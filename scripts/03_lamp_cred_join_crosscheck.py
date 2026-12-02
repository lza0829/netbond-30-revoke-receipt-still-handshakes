#!/usr/bin/env python3
"""03 交付物：灯证入网态对拍（吊销后立刻读，六面联核）。

在同一个干净后端里各构造一台「已入网·亮灯·有效证」设备，分别按两臂吊销，
吊销返回后同一拍内联读：凭证匣 / 核读廊摘要 / 在线灯 / 待入网册 /
核读廊吊销行 / 配网闸旁读 / 轮换口旁读 / 握手轨 / 回退痕 / 吊销痕，
逐面对拍同一事实，防止各面口径打架（证已废却稳定在线）。

对拍纪律：
- 当前入网态以「待入网册 devices.join_state」为权威；配网闸里的会话是历史轨，
  吊销不改写 join_sessions，旁读只证明路径走到、不拿来当当前态。
- 吊销不产生轮换工单；轮换口旁读用于确认两条业务轨不混账。
- 每笔吊销都做摘要计数差分（有效凭证、亮灯数）。

运行：/workspace/.venv/bin/python scripts/03_lamp_cred_join_crosscheck.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from netbond_harness import (  # noqa: E402
    ARM_CRED_ONLY,
    ARM_LAMP_SYNC,
    Check,
    arm_expectations,
    call_revoke,
    provision_joined,
    server,
    set_arm,
    snapshot,
)


def reconcile(rep: Check, c, arm: str, tag: str) -> dict:
    p = provision_joined(c, name=f"对拍-{tag}")
    did, cid, sid = p["device_id"], p["cred_id"], p["session_id"]

    before = snapshot(c, did, cid)
    sum_valid_before = before["summary"]["有效凭证"]
    sum_lit_before = before["summary"]["在线灯亮"]
    rep.ok(before["join_state"] == "已入网" and before["lamp_state"] == "亮"
           and before["cred_status"] == "有效",
           f"[{tag}] 对拍前置：已入网/亮/有效",
           f"{before['join_state']}/{before['lamp_state']}/{before['cred_status']}")

    set_arm(c, arm)
    receipt = call_revoke(c, cid)  # 立刻读：响应一回来就快照
    after = snapshot(c, did, cid)
    exp = arm_expectations(arm)

    # —— 同一事实在各面的取值必须一致 ——
    rep.ok(receipt.get("凭证id") == cid and after["cred"]["id"] == cid,
           f"[{tag}] 凭证匣面：回执被吊证id == 匣内行id == {cid}")
    rep.ok(after["cred_status"] == "已吊销" and receipt.get("凭证状态") == "已吊销",
           f"[{tag}] 凭证匣面：证状态=已吊销（回执与表行一致）", after["cred_status"])
    rep.ok(after["device_valid_count"] == receipt.get("设备有效证计数") == 0,
           f"[{tag}] 计数面：设备有效证计数=0（快照与回执同值）",
           f"snapshot={after['device_valid_count']} receipt={receipt.get('设备有效证计数')}")
    rep.ok(after["lamp_state"] == receipt.get("灯态") == exp["lamp"],
           f"[{tag}] 在线灯面：灯态={exp['lamp']}（灯表与回执一致）",
           f"table={after['lamp_state']} receipt={receipt.get('灯态')}")
    rep.ok(after["join_state"] == receipt.get("入网态") == exp["join_state"],
           f"[{tag}] 待入网册面：入网态={exp['join_state']}（册表与回执一致）",
           f"registry={after['join_state']} receipt={receipt.get('入网态')}")

    # —— 核读廊吊销行 ——
    row = next((r for r in after["complete_rows"] if exp["marker"] in (r.get("projection") or "")), None)
    rep.ok(bool(row) and f"#{cid}" in row["projection"],
           f"[{tag}] 核读廊面：完成吊销行带「{exp['marker']}」与被吊证#{cid}",
           str(row and row["projection"]))
    rep.ok(after["orders"] and after["orders"][0]["status"] == "已吊销"
           and after["orders"][0]["receipt_json"] and str(cid) in after["orders"][0]["receipt_json"],
           f"[{tag}] 吊销痕面：订单已吊销且 receipt_json 带被吊证id")

    # —— 摘要差分 ——
    sum_valid_after = after["summary"]["有效凭证"]
    sum_lit_after = after["summary"]["在线灯亮"]
    rep.ok(sum_valid_after == sum_valid_before - 1,
           f"[{tag}] 核读廊摘要差分：全局有效凭证 {sum_valid_before}→{sum_valid_after}（恰减本证）")
    if arm == ARM_CRED_ONLY:
        rep.ok(sum_lit_after == sum_lit_before,
               f"[{tag}] 只废证口径：全局亮灯数 {sum_lit_before}→{sum_lit_after} 不动（灯滞）")
    else:
        rep.ok(sum_lit_after == sum_lit_before - 1,
               f"[{tag}] 带动熄口径：全局亮灯数 {sum_lit_before}→{sum_lit_after} 与有效计数同跳")

    # —— 旁读轨不混账 ——
    gate = next((g for g in after["gates"] if g["id"] == sid), None)
    rep.ok(bool(gate) and gate["status"] == "已入网",
           f"[{tag}] 配网闸旁读：历史开闸会话 {sid} 仍为「已入网」（会话轨不改写当前入网态）",
           str(gate and gate["status"]))
    rep.ok(after["device"]["join_state"] == exp["join_state"],
           f"[{tag}] 权威当前态以册为准：devices.join_state={exp['join_state']}（不被闸会话历史带偏）")
    rep.ok(len(after["rotates"]) == 0,
           f"[{tag}] 轮换口旁读：吊销未产生轮换工单（吊销≠轮换，不混账）",
           f"rotates={len(after['rotates'])}")
    rep.ok(len(after["handshake_steps"]) == 3,
           f"[{tag}] 握手轨旁读：三步握手记录原样在", str(len(after["handshake_steps"])))
    rep.ok(isinstance(c.get("/回退痕"), list), f"[{tag}] 回退痕旁读可达")

    return {"arm": arm, "did": did, "cid": cid, "sid": sid, "after": after, "receipt": receipt,
            "sum_valid": (sum_valid_before, sum_valid_after), "sum_lit": (sum_lit_before, sum_lit_after)}


def main() -> int:
    print("#" * 78)
    print("# 交付 2/4：灯证入网态对拍（吊销后立刻读 · 凭证匣/灯/册/廊/闸/轮换 六面）")
    print("#" * 78)
    rep = Check("脚本03 灯证入网态对拍")
    with server() as c:
        seed = next((d for d in c.get("/待入网册") if d.get("serial") == "NB-1003"), None)
        rep.ok(bool(seed), "种子夹具 NB-1003 在干净库中就绪（题设原始场景）")

        ra = reconcile(rep, c, ARM_CRED_ONLY, "甲-只废证")
        rb = reconcile(rep, c, ARM_LAMP_SYNC, "乙-带动熄")

        print("\n" + "=" * 78)
        print("六面对拍表（同一动作：已入网亮灯有效证 → 凭证匣吊销；响应后立刻快照）")
        print("=" * 78)
        a, b = ra["after"], rb["after"]
        rep.table(
            ["对拍面", "臂甲 只废证", "臂乙 带动熄", "复核口径"],
            [
                ["凭证匣·被吊证状态", a["cred_status"], b["cred_status"], "两路均须非有效"],
                ["设备有效证计数", str(a["device_valid_count"]), str(b["device_valid_count"]), "均=0 可核"],
                ["在线灯·灯态", a["lamp_state"], b["lamp_state"], "相反：滞亮 / 熄灭"],
                ["待入网册·入网态", a["join_state"], b["join_state"], "相反：已入网 / 待入网"],
                ["核读廊·吊销标记", "证废灯滞", "证灯同跳", "行内均带被吊证id"],
                ["摘要·有效凭证差分", f"{ra['sum_valid'][0]}→{ra['sum_valid'][1]}",
                 f"{rb['sum_valid'][0]}→{rb['sum_valid'][1]}", "各恰减 1"],
                ["摘要·亮灯数差分", f"{ra['sum_lit'][0]}→{ra['sum_lit'][1]}",
                 f"{rb['sum_lit'][0]}→{rb['sum_lit'][1]}", "甲不动 / 乙同跳-1"],
                ["配网闸·历史会话", f"会话{ra['sid']}={ra['after']['gates'][0]['status']}",
                 f"会话{rb['sid']}={rb['after']['gates'][0]['status']}", "旁读，不改当前态"],
                ["轮换口·工单", f"{len(a['rotates'])} 笔（吊销不造轮换）",
                 f"{len(b['rotates'])} 笔（吊销不造轮换）", "两轨不混账"],
            ],
        )

        rep.ok(a["lamp_state"] == "亮" and b["lamp_state"] == "熄", "对拍结论①：灯态两臂相反可核")
        rep.ok(a["join_state"] == "已入网" and b["join_state"] == "待入网", "对拍结论②：入网态两臂相反可核")
        rep.ok(a["cred_status"] == b["cred_status"] == "已吊销"
               and a["device_valid_count"] == b["device_valid_count"] == 0,
               "对拍结论③：证已非有效 + 计数归零是两路共同前提")

    ok = rep.finish()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
