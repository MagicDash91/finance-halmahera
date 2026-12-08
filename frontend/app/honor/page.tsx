"use client";
import { useState } from "react";
import { Badge, Err, PageHead, useAction, useApi } from "@/components/ui";
import { post, rp } from "@/lib/api";

export default function Honor() {
  const [period, setPeriod] = useState("2026-11");
  const claims = useApi(`/api/honor/claims?period=${period}`, [period]);
  const act = useAction(claims.reload);
  const [fee, setFee] = useState({ kind: "royalti", period: "2026-11", billed_amount: "3250000", quantity: "125" });
  const [feeRes, setFeeRes] = useState<any>(null);

  return (
    <>
      <PageHead title="Audit Honor Guru, Royalti & LMS" sub="Dicek terhadap grade, program/level, jenis kelas, jumlah siswa, masa kerja, guru pengganti, dan tabel tarif yang berlaku pada periode. Tanpa menghitung keuntungan HMS.">
        <input type="month" value={period} onChange={(e) => setPeriod(e.target.value)} style={{ width: 160 }} />
        <button className="btn-primary" disabled={act.busy} onClick={() => act.run(() => post(`/api/honor/audit?period=${period}`))}>Audit ulang periode</button>
      </PageHead>
      <Err e={act.error} />
      <div className="card scroll">
        <table>
          <thead><tr><th>Guru</th><th>Kelas</th><th className="num">Siswa × sesi</th><th className="num">Diajukan</th><th className="num">Seharusnya</th><th>Status</th><th>Catatan pemeriksaan</th></tr></thead>
          <tbody>{claims.data?.map((c: any) => (
            <tr key={c.id}>
              <td>{c.teacher}<div className="small muted">grade {c.grade}{c.check_result?.years_of_service !== undefined && ` · ${c.check_result.years_of_service} th (bonus ${c.check_result.seniority_bonus_pct}%)`}</div></td>
              <td className="mono">{c.class_code}<div className="small muted">{c.program} · {c.class_type}</div></td>
              <td className="num">{c.students} × {c.sessions}</td>
              <td className="num">{rp(c.claimed_amount)}</td>
              <td className="num">{c.check_result?.expected !== undefined ? rp(c.check_result.expected) : "–"}<div className="small muted">{c.check_result?.tariff_version && `tabel ${c.check_result.tariff_version}`}</div></td>
              <td><Badge v={c.status} /></td>
              <td className="small">{c.check_result?.issues?.map((i: string, k: number) => <div key={k}>• {i}</div>)}</td>
            </tr>))}</tbody>
        </table>
      </div>
      <div className="card">
        <h2>Cek tagihan Royalti / LMS / Biaya fasilitas</h2>
        <div className="form-grid">
          <div><label>Jenis</label><select value={fee.kind} onChange={(e) => setFee({ ...fee, kind: e.target.value })}>{["royalti", "lms", "lms_honor", "fasilitas"].map((k) => <option key={k}>{k}</option>)}</select></div>
          <div><label>Periode</label><input type="month" value={fee.period} onChange={(e) => setFee({ ...fee, period: e.target.value })} /></div>
          <div><label>Nominal ditagih</label><input value={fee.billed_amount} onChange={(e) => setFee({ ...fee, billed_amount: e.target.value })} /></div>
          <div><label>Dasar (jumlah siswa)</label><input value={fee.quantity} onChange={(e) => setFee({ ...fee, quantity: e.target.value })} /></div>
        </div>
        <button style={{ marginTop: 8 }} onClick={() => act.run(async () => setFeeRes(await post("/api/fees/check", { ...fee, billed_amount: Number(fee.billed_amount), quantity: Number(fee.quantity) })))}>Periksa</button>
        {feeRes && <div className={feeRes.ok ? "ok" : feeRes.ok === false ? "error" : "notice"}>{feeRes.message} {feeRes.tariff_version && `(tarif ${feeRes.tariff_version}, ${feeRes.basis})`}</div>}
        <p className="small muted">Tarif contoh hanya placeholder sampai pemilik mengunggah dokumen resmi (royalti Agustus 2022, LMS, biaya fasilitas dealer).</p>
      </div>
    </>
  );
}
