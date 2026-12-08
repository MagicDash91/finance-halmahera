"use client";
import { Fragment, useState } from "react";
import { Badge, Empty, Err, PageHead, useAction, useApi } from "@/components/ui";
import { API_URL, api, dmy, patch, post, rp } from "@/lib/api";

const CATS = ["operasional", "vendor", "reimbursement", "sponsorship", "event", "royalti", "lms", "fasilitas"];
const FLOW = ["DIAJUKAN", "DIPERIKSA", "DISETUJUI", "DIJADWALKAN", "DIBAYAR", "TERVERIFIKASI"];
const blank = { category: "vendor", title: "", vendor_name: "", vendor_bank_account: "", invoice_no: "", item_name: "", spec: "", qty: "1",
  unit_price: "", amount: "", invoice_date: "", due_date: "", outlet: "", documents: "", purpose: "" };

export default function Expenses() {
  const [status, setStatus] = useState("");
  const list = useApi(`/api/expenses${status ? `?status=${status}` : ""}`, [status]);
  const cal = useApi("/api/calendar/events");
  const act = useAction(() => { list.reload(); cal.reload(); });
  const [form, setForm] = useState<any>(blank);
  const [open, setOpen] = useState<string | null>(null);
  const set = (k: string) => (e: any) => setForm({ ...form, [k]: e.target.value });

  const submit = () => act.run(async () => {
    const body: any = { ...form, qty: Number(form.qty || 1), unit_price: form.unit_price ? Number(form.unit_price) : null,
      amount: form.amount ? Number(form.amount) : null, documents: form.documents.split(",").map((s: string) => s.trim()).filter(Boolean) };
    Object.keys(body).forEach((k) => body[k] === "" && (body[k] = null));
    const r = await post("/api/expenses", body);
    setForm(blank); setOpen(r.ref_id);
  });

  const move = async (e: any, to: string) => {
    const extra: any = {};
    if (to === "DIJADWALKAN") { const d = prompt("Tanggal jadwal bayar (YYYY-MM-DD)", e.due_date ?? ""); if (!d) return; extra.scheduled_date = d; }
    if (to === "DIBAYAR") {
      const p = prompt("Nomor referensi / nama file bukti transfer (wajib). Pembayaran dilakukan manusia di internet banking, bukan oleh agent."); if (!p) return;
      extra.payment_proof = p; extra.paid_at = prompt("Tanggal bayar (YYYY-MM-DD)", new Date().toISOString().slice(0, 10)) ?? undefined;
    }
    if (to === "TERVERIFIKASI") {
      const c = await api(`/api/expenses/${e.ref_id}/verify-candidates`);
      if (!c.length) { alert("Belum ada mutasi keluar (DB) dengan nominal sama. Upload mutasi rekening operasional dulu."); return; }
      const pick = prompt("Pilih ID mutasi keluar:\n" + c.map((t: any) => `#${t.id} ${t.date} ${rp(t.amount)} ${t.description}`).join("\n"), String(c[0].id));
      if (!pick) return; extra.bank_txn_id = Number(pick);
    }
    if (to === "DITOLAK") { const n = prompt("Alasan ditolak?"); if (!n) return; extra.note = n; }
    act.run(() => post(`/api/expenses/${e.ref_id}/transition`, { to, ...extra }));
  };

  return (
    <>
      <PageHead title="Pengajuan Pengeluaran, Sponsorship & Jadwal Bayar" sub="DIAJUKAN → DIPERIKSA → DISETUJUI → DIJADWALKAN → DIBAYAR → TERVERIFIKASI. Tanggal setuju dan tanggal bayar tercatat terpisah.">
        <select value={status} onChange={(e) => setStatus(e.target.value)} style={{ width: 200 }}>
          <option value="">Semua status</option>{[...FLOW, "MENUNGGU_CEO", "DITOLAK"].map((s) => <option key={s}>{s}</option>)}
        </select>
      </PageHead>
      <Err e={act.error} />

      <details className="card">
        <summary><b>+ Ajukan pengeluaran / sponsorship / invoice vendor</b> <span className="small muted">(agent langsung memeriksa kelengkapan, duplikat, harga, anggaran)</span></summary>
        <div className="form-grid">
          <div><label>Kategori</label><select value={form.category} onChange={set("category")}>{CATS.map((c) => <option key={c}>{c}</option>)}</select></div>
          <div className="span2"><label>Judul</label><input value={form.title} onChange={set("title")} /></div>
          <div><label>Outlet</label><input value={form.outlet} onChange={set("outlet")} placeholder="Atmodirono / BSB / …" /></div>
          <div><label>Vendor / penerima</label><input value={form.vendor_name} onChange={set("vendor_name")} /></div>
          <div><label>Rekening vendor</label><input value={form.vendor_bank_account} onChange={set("vendor_bank_account")} placeholder="isi jika ada perubahan" /></div>
          <div><label>No. invoice</label><input value={form.invoice_no} onChange={set("invoice_no")} /></div>
          <div><label>Tgl invoice</label><input type="date" value={form.invoice_date} onChange={set("invoice_date")} /></div>
          <div><label>Barang / jasa</label><input value={form.item_name} onChange={set("item_name")} /></div>
          <div><label>Spesifikasi</label><input value={form.spec} onChange={set("spec")} /></div>
          <div><label>Qty × harga satuan</label><div className="row"><input style={{ width: 60 }} value={form.qty} onChange={set("qty")} /><input style={{ flex: 1 }} value={form.unit_price} onChange={set("unit_price")} placeholder="Rp" /></div></div>
          <div><label>atau Total (Rp)</label><input value={form.amount} onChange={set("amount")} /></div>
          <div><label>Jatuh tempo</label><input type="date" value={form.due_date} onChange={set("due_date")} /></div>
          <div className="span2"><label>Dokumen terlampir (pisahkan koma)</label><input value={form.documents} onChange={set("documents")} placeholder="invoice INV-123.pdf, nota.jpg, proposal.pdf" /></div>
          <div className="span2"><label>Tujuan (sponsorship/event)</label><input value={form.purpose} onChange={set("purpose")} /></div>
        </div>
        <button className="btn-primary" style={{ marginTop: 12 }} disabled={act.busy || !form.title} onClick={submit}>Ajukan & periksa</button>
      </details>

      <div className="card scroll">
        <table>
          <thead><tr><th>Ref</th><th>Pengeluaran</th><th className="num">Nominal</th><th>Jatuh tempo / jadwal</th><th>Status</th><th>Temuan agent</th><th>Aksi</th></tr></thead>
          <tbody>{list.data?.map((e: any) => (
            <Fragment key={e.ref_id}>
              <tr>
                <td><a className="mono" href="#" onClick={(ev) => { ev.preventDefault(); setOpen(open === e.ref_id ? null : e.ref_id); }}>{e.ref_id}</a></td>
                <td>{e.title}<div className="small muted">{e.category} · {e.vendor ?? "–"}{e.invoice_no ? ` · ${e.invoice_no}` : ""}</div></td>
                <td className="num">{rp(e.amount)}</td>
                <td className="small">{dmy(e.due_date)}{e.scheduled_date && <div>bayar {dmy(e.scheduled_date)}</div>}{e.paid_at && <div>dibayar {dmy(e.paid_at)}</div>}</td>
                <td><Badge v={e.status} /></td>
                <td className="small">{e.check_result?.findings?.filter((f: any) => f.severity !== "info").map((f: any, i: number) => <div key={i}><Badge v={f.code} tone={f.severity === "high" ? "red" : f.severity === "medium" ? "amber" : "gray"} /></div>)}</td>
                <td><div className="row">{e.next.map((to: string) => <button key={to} className={`btn-sm ${to === "DITOLAK" ? "btn-danger" : ""}`} disabled={act.busy} onClick={() => move(e, to)}>{to === "DITOLAK" ? "Tolak" : `→ ${to}`}</button>)}</div></td>
              </tr>
              {open === e.ref_id && (
                <tr><td colSpan={7} style={{ background: "#fafbf9" }}>
                  <div className="grid2">
                    <div>
                      <h3>Hasil pemeriksaan ({e.check_result?.summary})</h3>
                      {e.check_result?.findings?.length === 0 && <p className="ok">Tidak ada temuan.</p>}
                      {e.check_result?.findings?.map((f: any, i: number) => <div key={i} className={`finding ${f.severity}`}><b>{f.code}</b> — {f.message}
                        {f.cheapest && <div className="small muted">Harga termurah tercatat: {rp(f.cheapest.price)} ({f.cheapest.vendor}, {dmy(f.cheapest.date)})</div>}</div>)}
                      <button className="btn-sm" style={{ marginTop: 6 }} onClick={() => act.run(() => post(`/api/expenses/${e.ref_id}/check`))}>Periksa ulang</button>
                    </div>
                    <div className="small">
                      <h3>Detail</h3>
                      <div>Diajukan: {e.submitted_by} · PIC {e.pic ?? "–"}</div>
                      <div>Disetujui: {e.approved_by ?? "–"} {e.approved_at && `(${dmy(e.approved_at)})`}</div>
                      <div>Dibayar: {e.paid_by ?? "–"} {e.payment_proof && `· bukti: ${e.payment_proof}`}</div>
                      <div>Dokumen: {e.documents?.join(", ") || "–"}</div>
                      {e.purpose && <div>Tujuan: {e.purpose}</div>}
                      {["DISETUJUI", "DIJADWALKAN"].includes(e.status) && <button className="btn-sm" style={{ marginTop: 6 }} onClick={() => { const d = prompt("Ubah jatuh tempo (YYYY-MM-DD)", e.due_date ?? ""); if (d) act.run(() => patch(`/api/expenses/${e.ref_id}/dates`, { due_date: d })); }}>Ubah jatuh tempo (Calendar ikut diperbarui)</button>}
                    </div>
                  </div>
                </td></tr>)}
            </Fragment>))}</tbody>
        </table>
        {list.data?.length === 0 && <Empty text="Belum ada pengajuan." />}
      </div>

      <div className="card">
        <div className="spread"><h2>Google Calendar Finance HMS</h2>
          <div className="row"><button className="btn-sm" onClick={() => act.run(() => post("/api/calendar/sync"))}>Sinkronkan sekarang</button>
            <a className="btn btn-sm" href={`${API_URL}/api/calendar/finance.ics?key=change-me`} target="_blank">Feed .ics</a></div></div>
        <p className="small muted">Satu event per ID transaksi (tidak pernah ganda). Pengingat H-7, H-3, H-1. Calendar hanya pengingat, bukan bukti pembayaran.</p>
        <table><tbody>{cal.data?.map((c: any) => (
          <tr key={c.ref_id}><td>{dmy(c.date)}</td><td>{c.title}</td><td className="small">H-{c.reminders.join(", H-") || "–"}</td><td><Badge v={c.status} /></td><td className="small muted">{c.provider}</td></tr>))}</tbody></table>
      </div>
    </>
  );
}
