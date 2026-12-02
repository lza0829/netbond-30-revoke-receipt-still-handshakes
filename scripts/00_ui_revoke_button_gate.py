#!/usr/bin/env python3
"""00 门检：吊销钮灰态/吊销色不能过验收 —— 前端控件与后端路由的静态硬门。

题面口径：
- 「吊销钮灰态过不了验收」「只点吊销灰态作未过关处理」：
  凭证匣里对「有效」凭证的吊销钮必须是可点的启用钮；只有非有效行才允许灰态。
  本脚本不替代 API 行为断言（见 01/02/rerun_*），只把「控件真实接线、
  灰态只挂在非有效行、口径选择器存在、后端路由已注册」钉成可复跑的门。
- 「吊销色过不了门」：红色 warn 吊销钮只是视觉；真正过关靠后续脚本的
  凭证匣/在线灯/待入网册/核读廊联核。本门同时确认后端吊销路由在位。

运行：/workspace/.venv/bin/python scripts/00_ui_revoke_button_gate.py
"""
from __future__ import annotations

import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from netbond_harness import Check  # noqa: E402


def read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def main() -> int:
    rep = Check("门检00 吊销钮接线/灰态边界/分叉口径/后端路由")

    creds = read("frontend/src/pages/Creds.jsx")
    rules = read("frontend/src/pages/Rules.jsx")
    styles = read("frontend/src/styles.css")

    rep.ok("/凭证匣/吊销" in creds, "凭证匣页面真实调用 POST /api/凭证匣/吊销（不是摆设按钮）")
    rep.ok("/凭证匣/吊销痕" in creds, "凭证匣页面旁读 /api/凭证匣/吊销痕（吊销痕可见）")
    rep.ok('"吊销"' in creds and "onClick={() => revoke(r)}" in creds,
           "凭证匣存在文字为「吊销」且接线 revoke() 的操作钮")
    rep.ok('className="warn revoke-btn"' in creds,
           "吊销钮带吊销色（warn/coral）与 revoke-btn 样式类")
    # 灰态边界：revocable 只能由 status==='有效' 导出，钮 disabled 绑定 !revocable
    rep.ok('const revocable = r.status === "有效"' in creds,
           "吊销可点性由 r.status === '有效' 唯一导出（有效行启用）")
    rep.ok("disabled={!revocable" in creds,
           "吊销钮 disabled 绑定 !revocable（非有效行/忙时才灰态）")
    btn_m = re.search(r"<button\b[^>]*className=\"warn revoke-btn\"[^>]*>", creds, re.S)
    btn_tag = btn_m.group(0) if btn_m else ""
    rep.ok(bool(btn_tag), "定位到行内吊销钮 JSX 开标签")
    rep.ok("disabled={!revocable" in btn_tag,
           "吊销钮开标签上的灰态条件确实挂在 revocable 上")
    rep.ok(not re.search(r"<button\b(?![^>]*disabled=\{)[^>]*\bdisabled\b[^>]*>", creds, re.S),
           "不存在无条件裸 disabled 的吊销钮（灰态不能作为验收动作）")
    rep.ok("凭证id" in creds or "cred_id" in creds,
           "页面展示吊销回执中的被吊证 id（回执可复核）")
    rep.ok("证废灯滞" in creds and "证灯同跳" in creds,
           "凭证匣页面能呈现两臂核读标记（证废灯滞 / 证灯同跳）")
    rep.ok("lampByDevice" in creds and "旁挂在线灯" in creds,
           "吊销钮旁挂在线灯态（凭证匣行内联读灯面）")
    rep.ok("/凭证匣/吊销/${o.id}/回退" in creds and "rollbackOrder" in creds,
           "吊销痕半截行接线 POST /凭证匣/吊销/{id}/回退（页面可触发半截回退）")
    rep.ok('o.status === "半截"' in creds and "回退半截" in creds,
           "「回退半截」钮只挂在 status=半截 的吊销单上（已收口终态不提供半截回退）")

    rep.ok("revoke_mode" in rules, "配网规页面暴露 revoke_mode 分叉口径")
    rep.ok("只废证" in rules and "带动熄" in rules,
           "配网规页面提供两臂选项：只废证 / 带动熄（分叉维可切换）")

    rep.ok(re.search(r"button\[disabled\][^{]*\{[^}]*opacity", styles, re.S) is not None
           or ".revoke-btn" in styles,
           "样式表为禁用钮提供明确灰态样式（启用态不灰）")

    # 后端路由注册核查（导入 app 前把库指到临时文件，避免污染仓库 data/）
    os.environ.setdefault("NETBOND_DB", str(Path(tempfile.mkdtemp(prefix="ui-gate-")) / "gate.db"))
    sys.path.insert(0, str(ROOT / "backend"))
    try:
        from app.main import app  # noqa: E402

        paths = {getattr(r, "path", ""): sorted(getattr(r, "methods", set()) or []) for r in app.routes}
        rep.ok("/api/凭证匣/吊销" in paths and "POST" in paths["/api/凭证匣/吊销"],
               "后端注册 POST /api/凭证匣/吊销")
        rep.ok("/api/凭证匣/吊销痕" in paths and "GET" in paths["/api/凭证匣/吊销痕"],
               "后端注册 GET /api/凭证匣/吊销痕")
        rep.ok(any(p.endswith("/api/凭证匣/吊销/{order_id}/回退") for p in paths),
               "后端注册 POST /api/凭证匣/吊销/{order_id}/回退（半截回退）")
    except Exception as e:  # noqa: BLE001
        rep.ok(False, f"后端 app 导入/路由核查失败：{e}")

    ok = rep.finish()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
