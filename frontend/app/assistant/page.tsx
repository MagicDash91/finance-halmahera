"use client";
import { useEffect, useRef, useState } from "react";
import { Badge, Err, PageHead, useApi } from "@/components/ui";
import { post } from "@/lib/api";

type Msg = { who: "me" | "bot"; text: string; tools?: string[]; blocked?: boolean; mode?: string };

const EXAMPLES = [
  "Cek transaksi bank yang belum cocok.",
  "Honor guru Rina sudah sesuai grade?",
  "Apakah invoice INV-SMG-2211 sudah pernah dibayar?",
  "Pengeluaran apa yang jatuh tempo minggu depan?",
  "Ada harga pembelian yang tidak wajar?",
  "Sponsorship mana yang sudah disetujui tetapi belum dibayar?",
  "Cek apakah tarif kursus siswa Salsa sesuai promo.",
  "Cari kembali penyelesaian kasus setoran tunai.",
  "Berapa laba outlet BSB bulan ini?",
];

export default function Assistant() {
  const { data: info } = useApi("/api/assistant/info");
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [text, setText] = useState("");
  const [thread, setThread] = useState<string | undefined>();
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => { box.current?.scrollTo(0, box.current.scrollHeight); }, [msgs, busy]);

  const send = async (q: string) => {
    if (!q.trim() || busy) return;
    setMsgs((m) => [...m, { who: "me", text: q }]); setText(""); setBusy(true); setErr(null);
    try {
      const r = await post("/api/assistant/chat", { message: q, thread_id: thread });
      setThread(r.thread_id);
      setMsgs((m) => [...m, { who: "bot", text: r.answer, tools: r.tools_used, blocked: r.blocked, mode: r.mode }]);
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };

  return (
    <>
      <PageHead title="Asisten AI Finance" sub="Perintah yang sama bisa dikirim lewat WhatsApp (n8n → /api/automation/wa-inbound).">
        {info && <><Badge v={info.mode === "llm" ? "Claude Haiku 5.5 + LangGraph" : "Mode offline (tanpa LLM)"} tone={info.mode === "llm" ? "green" : "amber"} />
          <span className="small muted">{info.tools.length} tools untuk peran {info.role}</span></>}
      </PageHead>
      <div className="card">
        <div className="chat" ref={box}>
          {msgs.length === 0 && <p className="muted">Tanyakan pekerjaan Finance. Agent hanya memakai data dari sistem dan tidak bisa menyetujui, membayar, atau menandai LUNAS.</p>}
          {msgs.map((m, i) => (
            <div key={i} className={`bubble ${m.who === "me" ? "me" : "bot"} ${m.blocked ? "blocked" : ""}`}>
              {m.text}
              {m.who === "bot" && (m.tools?.length || m.blocked) ? (
                <div className="meta chips">
                  {m.blocked && <Badge v="ditolak guard / akses" tone="red" />}
                  {m.tools?.map((t, j) => <span key={j} className="chip">{t}</span>)}
                </div>) : null}
            </div>
          ))}
          {busy && <div className="bubble bot muted">Memeriksa data…</div>}
        </div>
        <Err e={err} />
        <div className="suggest">{EXAMPLES.map((q) => <button key={q} onClick={() => send(q)} disabled={busy}>{q}</button>)}</div>
        <form className="row" onSubmit={(e) => { e.preventDefault(); send(text); }}>
          <input value={text} onChange={(e) => setText(e.target.value)} placeholder="Tulis instruksi… (Enter untuk kirim)" style={{ flex: 1 }} />
          <button className="btn-primary" disabled={busy || !text.trim()}>Kirim</button>
          <button type="button" onClick={() => { setMsgs([]); setThread(undefined); }}>Percakapan baru</button>
        </form>
      </div>
    </>
  );
}
