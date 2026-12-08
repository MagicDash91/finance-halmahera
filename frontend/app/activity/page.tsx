"use client";
import { useState } from "react";
import { Badge, Empty, Err, PageHead, useAction, useApi } from "@/components/ui";
import { api, dt, post } from "@/lib/api";

export default function Activity() {
  const [action, setAction] = useState("");
  const log = useApi(`/api/activity?limit=300${action ? `&action=${action}` : ""}`, [action]);
  const kb = useApi("/api/knowledge");
  const me = useApi("/api/me");
  const rep = useApi(me.data?.permissions?.includes("activity.view_all") ? "/api/insights/repetitive" : null, [me.data]);
  const act = useAction(kb.reload);
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<any[] | null>(null);
  const canValidate = me.data?.permissions?.includes("knowledge.validate");

  return (
    <>
      <PageHead title="Activity Log & Knowledge Base" sub="Interaksi → Activity Log → Case History → Validasi Finance → Knowledge Base → dipakai kembali oleh agent. Percakapan tidak otomatis menjadi SOP." />
      <Err e={act.error || log.error} />
      <div className="grid2">
        <div className="card">
          <h2>Knowledge Base</h2>
          <form className="row" onSubmit={async (e) => { e.preventDefault(); setHits(q ? ((await act.run(() => api(`/api/knowledge?q=${encodeURIComponent(q)}`))) as any[]) : null); }}>
            <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Cari kasus, mis. kelebihan bayar" style={{ flex: 1 }} /><button>Cari</button></form>
          {(hits ?? kb.data)?.length === 0 && <Empty text="Belum ada entri." />}
          {(hits ?? kb.data)?.map((k: any) => (
            <div key={k.id} className="finding info" style={{ margin: "8px 0" }}>
              <div className="spread"><b>{k.title}</b><Badge v={k.status} /></div>
              <div className="small"><b>Masalah:</b> {k.problem}</div>
              <div className="small"><b>Penyelesaian:</b> {k.resolution}</div>
              {k.status === "DRAFT" && canValidate && <div className="row" style={{ marginTop: 4 }}>
                <button className="btn-sm btn-primary" onClick={() => act.run(() => post(`/api/knowledge/${k.id}/validate`, { ok: true }))}>Validasi</button>
                <button className="btn-sm btn-danger" onClick={() => act.run(() => post(`/api/knowledge/${k.id}/validate`, { ok: false }))}>Tolak</button></div>}
            </div>))}
        </div>
        <div className="card">
          <h2>Pekerjaan berulang (kandidat otomasi)</h2>
          {!rep.data && <p className="small muted">Khusus supervisor/pemilik.</p>}
          <table><tbody>{rep.data?.map((r: any) => <tr key={r.action}><td className="mono">{r.action}</td><td className="num">{r.count}×</td></tr>)}</tbody></table>
        </div>
      </div>
      <div className="card scroll">
        <div className="spread"><h2>Activity Log</h2>
          <select value={action} onChange={(e) => setAction(e.target.value)} style={{ width: 220 }}>
            <option value="">Semua aksi</option>{["assistant", "tool", "match", "bank", "expense", "escalation", "tariff", "promo", "honor", "knowledge", "access", "automation"].map((a) => <option key={a}>{a}</option>)}
          </select></div>
        <table>
          <thead><tr><th>Waktu (UTC)</th><th>Pengguna</th><th>Kanal</th><th>Aksi</th><th>Referensi</th><th>Detail</th></tr></thead>
          <tbody>{log.data?.map((a: any) => (
            <tr key={a.id}>
              <td className="small">{dt(a.at)}</td><td>{a.username}<div className="small muted">{a.role}</div></td><td><Badge v={a.channel} tone="gray" /></td>
              <td className="mono">{a.action} {a.outcome !== "ok" && <Badge v={a.outcome} />}</td>
              <td className="small">{a.ref_type} {a.ref_id}</td>
              <td className="small" style={{ maxWidth: 420 }}>{a.detail?.question ? <><b>T:</b> {a.detail.question}<br /><b>J:</b> {String(a.detail.answer).slice(0, 160)}…</> : <code>{JSON.stringify(a.detail).slice(0, 180)}</code>}</td>
            </tr>))}</tbody>
        </table>
      </div>
    </>
  );
}
