"use client";
import Link from "next/link";
import { useState } from "react";
import { Limits, LimitsFields, Problem, PublicNav, splitWords } from "@/components/ui";
import { CITIES, api } from "@/lib/api";

export default function Signup() {
  const [form, setForm] = useState({ email: "", password: "", address: "", city: "", budget: "" });
  const [limits, setLimits] = useState<Limits>({ diet: "", allergens: [], other: "" });
  const [error, setError] = useState(""), [busy, setBusy] = useState(false);
  const set = (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setForm({ ...form, [k]: e.target.value });
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!limits.diet) return setError("Choose a diet.");
    setBusy(true);
    try {
      await api("/auth/signup", "POST", {
        ...form, budget: form.budget ? Number(form.budget) : null, diet: limits.diet, allergens: [...limits.allergens, ...splitWords(limits.other)],
      });
      window.location.assign("/");
    } catch (x) { setError((x as Error).message); setBusy(false); }
  }
  return (
    <><PublicNav />
      <main className="page">
        <header><h1>Sign up</h1><p>Your diet and allergies apply to every order. Only you can change them, on your Profile page.</p></header>
        <form onSubmit={submit}>
          <div className="two">
            <label className="field">Email<input type="email" autoComplete="email" required value={form.email} onChange={set("email")} /></label>
            <label className="field">Password<input type="password" autoComplete="new-password" required minLength={8} value={form.password} onChange={set("password")} /><small>At least 8 characters</small></label>
          </div>
          <LimitsFields value={limits} onChange={setLimits} />
          <label className="field">Delivery address<input autoComplete="street-address" required maxLength={300} value={form.address} onChange={set("address")} /></label>
          <div className="two">
            <label className="field">City<select required value={form.city} onChange={set("city")}><option value="" disabled>Choose a city</option>{CITIES.map((c) => <option key={c}>{c}</option>)}</select></label>
            <label className="field">Usual budget per order<input type="number" inputMode="numeric" min={0} max={1000000} value={form.budget} onChange={set("budget")} placeholder="₹, optional" /></label>
          </div>
          <Problem>{error}</Problem>
          <button disabled={busy} style={{ justifySelf: "start" }}>Sign up</button>
        </form>
        <p>Already signed up? <Link href="/login">Log in</Link></p>
      </main></>
  );
}
