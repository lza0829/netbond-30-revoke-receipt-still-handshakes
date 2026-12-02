#!/usr/bin/env python3
"""netbond「吊销灯态分叉」校验共用夹具（仅用 Python 标准库）。

职责：
- 按需拉起一个干净的 uvicorn 后端（每个校验脚本独立临时库，保证复跑水位一致）；
  若设置 NETBOND_BASE_URL（例如 docker-compose 的 http://localhost:12500），则直连外部服务。
- 提供中文路径 JSON 客户端、断言记录器、入网亮灯前置构造、六面旁读快照。

被 scripts/ 下各编号脚本 import；也可被 run_all.py 逐个拉起。
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections import deque
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"

ARM_CRED_ONLY = "只废证"
ARM_LAMP_SYNC = "带动熄"


class ApiError(Exception):
    def __init__(self, status: int, payload):
        self.status = status
        self.payload = payload
        super().__init__(f"HTTP {status}: {json.dumps(payload, ensure_ascii=False)[:300]}")


class Client:
    """极简 JSON HTTP 客户端；中文路径做 percent-quote。"""

    def __init__(self, base_url: str, timeout: float = 30.0):
        self.base = base_url.rstrip("/")
        self.timeout = timeout

    def request(self, method: str, path: str, body=None, timeout: float | None = None):
        # 所有业务路由都挂在 /api 前缀下；调用方可传 "/待入网册" 或 "/api/待入网册"
        if not path.startswith("/api/") and path != "/api":
            path = "/api" + path
        url = self.base + urllib.parse.quote(path, safe="/?=&%{}")
        data = None
        headers = {"Accept": "application/json"}
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw.strip() else None
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", errors="replace")
            try:
                payload = json.loads(raw)
            except Exception:
                payload = {"raw": raw}
            raise ApiError(e.code, payload) from None
        except urllib.error.URLError as e:
            raise ApiError(0, {"url_error": str(e)}) from None

    def get(self, path: str):
        return self.request("GET", path)

    def post(self, path: str, body=None, timeout: float | None = None):
        return self.request("POST", path, {} if body is None else body, timeout=timeout)


class Check:
    """断言记录器：逐条打印 PASS/FAIL，结尾给机器可读 RESULT 行。"""

    def __init__(self, title: str):
        self.title = title
        self.passed = 0
        self.failures: list[tuple[str, str]] = []

    def ok(self, cond: bool, label: str, detail: str = "") -> bool:
        if cond:
            self.passed += 1
            print(f"  [PASS] {label}")
        else:
            self.failures.append((label, detail))
            print(f"  [FAIL] {label}" + (f"  -> {detail}" if detail else ""))
        return bool(cond)

    def info(self, msg: str):
        print(f"  [ .. ] {msg}")

    def table(self, headers: list[str], rows: list[list]):
        widths = [len(h) for h in headers]
        str_rows = [[("" if v is None else str(v)) for v in r] for r in rows]
        for r in str_rows:
            for i, v in enumerate(r):
                widths[i] = max(widths[i], min(len(v), 48))

        def line(cells):
            return "  " + " | ".join(c[:48].ljust(widths[i]) for i, c in enumerate(cells))

        print(line(headers))
        print("  " + "-+-".join("-" * w for w in widths))
        for r in str_rows:
            print(line(r))

    def finish(self) -> bool:
        total = self.passed + len(self.failures)
        print(f"\n== {self.title}：{total} 条断言，通过 {self.passed}，失败 {len(self.failures)} ==")
        for label, detail in self.failures:
            print(f"  [FAIL-DETAIL] {label} :: {detail}")
        verdict = "PASS" if not self.failures else "FAIL"
        print(f"RESULT: {verdict}  {self.title}")
        return not self.failures


def _free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _server_python() -> str:
    env_py = os.environ.get("NETBOND_PYTHON")
    if env_py:
        return env_py
    try:
        import fastapi  # noqa: F401

        return sys.executable
    except Exception:
        venv_py = ROOT / ".venv" / "bin" / "python"
        if venv_py.exists():
            return str(venv_py)
        return sys.executable


def _wait_health(c: Client, proc: subprocess.Popen | None, logs: deque, deadline_s: float = 25.0):
    deadline = time.time() + deadline_s
    last_err = ""
    while time.time() < deadline:
        if proc is not None and proc.poll() is not None:
            raise RuntimeError("后端进程提前退出:\n" + "\n".join(list(logs)[-40:]))
        try:
            h = c.get("/api/健康")
            if h and h.get("状态") == "正常":
                return
        except ApiError as e:
            last_err = str(e)
        time.sleep(0.25)
    raise RuntimeError(f"后端健康检查超时：{last_err}\n" + "\n".join(list(logs)[-40:]))


@contextmanager
def server():
    """启动一个带全新临时库的后端（或使用 NETBOND_BASE_URL 外部服务）。yield Client。"""
    external = os.environ.get("NETBOND_BASE_URL", "").strip()
    if external:
        c = Client(external)
        _wait_health(c, None, deque())
        print(f"[harness] 使用外部后端 {external}")
        yield c
        return

    run_dir = Path(tempfile.mkdtemp(prefix="netbond-check-"))
    db_path = run_dir / "netbond-check.db"
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    env = os.environ.copy()
    env["NETBOND_DB"] = str(db_path)
    env["PYTHONPATH"] = str(BACKEND) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    logs: deque[str] = deque(maxlen=500)
    proc = subprocess.Popen(
        [_server_python(), "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=str(BACKEND),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )

    def _pump():
        assert proc.stdout is not None
        for line in proc.stdout:
            logs.append(line.rstrip())

    reader = threading.Thread(target=_pump, daemon=True)
    reader.start()

    c = Client(base)
    print(f"[harness] 临时后端 {base}  库={db_path}  py={_server_python()}")
    try:
        _wait_health(c, proc, logs)
        yield c
    except Exception:
        print("[harness] 后端日志尾部：\n" + "\n".join(list(logs)[-30:]), file=sys.stderr)
        raise
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def uid(n: int = 8) -> str:
    return uuid.uuid4().hex[:n]


def provision_joined(c: Client, name: str | None = None, serial: str | None = None) -> dict:
    """走完整入网链构造前置：待入网册登记 → 配网闸开闸 → 凭证匣下发 → 握手满三步。

    收口后设备 join_state=已入网、在线灯=亮、凭证 status=有效（即题设同一条件）。
    """
    dev = c.post(
        "/待入网册",
        {
            "name": name or f"校验廊灯-{uid(6)}",
            "serial": serial or f"NB-T{uid(10).upper()}",
        },
    )
    did = dev["id"]
    sess = c.post("/配网闸/开闸", {"device_id": did})
    sid = sess["id"]
    cred = c.post("/凭证匣/下发", {"device_id": did, "session_id": sid})
    for i in range(1, 4):
        c.post(
            "/握手轨/推进一步",
            {"session_id": sid, "ok": True, "detail": f"校验握手第{i}步"},
        )
    return {"device_id": did, "session_id": sid, "cred_id": cred["id"], "cred": cred}


def seed_canonical(c: Client) -> dict:
    """读取种子夹具 NB-1003（设备3）：已入网 + 灯亮 + 凭证#1 有效。"""
    devs = c.get("/待入网册")
    dev = next((d for d in devs if d.get("serial") == "NB-1003"), None)
    creds = c.get("/凭证匣")
    cred = next((x for x in creds if x["id"] == 1), None)
    lamps = c.get("/在线灯")
    lamp = next((l for l in lamps if l["device_id"] == (dev["id"] if dev else 3)), None)
    return {"device": dev, "cred": cred, "lamp": lamp}


