"use client";
import { useState } from "react";
import { Badge, Err, PageHead, useAction, useApi } from "@/components/ui";
import { dmy, dt, post } from "@/lib/api";

export default function Master() {
  const tariffs = useApi("/api/tariffs");
  const promos = useApi("/api/promos");
  const me = useApi("/api/me");
  const act = useAction(() => { tariffs.reload(); promos.reload(); });
  const can = (p: string) => me.data?.permissions?.includes(p);
  const [t, setT] = useState({ kind: "kursus", version: "", effective_from: "", source: "", payload: '{\n  "programs": {"JMC": 480000}\n}' });
  const [p, setP] = useState({ code: "", name: "", program: "ALL", discount_type: "pct", value: "10", valid_from: "", valid_to: "" });

  return (
    <>
      <PageHead title="Master Tarif & Promo" sub="Setiap dokumen punya versi, tanggal efektif, sumber, dan status persetujuan. Perhitungan memakai versi yang berlaku pada periode transaksi." />
      <Err e={act.error} />
      <div className="card scroll">
        <h2>Versi tarif</h2>
        <table><thead><tr><th>Jenis</th><th>Versi</th><th>Berlaku</th><th>Sumber</th><th>Status</th><th>Isi</th></tr></thead>
          <tbody>{tariffs.data?.map((v: any) => (
            <tr key={v.id}><td><b>{v.kind}</b></td><td className="mono">{v.version}</td><td>{dmy(v.effective_from)}</td>
              <td className="small">{v.source}<div className="muted">oleh {v.created_by}{v.approved_by && ` · disetujui ${v.approved_by} ${dt(v.approved_at)}`}</div></td>
              <td><Badge v={v.status} /></td>
              <td><details><summary className="small">lihat</summary><pre>{JSON.stringify(v.payload, null, 1)}</pre></details></td></tr>))}</tbody></table>
        {can("tariff.propose") && (
          <details style={{ marginTop: 10 }}><summary><b>+ Usulkan versi tarif baru</b> <span className="small muted">(DRAFT → eskalasi → pemilik menyetujui)</span></summary>
            <div className="form-grid">
              <div><label>Jenis</label><select value={t.kind} onChange={(e) => setT({ ...t, kind: e.target.value })}>{["kursus", "honor", "royalti", "lms", "lms_honor", "fasilitas"].map((k) => <option key={k}>{k}</option>)}</select></div>
              <div><label>Versi</label><input value={t.version} onChange={(e) => setT({ ...t, version: e.target.value })} placeholder="2027-01" /></div>
              <div><label>Berlaku mulai</label><input type="date" value={t.effective_from} onChange={(e) => setT({ ...t, effective_from: e.target.value })} /></div>
              <div><label>Sumber dokumen</label><input value={t.source} onChange={(e) => setT({ ...t, source: e.target.value })} /></div>
              <div className="span4"><label>Isi tarif (JSON)</label><textarea className="mono" value={t.payload} onChange={(e) => setT({ ...t, payload: e.target.value })} /></div>
            </div>
            <button className="btn-primary" style={{ marginTop: 8 }} onClick={() => act.run(() => post("/api/tariffs", { ...t, payload: JSON.parse(t.payload) }))}>Ajukan</button>
          </details>)}
      </div>

      <div className="card scroll">
        <h2>Master Promo</h2>
        <p className="small muted">Marketing mengajukan → Finance memeriksa → Agent CEO → pemilik menyetujui → Finance, Marketing, Sales, Counter mendapat notifikasi. Promo yang belum DISETUJUI tidak dipakai dalam pemeriksaan tagihan.</p>
        <table><thead><tr><th>Kode</th><th>Nama</th><th>Program</th><th>Diskon</th><th>Periode</th><th>Status</th><th></th></tr></thead>
          <tbody>{promos.data?.map((x: any) => (
            <tr key={x.code}><td className="mono">{x.code}</td><td>{x.name}<div className="small muted">oleh {x.submitted_by}</div></td><td>{x.program}</td>
              <td>{x.discount_type === "pct" ? `${x.value}%` : `Rp${x.value.toLocaleString("id-ID")}`}</td><td className="small">{dmy(x.valid_from)} – {dmy(x.valid_to)}</td>
              <td><Badge v={x.status} /></td>
              <td>{x.status === "DIAJUKAN" && can("promo.review") && <div className="row">
                <button className="btn-sm" onClick={() => act.run(() => post(`/api/promos/${x.code}/review`, { ok: true }))}>Lolos periksa → CEO</button>
                <button className="btn-sm btn-danger" onClick={() => act.run(() => post(`/api/promos/${x.code}/review`, { ok: false }))}>Tolak</button></div>}</td></tr>))}</tbody></table>
        {can("promo.submit") && (
          <details style={{ marginTop: 10 }}><summary><b>+ Ajukan promo</b></summary>
            <div className="form-grid">
              <div><label>Kode</label><input value={p.code} onChange={(e) => setP({ ...p, code: e.target.value.toUpperCase() })} /></div>
              <div className="span2"><label>Nama</label><input value={p.name} onChange={(e) => setP({ ...p, name: e.target.value })} /></div>
              <div><label>Program</label><input value={p.program} onChange={(e) => setP({ ...p, program: e.target.value })} /></div>
              <div><label>Tipe</label><select value={p.discount_type} onChange={(e) => setP({ ...p, discount_type: e.target.value })}><option value="pct">persen</option><option value="amount">nominal</option></select></div>
              <div><label>Nilai</label><input value={p.value} onChange={(e) => setP({ ...p, value: e.target.value })} /></div>
              <div><label>Mulai</label><input type="date" value={p.valid_from} onChange={(e) => setP({ ...p, valid_from: e.target.value })} /></div>
              <div><label>Sampai</label><input type="date" value={p.valid_to} onChange={(e) => setP({ ...p, valid_to: e.target.value })} /></div>
            </div>
            <button className="btn-primary" style={{ marginTop: 8 }} onClick={() => act.run(() => post("/api/promos", { ...p, value: Number(p.value) }))}>Ajukan promo</button>
          </details>)}
      </div>
    </>
  );
}
