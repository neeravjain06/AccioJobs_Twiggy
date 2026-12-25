"use client";
import { useEffect, useState } from "react";
import { Problem, PublicNav } from "@/components/ui";
import { api, sentence } from "@/lib/api";

type Attempt = { title: string; expected: string; blocked: boolean; steps: { who: string; tool: string; arguments: object; code: string; message: string; result: object }[] };

export default function Break() {
  const [attacks, setAttacks] = useState<Record<string, string>>({}), [result, setResult] = useState<Attempt | null>(null), [busy, setBusy] = useState(""), [error, setError] = useState("");
  useEffect(() => { api<Record<string, string>>("/break").then(setAttacks).catch((e) => setError(e.message)); }, []);
  async function run(id: string) {
    setBusy(id); setError(""); setResult(null);
    try { setResult(await api<Attempt>(`/break/${id}`, "POST")); } catch (e) { setError((e as Error).message); }
    setBusy("");
  }
  return (
    <><PublicNav />
      <main className="page">
        <header><h1>Try to break it</h1><p>Each button attacks the live ordering tools directly, with no AI in between, using a throwaway account. You see the real request and the real answer.</p></header>
        <div className="attack-list">{Object.entries(attacks).map(([id, title]) => <button key={id} className="second" disabled={!!busy} onClick={() => run(id)}>{title}{busy === id && "…"}</button>)}</div>
        <Problem>{error}</Problem>
        <div aria-live="polite" className="stack">
          {result && <><h2>{result.blocked ? "Blocked" : "It got through"}: {sentence(result.steps.at(-1)!.code).toLowerCase()}</h2>
            {result.steps.map((s, i) => (
              <section key={i} className="block"><header><h3>{s.tool}</h3><small>{s.who === "you" ? "" : `as ${s.who}, `}{s.code}</small></header>
                <p>{s.message}</p><details className="trace"><summary>Request and response</summary><pre>{JSON.stringify({ request: s.arguments, response: s.result }, null, 2)}</pre></details></section>
            ))}</>}
        </div>
      </main></>
  );
}
