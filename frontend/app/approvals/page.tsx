"use client";
import { useState } from "react";
import { Badge, Empty, Err, PageHead, useAction, useApi } from "@/components/ui";
import { dt, post, rp } from "@/lib/api";

export default function Approvals() {
  const [status, setStatus] = useState("PENDING");
  const list = useApi(`/api/escalations?status=${status}`, [status]);
  const me = useApi("/api/me");
  const act = useAction(list.reload);
  const canDecide = me.data?.permissions?.includes("escalation.decide");

  const decide = (id: number, approve: boolean) => {
    const note = prompt(approve ? "Catatan persetujuan (opsional)" : "Alasan penolakan");
    if (!approve && !note) return;
    act.run(() => post(`/api/escalations/${id}/decide`, { approve, note }));
  };

  return (
    <>
      <PageHead title="Eskalasi Agent CEO" sub="Agent CEO menyiapkan ringkasan, risiko, dan pertanyaan. Keputusan FINAL oleh pemilik / pejabat berwenang.">
        <select value={status} onChange={(e) => setStatus(e.target.value)} style={{ width: 180 }}>
          <option>PENDING</option><option>APPROVED</option><option>REJECTED</option><option>ALL</option></select>
      </PageHead>
      {!canDecide && <div className="notice">Anda dapat melihat antrian, tetapi hanya pemilik yang dapat memutuskan. Ganti pengguna ke "Pemilik HMS" untuk mencoba.</div>}
      <Err e={act.error} />
      {list.data?.length === 0 && <Empty text="Tidak ada eskalasi." />}
      {list.data?.map((e: any) => (
        <div className="card" key={e.id}>
          <div className="spread">
            <div><Badge v={e.kind} tone="amber" /> <b>{e.title}</b> <span className="small muted">· {e.ref_type} {e.ref_id} · oleh {e.created_by} · {dt(e.created_at)}</span></div>
            {e.status === "PENDING" && canDecide ? (
              <div className="row"><button className="btn-primary btn-sm" disabled={act.busy} onClick={() => decide(e.id, true)}>Setujui</button>
                <button className="btn-sm btn-danger" disabled={act.busy} onClick={() => decide(e.id, false)}>Tolak</button></div>
            ) : <Badge v={e.status} />}
          </div>
          <p><b>Alasan eskalasi:</b> {e.reason}</p>
          {e.review?.amount !== undefined && <p>Nominal {rp(e.review.amount)} · vendor {e.review.vendor ?? "–"} · jatuh tempo {e.review.due_date ?? "–"}</p>}
          {e.review?.findings?.filter((f: any) => f.severity !== "info").map((f: any, i: number) => <div key={i} className={`finding ${f.severity}`}><b>{f.code}</b> — {f.message}</div>)}
          {e.review?.questions && <><h3>Pertanyaan untuk pengambil keputusan</h3><ul>{e.review.questions.map((q: string) => <li key={q}>{q}</li>)}</ul></>}
          {e.review && !e.review.questions && <pre>{JSON.stringify(e.review, null, 1)}</pre>}
          {e.decided_by && <p className="small muted">Diputuskan {e.decided_by} · {dt(e.decided_at)} {e.decision_note && `· "${e.decision_note}"`}</p>}
        </div>
      ))}
    </>
  );
}
