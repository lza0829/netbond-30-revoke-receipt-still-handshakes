import React, { useEffect, useState } from "react";
import { api } from "../api";

const ARMS = ["只废证", "带动熄"];

export default function Creds() {
  const [rows, setRows] = useState([]);
  const [sessions, setSessions] = useState([]);
  const [lamps, setLamps] = useState([]);
  const [orders, setOrders] = useState([]);
  const [rules, setRules] = useState(null);
  const [sessionId, setSessionId] = useState("");
  const [ssid, setSsid] = useState("home-edge");
  const [arm, setArm] = useState("只废证");
  const [receipt, setReceipt] = useState(null);
  const [busyId, setBusyId] = useState(null);
  const [rbBusyId, setRbBusyId] = useState(null);
  const [err, setErr] = useState("");

  const load = () =>
    Promise.all([api("/凭证匣"), api("/配网闸"), api("/在线灯"), api("/凭证匣/吊销痕"), api("/配网规")])
      .then(([c, s, l, o, r]) => {
        setRows(c);
        setSessions(s);
        setLamps(l);
        setOrders(o);
        setRules(r);
        if (!sessionId && s[0]) setSessionId(String(s[0].id));
        setArm((prev) => prev || r.revoke_mode || "只废证");
      })
      .catch((e) => setErr(String(e.message || e)));

  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const cur = sessions.find((s) => String(s.id) === String(sessionId));
  const lampByDevice = Object.fromEntries(lamps.map((l) => [l.device_id, l]));

  const issue = () => {
    setErr("");
    api("/凭证匣/下发", {
      method: "POST",
      body: JSON.stringify({ device_id: cur.device_id, session_id: Number(sessionId), ssid }),
    })
      .then(load)
      .catch((e) => setErr(String(e.message || e)));
  };

  // 凭证匣点吊销：对「有效」行启用；非有效行钮灰态（disabled），灰态点击不发请求、不作验收。
  const revoke = async (r) => {
    setErr("");
    setReceipt(null);
    setBusyId(r.id);
    try {
      const rec = await api("/凭证匣/吊销", {
        method: "POST",
        body: JSON.stringify({ cred_id: r.id, mode: arm }),
      });
      setReceipt(rec);
      await load();
    } catch (e) {
      setErr("吊销未收口/被拒：" + String(e.message || e));
      await load();
    } finally {
      setBusyId(null);
    }
  };

  // 半截吊销单回退到吊销前水位（仅 status=半截 可点；已收口单后端 409，已回退单幂等）
  const rollbackOrder = async (o) => {
    setErr("");
    setRbBusyId(o.id);
    try {
      const comp = await api(`/凭证匣/吊销/${o.id}/回退`, {
        method: "POST",
        body: JSON.stringify({ note: "凭证匣页面巡检触发：半截吊销回退" }),
      });
      setReceipt({
        结果: comp["结果"] || "已回退",
        吊销单id: comp["吊销单id"] || o.id,
        凭证id: comp["凭证id"] || o.cred_id,
        arm: o.arm,
        核读标记: "吊销半截回退·证灯入网态回水位",
      });
      await load();
    } catch (e) {
      setErr("半截回退被拒：" + String(e.message || e));
      await load();
    } finally {
      setRbBusyId(null);
    }
  };

  return (
    <div className="panel">
      <h2>凭证匣 · 吊销收口</h2>
      <div className="row">
        <label className="arm-pick">
          吊销口径
          <select value={arm} onChange={(e) => setArm(e.target.value)}>
            {ARMS.map((a) => (
              <option key={a} value={a}>
                {a}
                {a === "只废证" ? "（只废证·灯滞·态留·核读标证废灯滞）" : "（带动熄·灯熄·态回待入网·核读标证灯同跳）"}
              </option>
            ))}
          </select>
        </label>
        <span className="mono hint">当前配网规口径：{rules?.revoke_mode || "只废证"}（在「配网规」页可保存为全局默认）</span>
      </div>

      <div className="row">
        <select value={sessionId} onChange={(e) => setSessionId(e.target.value)}>
          {sessions.map((s) => (
            <option key={s.id} value={s.id}>
              会话{s.id} · 设备{s.device_id} · {s.status}
            </option>
          ))}
        </select>
        <input value={ssid} onChange={(e) => setSsid(e.target.value)} />
        <button onClick={issue}>下发</button>
      </div>

      {err && <div className="err">{err}</div>}
      {receipt && (
        <div className={"receipt " + (receipt["结果"] === "半截" ? "receipt-half" : "")}>
          <b>吊销回执</b>：结果={receipt["结果"]} · 吊销单id={receipt["吊销单id"]} · 被吊证id=
          {receipt["凭证id"] ?? receipt.cred_id} · 臂={receipt["口径臂"] || receipt.arm}
          {receipt["凭证状态"] && <> · 凭证={receipt["凭证状态"]}（非有效）</>}
          {receipt["灯态"] && <> · 灯={receipt["灯态"]}</>}
          {receipt["入网态"] && <> · 入网态={receipt["入网态"]}</>}
          {typeof receipt["设备有效证计数"] === "number" && <> · 设备有效证计数={receipt["设备有效证计数"]}</>}
          {receipt["核读标记"] && <> · 核读廊标记=「{receipt["核读标记"]}」</>}
          {receipt["脏态面"] && (
            <div className="mono">半截脏态同时挂出：{receipt["脏态面"].join("；")}；可走吊销痕回退。</div>
          )}
        </div>
      )}

      <table>
        <thead>
          <tr>
            <th>编号</th>
            <th>设备</th>
            <th>旁挂在线灯</th>
            <th>会话</th>
            <th>SSID</th>
            <th>版本</th>
            <th>状态</th>
            <th>吊销</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => {
            const lamp = lampByDevice[r.device_id];
            const revocable = r.status === "有效";
            return (
              <tr key={r.id} className={revocable ? "row-live" : "row-dead"}>
                <td className="mono">{r.id}</td>
                <td className="mono">{r.device_id}</td>
                <td>
                  <span className={"pill " + (lamp && lamp.lamp === "亮" ? "" : "bad")}>
                    {lamp ? lamp.lamp : "无灯行"}
                  </span>
                </td>
                <td className="mono">{r.session_id ?? "-"}</td>
                <td>{r.ssid}</td>
                <td className="mono">v{r.token_ver}</td>
                <td>
                  <span className={"pill" + (r.status !== "有效" ? " bad" : "")}>{r.status}</span>
                </td>
                <td>
                  <button
                    type="button"
                    className="warn revoke-btn"
                    disabled={!revocable || busyId === r.id}
                    title={revocable ? `按「${arm}」口径吊销凭证 #${r.id}` : `凭证 #${r.id} 已为「${r.status}」，灰态不可吊销`}
                    onClick={() => revoke(r)}
                  >
                    {busyId === r.id ? "吊销中…" : "吊销"}
                  </button>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>

      <h2 className="sub-h">吊销痕（吊销单生命周期：半截 / 已吊销 / 已回退）</h2>
      <table>
        <thead>
          <tr>
            <th>吊销单</th>
            <th>被吊证</th>
            <th>设备</th>
            <th>口径臂</th>
            <th>阶段</th>
            <th>状态</th>
            <th>备注</th>
            <th>时间</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          {orders.length === 0 && (
            <tr>
              <td colSpan={9} className="muted">
                尚无吊销单；对有效证点「吊销」后在此留痕。
              </td>
            </tr>
          )}
          {orders.map((o) => (
            <tr key={o.id}>
              <td className="mono">#{o.id}</td>
              <td className="mono">#{o.cred_id}</td>
              <td className="mono">{o.device_id}</td>
              <td>
                <span className={"pill " + (o.arm === "带动熄" ? "" : "bad")}>{o.arm}</span>
              </td>
              <td>{o.stage}</td>
              <td>
                <span className={"pill" + (o.status === "已吊销" ? "" : o.status === "已回退" ? "ghost-pill" : " bad")}>
                  {o.status}
                </span>
              </td>
              <td className="mono">{o.note || "-"}</td>
              <td className="mono">{o.updated_at}</td>
              <td>
                {o.status === "半截" ? (
                  <button
                    type="button"
                    className="warn revoke-btn rollback-btn"
                    disabled={rbBusyId === o.id}
                    title={`吊销单 #${o.id} 停在半截：回退到吊销前的证/灯/入网态水位`}
                    onClick={() => rollbackOrder(o)}
                  >
                    {rbBusyId === o.id ? "回退中…" : "回退半截"}
                  </button>
                ) : (
                  <span className="muted">—</span>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
