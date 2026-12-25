"use client";
import { Nav, Problem, useLoad } from "@/components/ui";
import { sentence } from "@/lib/api";

type Call = { at: string; source: string; tool: string; arguments: Record<string, unknown>; code: string; latency_ms: number };

export default function Activity() {
  const { data, error } = useLoad<{ calls: Call[] }>("/activity");
  return (
    <><Nav />
      <main className="page" style={{ maxWidth: "64rem" }}>
        <header><h1>Activity</h1><p>Everything Genie or another assistant did with your account. Confirmation IDs are hidden. To see the checks under attack, <a href="/break">try to break it</a>.</p></header>
        <Problem>{error}</Problem>
        {data && (data.calls.length === 0 ? <p>Nothing yet.</p> : (
          <div className="scroll"><table>
            <thead><tr><th>Time</th><th>Who</th><th>Tool</th><th>Asked for</th><th>Result</th><th>Took</th></tr></thead>
            <tbody>{data.calls.map((c, i) => (
              <tr key={i}><td>{new Date(c.at).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" })}</td>
                <td>{c.source === "genie" ? "Genie" : "Other assistant"}</td><td>{c.tool}</td><td><code>{JSON.stringify(c.arguments)}</code></td>
                <td className={c.code === "OK" ? "" : "no"}>{sentence(c.code)}</td><td>{c.latency_ms} ms</td></tr>
            ))}</tbody>
          </table></div>
        ))}
      </main></>
  );
}
