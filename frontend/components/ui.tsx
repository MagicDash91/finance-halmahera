"use client";
import { useCallback, useEffect, useState } from "react";
import { api } from "@/lib/api";

/** Load JSON from the API with loading/error state and a reload function. */
export function useApi<T = any>(path: string | null, deps: unknown[] = []) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const reload = useCallback(async () => {
    if (!path) return;
    setLoading(true);
    try { setData(await api<T>(path)); setError(null); } catch (e: any) { setError(e.message); } finally { setLoading(false); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, ...deps]);
  useEffect(() => { reload(); }, [reload]);
  return { data, error, loading, reload, setData };
}

/** Run an action, surface its error, then refresh. */
export function useAction(after?: () => void) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true); setError(null);
    try { const r = await fn(); after?.(); return r; } catch (e: any) { setError(e.message); } finally { setBusy(false); }
  };
  return { busy, error, run, setError };
}

const TONE: Record<string, string> = {
  LUNAS: "green", MATCHED: "green", CONFIRMED: "green", SESUAI: "green", APPROVED: "green", DISETUJUI: "green",
  TERVERIFIKASI: "green", VALIDATED: "green", SYNCED: "green", DONE: "green", RESOLVED: "green", ok: "green",
  DIBAYAR: "blue", DIJADWALKAN: "blue", PROPOSED: "blue", DIPERIKSA: "blue", EXACT: "blue", MULTI_INVOICE: "blue",
  SEBAGIAN: "amber", PARTIAL: "amber", DIAJUKAN: "gray", DRAFT: "gray", PENDING: "amber", MENUNGGU_CEO: "amber",
  UNMATCHED: "gray", BELUM_BAYAR: "amber", medium: "amber", low: "gray", info: "gray",
  EXCEPTION: "red", DITOLAK: "red", REJECTED: "red", SELISIH: "red", FAILED: "red", high: "red", denied: "red",
  OPEN: "red", DISMISSED: "gray", CANCELLED: "gray",
};
export const Badge = ({ v, tone }: { v: string | null | undefined; tone?: string }) =>
  v ? <span className={`badge b-${tone ?? TONE[v] ?? "gray"}`}>{v.replaceAll("_", " ")}</span> : null;

export const Err = ({ e }: { e: string | null | undefined }) => (e ? <div className="error">{e}</div> : null);

export function Stat({ k, v, href, tone }: { k: string; v: number | string; href?: string; tone?: string }) {
  const inner = (<><div className={`v ${tone ?? ""}`}>{v}</div><div className="k">{k}</div></>);
  return href ? <a className="stat" href={href}>{inner}</a> : <div className="stat">{inner}</div>;
}

export function PageHead({ title, sub, children }: { title: string; sub?: string; children?: React.ReactNode }) {
  return (
    <div className="page-head">
      <div><h1>{title}</h1>{sub && <p className="muted">{sub}</p>}</div>
      <div className="row">{children}</div>
    </div>
  );
}

export const Empty = ({ text }: { text: string }) => <p className="muted empty">{text}</p>;
