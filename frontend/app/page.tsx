"use client";
import { Badge, Empty, Err, PageHead, Stat, useApi } from "@/components/ui";
import { dmy, rp } from "@/lib/api";

export default function Dashboard() {
  const { data: d, error } = useApi("/api/dashboard");
  const { data: me } = useApi("/api/me");
  const { data: pay } = useApi("/api/payables/upcoming?days=14");
  const { data: exc } = useApi("/api/exceptions?status=OPEN");
  return (
    <>
      <PageHead title={`Selamat datang${me ? ", " + me.name : ""}`} sub="Pekerjaan Finance hari ini, diurutkan dari yang perlu tindakan." />
      <Err e={error} />
      {d && (
        <div className="grid4">
          <Stat k="Exception terbuka" v={d.exceptions_open} href="/exceptions" tone={d.exceptions_open ? "red" : ""} />
          <Stat k="Usulan matching menunggu konfirmasi" v={d.proposals_waiting} href="/bank" tone={d.proposals_waiting ? "amber" : ""} />
          <Stat k="Mutasi masuk belum cocok" v={d.unmatched_credits} href="/bank" />
          <Stat k="Eskalasi menunggu pemilik" v={d.escalations_pending} href="/approvals" tone={d.escalations_pending ? "amber" : ""} />
          <Stat k="Pengajuan perlu diperiksa" v={d.expenses_waiting_check} href="/expenses" />
          <Stat k="Pembayaran terlambat" v={d.payables_overdue} href="/expenses" tone={d.payables_overdue ? "red" : ""} />
          <Stat k="Jatuh tempo 7 hari" v={d.payables_due_7d} href="/expenses" />
          <Stat k="Integrasi gagal (retry)" v={d.integration_failed} tone={d.integration_failed ? "red" : ""} />
        </div>
      )}
      <div className="grid2">
        <div className="card">
          <h2>Jadwal pembayaran 14 hari</h2>
          {pay && [...pay.overdue, ...pay.upcoming].length === 0 && <Empty text="Tidak ada pembayaran terjadwal." />}
          <table><tbody>
            {pay && [...pay.overdue, ...pay.upcoming].map((e: any) => (
              <tr key={e.ref_id}>
                <td><a href="/expenses" className="mono">{e.ref_id}</a><div className="small muted">{e.title}</div></td>
                <td className="num">{rp(e.amount)}</td>
                <td>{dmy(e.scheduled_date ?? e.due_date)}{pay.overdue.includes(e) && <> <Badge v="TERLAMBAT" tone="red" /></>}</td>
                <td><Badge v={e.status} /></td>
              </tr>
            ))}
          </tbody></table>
        </div>
        <div className="card">
          <h2>Exception terbaru</h2>
          {exc?.length === 0 && <Empty text="Antrian bersih." />}
          {exc?.slice(0, 8).map((e: any) => (
            <div key={e.id} className={`finding ${e.severity}`}>
              <Badge v={e.kind} tone={e.severity === "high" ? "red" : "amber"} /> {e.message}
            </div>
          ))}
        </div>
      </div>
    </>
  );
}
