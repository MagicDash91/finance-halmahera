"use client";
import { useState } from "react";
import { Badge, Err, PageHead, useAction, useApi } from "@/components/ui";
import { dmy, post, rp } from "@/lib/api";

export default function Receivables() {
  const [outlet, setOutlet] = useState("");
  const ag = useApi(`/api/receivables/aging${outlet ? `?outlet=${encodeURIComponent(outlet)}` : ""}`, [outlet]);
  const act = useAction(ag.reload);
  const [draft, setDraft] = useState<{ inv: string; text: string } | null>(null);
  const d = ag.data;
  const outlets = d ? Object.keys(d.by_outlet) : [];

  const makeDraft = async (inv: string) => {
    const r: any = await act.run(() => post(`/api/receivables/${inv}/draft`));
    if (r) setDraft({ inv, text: r.blocked ? `⚠ ${r.reason}` : r.message });
  };
  const record = (inv: string) => {
    const result = prompt("Hasil follow-up (mis. 'janji bayar', 'tidak dibalas', 'sudah transfer')"); if (!result) return;
    const promise_date = prompt("Tanggal janji bayar (YYYY-MM-DD, opsional)") || null;
    act.run(() => post(`/api/receivables/${inv}/followup`, { result, promise_date }));
  };

  return (
    <>
      <PageHead title="Piutang Uang Kursus" sub={`Per ${d ? dmy(d.as_of) : "…"}. Mutasi dicocokkan dulu sebelum menagih; keluarga dengan transfer menunggu konfirmasi tidak ditagih.`}>
        <select value={outlet} onChange={(e) => setOutlet(e.target.value)} style={{ width: 200 }}>
          <option value="">Semua outlet</option>{["Atmodirono", "Puri Anjasmoro", "BSB", "Banyumanik", "Kedungmundu"].map((o) => <option key={o}>{o}</option>)}</select>
      </PageHead>
      <Err e={act.error || ag.error} />
      {d && (
        <div className="card scroll">
          <h2>Umur piutang per outlet</h2>
          <table><thead><tr><th>Outlet</th>{d.buckets.map((b: string) => <th key={b} className="num">{b}</th>)}</tr></thead>
            <tbody>{outlets.map((o) => <tr key={o}><td>{o}</td>{d.buckets.map((b: string) => <td key={b} className="num">{d.by_outlet[o][b] ? rp(d.by_outlet[o][b]) : "–"}</td>)}</tr>)}</tbody></table>
        </div>)}
      {draft && <div className="card"><div className="spread"><h2>Draf follow-up {draft.inv}</h2><div className="row">
        <button className="btn-sm" onClick={() => navigator.clipboard.writeText(draft.text)}>Salin</button><button className="btn-sm" onClick={() => setDraft(null)}>Tutup</button></div></div>
        <pre>{draft.text}</pre><p className="small muted">Draf tidak dikirim otomatis. Kirim lewat WhatsApp resmi outlet, lalu catat hasilnya.</p></div>}
      <div className="card scroll">
        <table>
          <thead><tr><th>Tagihan</th><th>Siswa</th><th className="num">Sisa</th><th>Umur</th><th>Status</th><th>Follow-up</th><th></th></tr></thead>
          <tbody>{d?.rows.map((r: any) => (
            <tr key={r.invoice_no}>
              <td className="mono">{r.invoice_no}<div className="small muted">{r.period}</div></td>
              <td>{r.student}<div className="small muted">{r.outlet} · ortu {r.parent ?? "–"}</div></td>
              <td className="num">{rp(r.outstanding)}{r.pending_bank_match > 0 && <div className="small muted">transfer menunggu {rp(r.pending_bank_match)}</div>}</td>
              <td>{r.bucket}{r.days_late > 0 && <div className="small muted">{r.days_late} hari</div>}</td>
              <td><Badge v={r.status} />{r.do_not_chase && <div><Badge v="JANGAN DITAGIH DULU" tone="blue" /></div>}</td>
              <td className="small">{r.followups?.slice(-2).map((f: any, i: number) => <div key={i}>{dmy(f.at)} {f.result}{f.promise_date && ` → janji ${dmy(f.promise_date)}`}</div>)}</td>
              <td><div className="row"><button className="btn-sm" onClick={() => makeDraft(r.invoice_no)}>Draf pesan</button><button className="btn-sm" onClick={() => record(r.invoice_no)}>Catat hasil</button></div></td>
            </tr>))}</tbody>
        </table>
      </div>
    </>
  );
}
