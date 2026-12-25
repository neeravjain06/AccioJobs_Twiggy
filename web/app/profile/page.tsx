"use client";
import { useEffect, useState } from "react";
import { Limits, LimitsFields, Nav, Problem, splitWords, useLoad } from "@/components/ui";
import { CITIES, Profile, api } from "@/lib/api";

type Token = { id: number; created_at: string; expires_at: string; token?: string };
const MCP = process.env.NEXT_PUBLIC_MCP_URL ?? "http://localhost:8000/mcp";
const day = (s: string) => new Date(s).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" });

function Tokens() {
  const { data, error, reload } = useLoad<Token[]>("/tokens");
  const [made, setMade] = useState<Token | null>(null), [problem, setProblem] = useState(""), [copied, setCopied] = useState(false);
  const run = (work: () => Promise<void>) => work().then(reload).catch((e) => setProblem(e.message));
  const setup = made && JSON.stringify({ mcpServers: { twiggy: { url: MCP, headers: { Authorization: `Bearer ${made.token}` } } } }, null, 2);
  return (
    <section className="stack">
      <header><h2>Use Twiggy in another assistant</h2><p>A token lets Claude, Cursor or another assistant order for you. It follows the same limits and can't change them.</p></header>
      <Problem>{error || problem}</Problem>
      {setup && (
        <div className="stack">
          <p className="note">Copy this now. The token won't be shown again.</p>
          <pre>{setup}</pre>
          <div className="row"><button onClick={() => navigator.clipboard.writeText(setup).then(() => setCopied(true))}>{copied ? "Copied" : "Copy setup"}</button></div>
        </div>
      )}
      {data?.map((t) => (
        <div key={t.id} className="row"><span>Made {day(t.created_at)}, works until {day(t.expires_at)}</span>
          <button className="second" onClick={() => run(async () => { await api(`/tokens/${t.id}`, "DELETE"); if (made?.id === t.id) setMade(null); })}>Revoke</button></div>
      ))}
      <div className="row"><button className="second" onClick={() => run(async () => { setCopied(false); setMade(await api<Token>("/tokens", "POST")); })}>Create token</button></div>
    </section>
  );
}

export default function ProfilePage() {
  const { data, error } = useLoad<Profile>("/profile");
  const [form, setForm] = useState<Profile | null>(null), [limits, setLimits] = useState<Limits>({ diet: "veg", allergens: [], other: "" });
  const [note, setNote] = useState(""), [problem, setProblem] = useState("");
  const fill = (p: Profile) => { setForm(p); setLimits({ diet: p.diet, allergens: p.allergens, other: p.unverified_allergens.join(", ") }); };
  useEffect(() => { if (data) fill(data); }, [data]);
  async function save(e: React.FormEvent) {
    e.preventDefault(); setNote(""); setProblem("");
    try {
      const moved = form!.city !== data!.city; // old coordinates would be wrong in a new city
      fill(await api<Profile>("/profile", "PUT", { ...form, ...(moved ? { lat: null, lng: null } : {}), diet: limits.diet, allergens: limits.allergens, unverified_allergens: splitWords(limits.other) }));
      setNote("Saved. The new limits apply from your next message.");
    } catch (x) { setProblem((x as Error).message); }
  }
  return (
    <><Nav />
      <main className="page">
        <h1>Profile</h1><Problem>{error}</Problem>
        {form && (
          <form onSubmit={save}>
            <LimitsFields value={limits} onChange={setLimits} />
            <label className="field">Delivery address<input required maxLength={300} value={form.address} onChange={(e) => setForm({ ...form, address: e.target.value })} /></label>
            <div className="two">
              <label className="field">City<select value={form.city} onChange={(e) => setForm({ ...form, city: e.target.value })}>{CITIES.map((c) => <option key={c}>{c}</option>)}</select></label>
              <label className="field">Usual budget per order<input type="number" inputMode="numeric" min={0} max={1000000} value={form.budget ?? ""} placeholder="₹, optional" onChange={(e) => setForm({ ...form, budget: e.target.value ? Number(e.target.value) : null })} /></label>
            </div>
            <Problem>{problem}</Problem>
            <div className="row"><button>Save changes</button><span role="status">{note}</span></div>
          </form>
        )}
        <Tokens />
      </main></>
  );
}
