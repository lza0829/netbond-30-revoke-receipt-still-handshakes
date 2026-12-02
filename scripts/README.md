# 吊销后灯态分叉 · 校验交付说明（netbond / 配网栓）

题设场景：**设备已入网、在线灯亮、凭证匣仍有有效证**时，在凭证匣点「吊销」。
本夹具把分叉维做成可切换的唯一口径，并交付可复跑的断言脚本。

## 1. 两条口径（硬钉：同一条件下结果必须相反可核，且被吊证都必须非有效）

| 维度 | 臂甲 `只废证` | 臂乙 `带动熄` |
| --- | --- | --- |
| 凭证状态 | `有效 → 已吊销`（非有效） | `有效 → 已吊销`（非有效） |
| 设备有效证计数 | 1 → **0**（回执+核读廊摘要可核） | 1 → **0** |
| 在线灯 | **滞留「亮」**，服务层不写 `online_lamps`（`updated_at` 不变） | **亮 → 熄**，灯行收口写入 |
| 待入网册入网态 | 保持 `已入网` | 打回 `待入网`（离线/待入网口径） |
| 核读廊吊销行标记 | **`证废灯滞`**（行内带被吊证 id） | **`证灯同跳`**（行内带被吊证 id） |
| 吊销痕订单 | `revocation_orders.arm=只废证 / status=已吊销` | `arm=带动熄 / status=已吊销` |
| 回执 | 带 `凭证id`/`cred_id`（被吊证 id）、`吊销单id`、臂、灯态、入网态、计数 | 同左，另带 `核读标记=证灯同跳` |

口径来源唯一：`GET/POST /api/配网规` 的 `revoke_mode`（`只废证`|`带动熄`，默认 `只废证`）；
吊销请求体也可用 `mode` 临时指定（脚本复跑 R2/R3 刻意**不带** mode，验证规则链驱动）。
每个后端实例同一时刻只有一种生效口径，杜绝「证已废仍稳定在线」的混用错账。

## 2. 半截态与回滚（吊销与拨亮交错）

吊销是**两阶段 saga**，每阶段独立提交，保证脏态可被两侧旁读翻出、失败可回水位：

1. `POST /api/凭证匣/吊销`（`cred_id`）
   - 受理校验：凭证不存在 → 404；非 `有效`（含已吊销/灰态重复点）→ 409。
   - **阶段一 证废**：凭证置 `已吊销`；建 `revocation_orders`（`status=半截, stage=证废`，
     `snapshot_json` 存吊销前水位：证态/`revoked_at`/入网态/灯态）；
     `devices.join_state` 置 **`吊销半截`**（待入网册可翻脏态）；
     核读廊写 `kind=吊销` 半截行（含 `被吊证#id` 与臂）。
   - `hold_ms` 制造交错窗口（同步端点跑在线程池，窗口内可并发 `POST /api/在线灯/拨灯`）。
2. `interrupt=true`：停在半截，再写一行「半截打断」吊销行，返回 `结果=半截` 回执。
   - 此时脏态同时在 **待入网册（`join_state=吊销半截`）** 与 **核读廊吊销行（半截）** 翻出，
     吊销痕订单 `半截`。
3. `POST /api/凭证匣/吊销/{order_id}/回退`：按快照精确补偿 ——
   凭证回 `有效` 且 `revoked_at=NULL`、入网态/灯回吊销前水位；
   订单置 `已回退`；`rollback_marks` 写 `kind=吊销半截回退`（挂会话+吊销单，回退痕旁读可见）；
   核读廊写 `kind=回退` 行。补偿幂等（对 `已回退` 单重复调用返回 `幂等:true`，不二次补偿）。
   回退口有状态机纪律：仅 `半截` 单可回退；对已完成收口的 `已吊销` 单调用返回 **409**
   （终态不被半截回退改写，如需更正走重新下发/轮换）；不存在的单返回 404。
   凭证匣页面的吊销痕表对 `半截` 单行提供「回退半截」按钮（已收口/已回退行不显示）。
