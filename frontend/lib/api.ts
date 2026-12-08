/** Finance service client. Identity = X-User header from the demo user switcher (replace with SSO later). */
export const API_URL = process.env.NEXT_PUBLIC_FINANCE_API_URL ?? "http://localhost:8010";
const USER_KEY = "hms-finance-user";

export const getUser = () => (typeof window === "undefined" ? "" : localStorage.getItem(USER_KEY) ?? "dewi");
export const setUser = (u: string) => localStorage.setItem(USER_KEY, u);

export async function api<T = any>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers);
  headers.set("X-User", getUser());
  const res = await fetch(`${API_URL}${path}`, { cache: "no-store", ...init, headers });
  if (!res.ok) {
    let msg = res.statusText;
    try { const b = await res.json(); msg = typeof b.detail === "string" ? b.detail : JSON.stringify(b.detail ?? b); } catch {}
    throw new Error(`${res.status}: ${msg}`);
  }
  return res.json();
}

export const post = <T = any>(path: string, data?: unknown) =>
  api<T>(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data ?? {}) });
export const patch = <T = any>(path: string, data: unknown) =>
  api<T>(path, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) });
export const upload = <T = any>(path: string, form: FormData) => api<T>(path, { method: "POST", body: form });

export const rp = (n: number | null | undefined) => "Rp" + Math.round(n ?? 0).toLocaleString("id-ID");
export const dmy = (iso?: string | null) => {
  if (!iso) return "–";
  const [y, m, d] = iso.slice(0, 10).split("-");
  return `${d}/${m}/${y}`;
};
export const dt = (iso?: string | null) => (iso ? `${dmy(iso)} ${iso.slice(11, 16)}` : "–");
