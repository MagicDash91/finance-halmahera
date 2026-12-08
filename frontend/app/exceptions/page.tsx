"use client";
import { useState } from "react";
import { Badge, Empty, Err, PageHead, useAction, useApi } from "@/components/ui";
import { dt, post } from "@/lib/api";

export default function Exceptions() {
  const [status, setStatus] = useState("OPEN");
  const list = useApi(`/api/exceptions?status=${status}`, [status]);
  const act = useAction(list.reload);
  const [editing, setEditing] = useState<number | null>(null);
  const [text, setText] = useState("");
  const [kb, setKb] = useState(true);

  const kinds = Array.from(new Set((list.data ?? []).map((e: any) => e.kind)));
  return (
    <>
      <PageHead title="Exception Queue" sub="Semua hal yang perlu dilihat manusia. Penyelesaian bisa diusulkan masuk Knowledge Base (divalidasi supervisor).">
        <select value={status} onChange={(e) => setStatus(e.target.value)} style={{ width: 160 }}>
          <option>OPEN</option><option>RESOLVED</option><option>DISMISSED</option><option>ALL</option></select>
      </PageHead>
      <div className="row" style={{ marginBottom: 12 }}>{kinds.map((k: any) => <Badge key={k} v={`${k} · ${list.data.filter((e: any) => e.kind === k).length}`} tone="gray" />)}</div>
      <Err e={act.error} />
      <div className="card">
        {list.data?.length === 0 && <Empty text="Tidak ada exception." />}
        <table><tbody>{list.data?.map((e: any) => (
          <tr key={e.id}>
            <td style={{ width: 180 }}><Badge v={e.kind} tone={e.severity === "high" ? "red" : e.severity === "medium" ? "amber" : "gray"} /><div className="small muted">{e.ref_type} {e.ref_id}</div><div className="small muted">{dt(e.created_at)}</div></td>
            <td>{e.message}
              {e.resolution && <div className="ok small">✔ {e.resolution} — {e.resolved_by}</div>}
              {editing === e.id && (
                <div style={{ marginTop: 8 }}>
                  <textarea value={text} onChange={(ev) => setText(ev.target.value)} placeholder="Bagaimana kasus ini diselesaikan? (akan menjadi histori kasus)" />
                  <label className="row small" style={{ fontWeight: 400 }}><input type="checkbox" checked={kb} onChange={(ev) => setKb(ev.target.checked)} style={{ width: "auto" }} /> Usulkan sebagai Knowledge Base (perlu validasi supervisor)</label>
                  <div className="row">
                    <button className="btn-primary btn-sm" disabled={!text || act.busy} onClick={() => act.run(() => post(`/api/exceptions/${e.id}/resolve`, { resolution: text, propose_kb: kb })).then(() => { setEditing(null); setText(""); })}>Selesaikan</button>
                    <button className="btn-sm" disabled={!text || act.busy} onClick={() => act.run(() => post(`/api/exceptions/${e.id}/resolve`, { resolution: text, dismiss: true })).then(() => { setEditing(null); setText(""); })}>Abaikan (bukan masalah)</button>
                    <button className="btn-sm" onClick={() => setEditing(null)}>Batal</button>
                  </div>
                </div>)}
            </td>
            <td style={{ width: 110 }}>{e.status === "OPEN" ? (editing !== e.id && <button className="btn-sm" onClick={() => { setEditing(e.id); setText(""); }}>Tangani</button>) : <Badge v={e.status} />}</td>
          </tr>))}</tbody></table>
      </div>
    </>
  );
}
