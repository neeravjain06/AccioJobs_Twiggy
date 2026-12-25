"use client";
import { DIETS, Line, Member, words } from "@/lib/api";
import { Lines } from "@/components/ui";

export function People({ members, items, you, edit }: { members: Member[]; items: Line[]; you?: number | null; edit?: (l: Line, q: number) => void }) {
  const shared = items.filter((i) => !i.member_id);
  return (
    <div className="stack">
      {members.map((m) => {
        const theirs = items.filter((i) => i.member_id === m.member_id), avoid = [...m.allergens, ...m.unverified_allergens].map(words);
        return (
          <section key={m.member_id} className="block">
            <header><h3>{m.member_id === you ? "You" : m.name}</h3><small>{DIETS[m.diet]}{avoid.length ? `, no ${avoid.join(", ")}` : ""}</small></header>
            {theirs.length ? <Lines items={theirs.map((i) => ({ ...i, member_name: null }))} edit={m.member_id === you ? edit : undefined} /> : <p>No dishes yet</p>}
          </section>
        );
      })}
      {shared.length > 0 && <section className="block"><header><h3>Shared</h3><small>Safe for everyone</small></header><Lines items={shared} /></section>}
    </div>
  );
}