4. 正常收口（阶段二）按臂收敛灯/态，订单置 `已吊销` 并写回执与完成吊销行。
5. `fault="收口异常"`：收口阶段注入失败 → 服务端**自动补偿**并返回 500，
   `detail.回退` 带回退回执；证/灯/入网态同样回到吊销前。

> 纪律：灯轨 `/在线灯/拨灯` 是旁路动作，**不校验凭证、不回写入网态**（但每次拨灯在核读廊留
> `在线灯` 投影）。因此「吊销后旁路拨亮」会出现 `灯亮 + 证已吊销 + 待入网`，
> 与只废证口径内的 `灯滞亮 + 已入网`、以及从未发证设备的 `无证拨亮（无吊销行）` 三者
> 在脚本 04 中用联核元组严格分账，不混账。心跳超时、已入网关闸、回退后灯等为另题，本夹具不实现、不推断。

## 3. 交付脚本（全部仅依赖 Python 标准库；HTTP 客户端/服务拉起在 `netbond_harness.py`）

| 文件 | 交付对应 | 内容 |
| --- | --- | --- |
| `00_ui_revoke_button_gate.py` | 「吊销钮灰态过不了验收」「吊销色过不了门」 | 20 条静态/接线门：凭证匣页真实接 `/凭证匣/吊销`、吊销钮 `className="warn revoke-btn"`（吊销色）、`revocable = r.status==='有效'` 且 `disabled={!revocable}`（有效行必可点，灰态只挂非有效行）、两臂标记可见、Rules 页有 `revoke_mode` 两选项、禁用钮灰态样式、后端三条吊销路由已注册、吊销痕半截行接 `/凭证匣/吊销/{id}/回退` 且「回退半截」钮只挂 `status=半截` 行 |
| `01_fork_assertions.py` | **交付：吊销后灯态分叉断言** | 两个独立干净库各跑一臂（种子 NB-1003：已入网·亮·凭证#1 有效）：臂甲 31 条、臂乙 32 条面断言 + 5 条跨臂总断言；打印分叉对拍总表；含重复吊销 409、已收口单调回退 409、不存在吊销单回退 404 |
| `02_revoke_toggle_interleaved_half.py` | **脚本① 吊销与拨亮交错半截**（=复跑 R1） | 38 条：Beat1 线程交错 + 窗口内脏态双翻 + 显式回退到水位 + 重复回退幂等；Beat2 交错但成功收口（拨亮冲不掉带动熄口径）；Beat3 注入收口异常自动回退；配网闸/握手轨/轮换口/回退痕旁读全走到 |
| `03_lamp_cred_join_crosscheck.py` | **脚本② 灯证入网态对拍** | 同库两台设备分跑两臂，吊销响应后立刻九面快照，逐面核对同一事实 + 摘要差分 + 旁读轨不混账，打印六面对拍表 |
| `04_relight_after_revoke.py` | **脚本③ 吊销后再拨亮** | 三种「亮灯无有效证」形态（甲吊销后旁路拨亮 / 乙只废证灯滞 / 丙无证拨亮）对拍分账；重复吊销 409、不存在凭证 404 |
| `rerun_a_cred_only_marked_lamp_lingering.py` | **补交复跑 R2：只废证标证废灯滞** | 规则驱动（请求不带 mode），钉死灯行 `updated_at` 不变、亮灯计数仍 1、核读标 `证废灯滞` |
| `rerun_b_lamp_sync_count_lamp_cojump.py` | **补交复跑 R3：带动熄有效计数与灯同跳** | 规则驱动，钉死有效凭证 1→0 与亮灯 1→0 同笔同跳、无亮灯有效证双花、标记 `证灯同跳` |
| `run_all.py` / `run_all.sh` | 一键复跑 | 顺序执行以上 7 个脚本并汇总退出码；`bash scripts/run_all.sh [子串过滤]` |

覆盖路径（每个脚本经 `snapshot()` 统一旁读，套件内全部走到）：
**凭证匣吊销（动作）→ 在线灯 → 待入网册 → 核读廊吊销行 → 配网闸旁读 → 轮换口旁读**，
另加 **握手轨旁读、回退痕旁读、凭证匣/吊销痕**。

## 4. 如何复跑

