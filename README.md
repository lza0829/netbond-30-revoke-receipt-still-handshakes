# 配网栓 netbond

设备入网/凭证/灯态/核读的中文域夹具（FastAPI + SQLite + React/Vite）。
本仓库在初始快照上补齐了**凭证匣吊销的灯态分叉与半截回滚**权威实现及可复跑验收脚本。

## 一句话口径

同一前置条件「设备已入网 · 在线灯亮 · 凭证匣仍有有效证」下，吊销支持两种唯一口径
（`/api/配网规` 的 `revoke_mode`），两臂在「被吊证已非有效、有效计数归零」的共同前提下
对灯态/入网态**相反可核**：

- `只废证`：证废、计数归零；灯可滞亮（灯行不写）、入网态保持已入网；
  核读廊吊销行标 **证废灯滞**（不得静默熄灯充数）。
- `带动熄`：证废与灯→熄、入网态→待入网同跳；核读廊标 **证灯同跳**
  （不得留下亮灯 + 有效证双花）。

吊销采用两阶段 saga：证废后落「半截」脏态（待入网册 `吊销半截` 与核读廊半截吊销行
同时可翻），交错打断/收口失败经 `/api/凭证匣/吊销/{id}/回退` 精确回到吊销前水位
（仅半截单可回退，已收口单 409；重复回退幂等），回退痕与核读廊回退行留痕；
凭证匣页面吊销痕表对半截单提供「回退半截」钮；吊销回执必带被吊证 id。

## 验证结果

`bash scripts/run_all.sh` 一键复跑：**7/7 脚本 PASS、退出码 0、214 条断言 0 失败**
（UI 门 20；分叉断言 31+32+5；交错半截 38；灯证入网对拍 34；吊销后再拨亮 23；
复跑 R2 13、R3 18）。另验证前端 `npm run build` 通过、裸系统 python 可跑、
初始快照旧库经 `ALTER TABLE` 迁移后全流程正确。每条题面要求到脚本的映射见
[`scripts/README.md`](scripts/README.md)。

## 跑验收脚本（交付主体）

```bash
bash scripts/run_all.sh          # 7 个脚本全跑：UI 门 + 分叉断言 + 交错半截 + 对拍 + 再拨亮 + 两份复跑
```

脚本各自拉起临时后端与全新临时库，可任意复跑；详见 **[`scripts/README.md`](scripts/README.md)**
（含每条题面要求到脚本/断言的映射、端点与状态机说明、`NETBOND_BASE_URL` 用法）。

## 手动起服务

```bash
python3 -m venv .venv && .venv/bin/pip install -r backend/requirements.txt
(cd backend && NETBOND_DB=./netbond.db ../.venv/bin/python -m uvicorn app.main:app --port 12500)

cd frontend && npm install --cache /tmp/npm-cache && npm run dev   # 或 npm run build
```

或 `docker compose up --build`（API :12500，Web :7500，`/api` 经 nginx 代理）。

主要读面：`/api/凭证匣`（含 `/吊销`、`/吊销痕`）、`/api/在线灯`、`/api/待入网册`、
`/api/核读廊`、`/api/配网闸`、`/api/轮换口`、`/api/握手轨`、`/api/回退痕`、`/api/配网规`。

边界：本夹具只裁决「吊销后灯证入网态」；无证拨亮、心跳超时、已入网关闸、回退后灯
均为独立题面，脚本 `04` 专门把无证拨亮与吊销后灯态分账，不混账。
