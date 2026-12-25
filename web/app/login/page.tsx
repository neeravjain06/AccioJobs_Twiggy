"use client";
import Link from "next/link";
import { useState } from "react";
import { Problem, PublicNav } from "@/components/ui";
import { api } from "@/lib/api";

export default function Login() {
  const [email, setEmail] = useState(""), [password, setPassword] = useState(""), [error, setError] = useState(""), [busy, setBusy] = useState(false);
  async function submit(e: React.FormEvent) {
    e.preventDefault(); setBusy(true);
    try { await api("/auth/login", "POST", { email, password }); window.location.assign("/"); }
    catch (x) { setError((x as Error).message); setBusy(false); }
  }
  return (
    <><PublicNav />
      <main className="page" style={{ maxWidth: "26rem" }}>
        <h1>Log in</h1>
        <form onSubmit={submit}>
          <label className="field">Email<input type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} /></label>
          <label className="field">Password<input type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} /></label>
          <Problem>{error}</Problem>
          <button disabled={busy}>Log in</button>
        </form>
        <p>New here? <Link href="/signup">Sign up</Link></p>
      </main></>
  );
}
