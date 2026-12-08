"use client";
import { useEffect, useState } from "react";
import { api, getUser, setUser } from "@/lib/api";

type U = { username: string; name: string; role: string };

/** Demo identity switcher: shows how RBAC changes what each role can see and do. */
export default function UserSwitcher() {
  const [users, setUsers] = useState<U[]>([]);
  const [current, setCurrent] = useState("");
  const [err, setErr] = useState(false);
  useEffect(() => {
    setCurrent(getUser());
    api<U[]>("/api/users").then(setUsers).catch(() => setErr(true));
  }, []);
  if (err) return <span className="badge b-red">API offline (:8010)</span>;
  return (
    <label className="switcher">
      <span>Masuk sebagai</span>
      <select value={current} onChange={(e) => { setUser(e.target.value); location.reload(); }}>
        {users.map((u) => <option key={u.username} value={u.username}>{u.name} · {u.role}</option>)}
      </select>
    </label>
  );
}