```bash
# 推荐：自动建 .venv 并安装 backend/requirements.txt，然后跑全部 7 个脚本
bash /workspace/scripts/run_all.sh

# 只复跑某一份（子串过滤，可传多个）
bash /workspace/scripts/run_all.sh 02
bash /workspace/scripts/run_all.sh rerun_a rerun_b

# 直接跑单个脚本（脚本会自己拉起临时 uvicorn + 全新临时 SQLite，互不污染）
/workspace/.venv/bin/python /workspace/scripts/01_fork_assertions.py
# 或系统 python3 亦可（脚本本体只用标准库；拉起服务时自动回退到 /workspace/.venv/bin/python）
python3 /workspace/scripts/rerun_b_lamp_sync_count_lamp_cojump.py
```

每个脚本默认：在 `/tmp/netbond-check-*` 建独立库 → 以 `NETBOND_DB` 指向它拉起
`uvicorn app.main:app`（随机本地端口）→ 健康检查 → 跑断言 → 关服务。
因此可任意重复复跑，水位一致。

对接已运行的后端（例如 `docker compose up` 后，API 在 `http://localhost:12500`）：

```bash
NETBOND_BASE_URL=http://localhost:12500 python3 scripts/02_revoke_toggle_interleaved_half.py
```

注意：`NETBOND_BASE_URL` 模式不隔离库；`01/rerun_a/rerun_b` 直接使用种子凭证 #1，
对同一持久库顺序跑多份前请清空 `data/netbond.db`（或重启容器卷）。一键 `run_all.sh`
使用自带临时库，无此问题，是验收复跑的主入口。

## 5. 后端改动清单

- `backend/app/db.py`：新增 `revocation_orders` 表；`join_rules` 增 `revoke_mode` 列
  （新库直接建列；旧库启动时 `ALTER TABLE` 补列，默认 `只废证`）。
- `backend/app/services/revoke.py`：两臂口径、水位快照、阶段一/阶段二、半截打断、
  补偿回退、吊销痕列表。
- `backend/app/routers/revocation.py`：`POST /api/凭证匣/吊销`、
  `GET /api/凭证匣/吊销痕`、`POST /api/凭证匣/吊销/{order_id}/回退`。
- `backend/app/routers/rules.py`：`/api/配网规` 支持 `revoke_mode` 及取值校验。
- `backend/app/routers/lamps.py`：拨灯写核读廊 `在线灯` 投影（旁路留痕，不改证/态）。
- `backend/app/main.py`：注册 revocation 路由。
- 前端：`frontend/src/pages/Creds.jsx`（吊销钮/口径选择/回执含被吊证 id/旁挂灯态/吊销痕表/
  半截行「回退半截」钮）、`frontend/src/pages/Rules.jsx`（分叉口径选择器）、
  `frontend/src/styles.css`（灰态/回执/标记/回退钮样式）。已通过 `npm run build`。

最近一次整跑（2026-12-02，硬化状态机守卫后）：`bash scripts/run_all.sh` → 7/7 脚本
`RESULT: PASS`，退出码 0，**合计 214 条断言全部通过、0 失败**：

| 脚本 | 断言数 |
| --- | --- |
| `00_ui_revoke_button_gate.py` | 20 |
| `01_fork_assertions.py`（臂甲 31 + 臂乙 32 + 跨臂总断言 5） | 68 |
| `02_revoke_toggle_interleaved_half.py` | 38 |
| `03_lamp_cred_join_crosscheck.py` | 34 |
| `04_relight_after_revoke.py` | 23 |
| `rerun_a_cred_only_marked_lamp_lingering.py`（R2） | 13 |
| `rerun_b_lamp_sync_count_lamp_cojump.py`（R3） | 18 |

另验：系统裸 `python3` 可跑脚本（服务自动回退 `.venv`）；用初始快照版旧库
（`join_rules` 无 `revoke_mode`、无 `revocation_orders`）启动新版，`ALTER TABLE` 迁移成功，
旧种子 NB-1003 走 `只废证` 吊销回执/标记/灯态/计数全部正确，已收口单回退返回 409；
前端 `npm run build` 成功（44 模块）。
