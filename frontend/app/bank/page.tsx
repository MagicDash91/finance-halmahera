"use client";
import { useState } from "react";
import { Badge, Empty, Err, PageHead, useAction, useApi } from "@/components/ui";
import { dmy, post, rp, upload } from "@/lib/api";

export default function Bank() {
  const accounts = useApi("/api/bank/accounts");
  const proposals = useApi("/api/bank/proposals");
  const [filter, setFilter] = useState("UNMATCHED,EXCEPTION,PROPOSED");
  const txns = useApi(`/api/bank/transactions?direction=CR${filter ? `&status=${filter}` : ""}`, [filter]);
  const batches = useApi("/api/bank/batches");
  const refresh = () => { proposals.reload(); txns.reload(); batches.reload(); };
  const act = useAction(refresh);
  const [result, setResult] = useState<string | null>(null);
  const [acct, setAcct] = useState("1");
  const [alloc, setAlloc] = useState<{ txn: any; invoice: string; amount: string; note: string } | null>(null);

  const doUpload = async (path: string, file: File | undefined, extra?: Record<string, string>) => {
    if (!file) return;
    const f = new FormData(); f.append("file", file);
    Object.entries(extra ?? {}).forEach(([k, v]) => f.append(k, v));
    const r: any = await act.run(() => upload(path, f));
    if (r) setResult(JSON.stringify(r, null, 1));
  };

  return (
    <>
      <PageHead title="Mutasi Bank & Payment Matching" sub="Upload mutasi tetap kewenangan Finance. Agent hanya mengusulkan; status LUNAS berubah setelah Anda konfirmasi." />
      <div className="card">
        <div className="form-grid">
          <div className="span2"><label>Rekening penerimaan</label>
            <select value={acct} onChange={(e) => setAcct(e.target.value)}>
              {accounts.data?.map((a: any) => <option key={a.id} value={a.id}>{a.bank} {a.account_no} · {a.name}</option>)}
            </select></div>
          <div><label>Upload mutasi (CSV / XLSX / PDF)</label>
            <input type="file" accept=".csv,.xlsx,.pdf" onChange={(e) => doUpload("/api/bank/import", e.target.files?.[0], { account_id: acct })} /></div>
          <div><label>Tagihan siswa (export Google Sheets, CSV)</label>
            <input type="file" accept=".csv" onChange={(e) => doUpload("/api/invoices/import", e.target.files?.[0])} /></div>
        </div>
        <div className="row" style={{ marginTop: 10 }}>
          <button onClick={() => act.run(async () => setResult(JSON.stringify(await post("/api/bank/match/run"), null, 1)))} disabled={act.busy}>Jalankan matching ulang</button>
          <label className="row small" style={{ margin: 0, fontWeight: 400 }}>Cek silang Accurate (CSV export penerimaan):
            <input type="file" accept=".csv" style={{ width: 220 }} onChange={(e) => doUpload("/api/bank/accurate-crosscheck", e.target.files?.[0])} /></label>
        </div>
        <Err e={act.error} />
        {result && <pre>{result}</pre>}
        {batches.data?.length > 0 && <p className="small muted">Upload terakhir: {batches.data.slice(0, 3).map((b: any) => `${b.filename} (${b.new} baru, ${b.duplicates} duplikat dilewati)`).join(" · ")}</p>}
      </div>

      <div className="card">
        <h2>Usulan matching menunggu konfirmasi ({proposals.data?.length ?? 0})</h2>
        {proposals.data?.length === 0 && <Empty text="Tidak ada usulan. Upload mutasi untuk memulai." />}
        <div className="scroll"><table>
          {proposals.data?.length > 0 && <thead><tr><th>Mutasi</th><th className="num">Nominal</th><th>Usulan alokasi</th><th>Alasan</th><th></th></tr></thead>}
          <tbody>{proposals.data?.map((p: any) => (
            <tr key={p.group}>
              <td>{dmy(p.txn.date)} <span className="small muted">#{p.txn.id}</span><div className="small">{p.txn.description}</div></td>
              <td className="num">{rp(p.txn.amount)}</td>
              <td><Badge v={p.match_type} /> <span className="small muted">yakin {Math.round(p.confidence * 100)}%</span>
                {p.allocations.map((a: any) => <div key={a.invoice_no} className="small"><span className="mono">{a.invoice_no}</span> {a.student} ({a.outlet}) {a.period}: <b>{rp(a.amount)}</b> dari sisa {rp(a.outstanding)}</div>)}</td>
              <td className="small">{p.reasons.map((r: string, i: number) => <div key={i}>• {r}</div>)}
                {p.txn.exceptions.map((e: any) => <div key={e.id}><Badge v={e.kind} tone="red" /> {e.message}</div>)}</td>
              <td><div className="row">
                <button className="btn-primary btn-sm" disabled={act.busy} onClick={() => act.run(() => post(`/api/bank/proposals/${p.group}/confirm`, { note: "diverifikasi" }))}>Konfirmasi</button>
                <button className="btn-sm btn-danger" disabled={act.busy} onClick={() => { const n = prompt("Alasan menolak usulan?"); if (n) act.run(() => post(`/api/bank/proposals/${p.group}/reject`, { note: n })); }}>Tolak</button>
              </div></td>
            </tr>))}</tbody>
        </table></div>
      </div>

      <div className="card">
        <div className="spread"><h2>Mutasi masuk</h2>
          <select value={filter} onChange={(e) => setFilter(e.target.value)} style={{ width: 260 }}>
            <option value="UNMATCHED,EXCEPTION,PROPOSED">Perlu perhatian</option><option value="EXCEPTION">Exception saja</option>
            <option value="MATCHED">Sudah cocok</option><option value="">Semua</option>
          </select></div>
        {alloc && (
          <div className="notice">
            <b>Alokasi manual txn #{alloc.txn.id}</b> ({rp(alloc.txn.amount)}, sudah teralokasi {rp(alloc.txn.allocated)})
            <div className="row" style={{ marginTop: 6 }}>
              <input placeholder="No. tagihan, mis. INV-2612-004" value={alloc.invoice} onChange={(e) => setAlloc({ ...alloc, invoice: e.target.value })} style={{ width: 200 }} />
              <input placeholder="Nominal" value={alloc.amount} onChange={(e) => setAlloc({ ...alloc, amount: e.target.value })} style={{ width: 120 }} />
              <input placeholder="Catatan koreksi (wajib)" value={alloc.note} onChange={(e) => setAlloc({ ...alloc, note: e.target.value })} style={{ flex: 1 }} />
              <button className="btn-primary btn-sm" disabled={!alloc.note || !alloc.invoice} onClick={() => act.run(() => post(`/api/bank/transactions/${alloc.txn.id}/allocate`, { allocations: [{ invoice_no: alloc.invoice.trim(), amount: Number(alloc.amount) }], note: alloc.note })).then(() => setAlloc(null))}>Simpan</button>
              <button className="btn-sm" onClick={() => setAlloc(null)}>Batal</button>
            </div>
          </div>)}
        <div className="scroll"><table>
          <thead><tr><th>Tanggal</th><th>Rekening</th><th>Keterangan</th><th className="num">Nominal</th><th>Status</th><th>Catatan</th><th></th></tr></thead>
          <tbody>{txns.data?.map((t: any) => (
            <tr key={t.id}>
              <td>{dmy(t.date)}</td><td className="small">{t.bank} {t.account}</td><td className="small">{t.description}</td>
              <td className="num">{rp(t.amount)}{t.allocated > 0 && t.allocated < t.amount && <div className="small muted">teralokasi {rp(t.allocated)}</div>}</td>
              <td><Badge v={t.status} />{t.accurate_ref && <div className="small muted">Accurate {t.accurate_ref}</div>}</td>
              <td className="small">{t.exceptions.map((e: any) => <div key={e.id}><Badge v={e.kind} tone="red" /> {e.message}</div>)}</td>
              <td>{t.status !== "MATCHED" && <button className="btn-sm" onClick={() => setAlloc({ txn: t, invoice: "", amount: String(t.amount - t.allocated), note: "" })}>Alokasi manual</button>}</td>
            </tr>))}</tbody>
        </table></div>
        {txns.data?.length === 0 && <Empty text="Tidak ada mutasi pada filter ini." />}
      </div>
    </>
  );
}
