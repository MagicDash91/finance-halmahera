import type { Metadata } from "next";
import Link from "next/link";
import UserSwitcher from "@/components/UserSwitcher";
import "./globals.css";

export const metadata: Metadata = {
  title: "HMS Finance Agent",
  description: "Asisten kerja & checker untuk staf Finance Halmahera Music",
};

const NAV: [string, [string, string][]][] = [
  ["Harian", [["/", "Ringkasan"], ["/assistant", "Asisten AI"], ["/exceptions", "Exception Queue"]]],
  ["Penerimaan", [["/bank", "Mutasi & Matching"], ["/receivables", "Piutang Siswa"]]],
  ["Pengeluaran", [["/expenses", "Pengajuan & Jadwal Bayar"], ["/approvals", "Eskalasi Agent CEO"]]],
  ["Pemeriksaan", [["/honor", "Honor, Royalti & LMS"], ["/master", "Master Tarif & Promo"]]],
  ["Audit", [["/activity", "Activity Log & Knowledge"]]],
];

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    // suppressHydrationWarning: browser extensions (e.g. Grammarly) inject attributes into <html>/<body>
    // before React hydrates. This only silences attribute mismatches on these two tags, not their children.
    <html lang="id" suppressHydrationWarning>
      <body suppressHydrationWarning>
        <aside className="side">
          <Link href="/" className="brand"><span className="mark">H</span><span>HMS Finance<small>Agent · v0.1</small></span></Link>
          {NAV.map(([group, links]) => (
            <nav key={group}>
              <div className="nav-group">{group}</div>
              {links.map(([href, label]) => <Link key={href} href={href}>{label}</Link>)}
            </nav>
          ))}
          <p className="side-note">Agent memeriksa &amp; mengusulkan. Persetujuan, pembayaran, dan status LUNAS tetap diputuskan manusia.</p>
        </aside>
        <div className="shell">
          <header className="topbar"><span className="muted small">Halmahera Music · Semarang</span><UserSwitcher /></header>
          <main className="container">{children}</main>
        </div>
      </body>
    </html>
  );
}