def set_arm(c: Client, arm: str) -> dict:
    rules = c.post("/配网规", {"revoke_mode": arm})
    assert rules.get("revoke_mode") == arm, f"口径切换失败：{rules}"
    return rules


def snapshot(c: Client, device_id: int, cred_id: int | None = None) -> dict:
    """吊销后立刻对六个面做联核快照（全部为旁读，不产生业务写）。"""
    devs = c.get("/待入网册")
    lamps = c.get("/在线灯")
    creds = c.get("/凭证匣")
    corridor = c.get("/核读廊")
    summary = c.get("/核读廊/摘要")
    gates = c.get("/配网闸")
    rotates = c.get("/轮换口")
    steps = c.get("/握手轨")
    marks = c.get("/回退痕")
    orders = c.get("/凭证匣/吊销痕")

    dev = next((d for d in devs if d["id"] == device_id), None)
    lamp = next((l for l in lamps if l["device_id"] == device_id), None)
    dcreds = [x for x in creds if x["device_id"] == device_id]
    valid_creds = [x for x in dcreds if x["status"] == "有效"]
    if cred_id is not None:
        cred = next((x for x in dcreds if x["id"] == cred_id), None)
    else:
        cred = dcreds[-1] if dcreds else None
    rev_rows = [
        r
        for r in corridor
        if r.get("kind") == "吊销" and (cred_id is None or str(cred_id) in (r.get("projection") or ""))
    ]
    half_rows = [r for r in rev_rows if "半截" in (r.get("projection") or "")]
    complete_rows = [r for r in rev_rows if "完成" in (r.get("projection") or "")]
    dev_orders = [o for o in orders if o["device_id"] == device_id]
    dev_gates = [s for s in gates if s["device_id"] == device_id]
    dev_rotates = [j for j in rotates if j["device_id"] == device_id]
    dev_marks = [m for m in marks if m.get("note") and f"吊销单" in (m.get("note") or "")]
    return {
        "device": dev,
        "join_state": dev["join_state"] if dev else None,
        "lamp": lamp,
        "lamp_state": lamp["lamp"] if lamp else None,
        "lamp_updated_at": lamp["updated_at"] if lamp else None,
        "creds": dcreds,
        "cred": cred,
        "cred_status": cred["status"] if cred else None,
        "device_valid_count": len(valid_creds),
        "summary": summary,
        "corridor": corridor,
        "rev_rows": rev_rows,
        "half_rows": half_rows,
        "complete_rows": complete_rows,
        "orders": dev_orders,
        "gates": dev_gates,
        "rotates": dev_rotates,
        "handshake_steps": [s for s in steps if s.get("session_id") in {g["id"] for g in dev_gates}],
        "rollback_marks": dev_marks,
    }


def call_revoke(c: Client, cred_id: int, **payload):
    body = {"cred_id": cred_id}
    body.update(payload)
    return c.post("/凭证匣/吊销", body, timeout=30)


def arm_expectations(arm: str) -> dict:
    if arm == ARM_CRED_ONLY:
        return {"lamp": "亮", "join_state": "已入网", "marker": "证废灯滞", "order_status": "已吊销"}
    return {"lamp": "熄", "join_state": "待入网", "marker": "证灯同跳", "order_status": "已吊销"}
