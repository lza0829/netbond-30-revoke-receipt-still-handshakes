#!/usr/bin/env python3
"""netbond 吊销分叉校验总跑器：按顺序复跑全部交付脚本并汇总退出码。

用法：
  python scripts/run_all.py            # 跑全部
  python scripts/run_all.py 02         # 只跑文件名含 "02" 的脚本（子串过滤，可多个）
环境：
  NETBOND_BASE_URL=http://localhost:12500  直连已运行的后端（不自行拉起）
  NETBOND_PYTHON=/path/to/python           指定拉起 uvicorn 的解释器
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

SCRIPTS = [
    "00_ui_revoke_button_gate.py",
    "01_fork_assertions.py",
    "02_revoke_toggle_interleaved_half.py",
    "03_lamp_cred_join_crosscheck.py",
    "04_relight_after_revoke.py",
    "rerun_a_cred_only_marked_lamp_lingering.py",
    "rerun_b_lamp_sync_count_lamp_cojump.py",
]

SCRIPT_DIR = Path(__file__).resolve().parent


def main() -> int:
    filters = sys.argv[1:]
    chosen = [s for s in SCRIPTS if not filters or any(f in s for f in filters)]
    if not chosen:
        print(f"没有匹配过滤条件 {filters} 的脚本；可选：{SCRIPTS}")
        return 2

    print("#" * 84)
    print(f"# netbond 吊销灯态分叉 · 复跑校验套件（{len(chosen)}/{len(SCRIPTS)} 个脚本）")
    print("#" * 84)

    results: list[tuple[str, int, float]] = []
    for i, name in enumerate(chosen, 1):
        path = SCRIPT_DIR / name
        print(f"\n{'=' * 84}\n>>> [{i}/{len(chosen)}] 运行 {name}\n{'=' * 84}", flush=True)
        t0 = time.time()
        proc = subprocess.run([sys.executable, str(path)], cwd=str(SCRIPT_DIR))
        dt = time.time() - t0
        results.append((name, proc.returncode, dt))
        print(f"<<< {name} 退出码 {proc.returncode}（{dt:.1f}s）", flush=True)

    print("\n" + "#" * 84)
    print("# 复跑汇总")
    print("#" * 84)
    all_ok = True
    for name, code, dt in results:
        mark = "PASS" if code == 0 else "FAIL"
        if code != 0:
            all_ok = False
        print(f"  [{mark}] {name:<52} exit={code}  {dt:.1f}s")
    print("-" * 84)
    print("总结果：" + ("全部通过 ✅（吊销分叉口径、交错半截回滚、对拍、再拨亮、两份臂复跑、UI 门均过关）"
                    if all_ok else "存在失败 ❌，请查看上方 [FAIL] 行与脚本输出"))
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
