"use client";
import { useState } from "react";
import { People } from "@/components/group";
import { Nav, Problem, useLoad } from "@/components/ui";
import { Cart, Group, Line, api, rupees } from "@/lib/api";

export default function GroupPage() {
  const { data, setData, error, reload } = useLoad<Group>("/group", 5000);
  const [copied, setCopied] = useState(false), [ending, setEnding] = useState(false), [problem, setProblem] = useState("");
  const act = (method: string) => api<Group>("/group", method).then((g) => { setData(g); setEnding(false); reload(); }).catch((e) => setProblem(e.message));
  const link = data?.share_code && typeof window !== "undefined" ? `${window.location.origin}/join/${data.share_code}` : "";
  const edit = (l: Line, quantity: number) => api<Cart>("/cart/items", "POST", { dish_id: l.dish_id, quantity, mode: "set", member_id: l.member_id })
    .then((r) => { setProblem(r.ok ? "" : r.message); reload(); }).catch((e) => setProblem(e.message));
  const expired = data?.expires_at && new Date(data.expires_at) < new Date();
  return (
    <><Nav />
      <main className="page">
        <header><h1>Group order</h1><p>One order, up to 8 people. Each dish is checked against the limits of the person eating it, and shared dishes against everyone's.</p></header>
        <Problem>{error || problem}</Problem>
        {data && !data.ok && <div className="row"><button onClick={() => act("POST")}>Start group order</button></div>}
        {data?.ok && data.cart && (
          <>
            {expired ? <p className="note">The link has expired. No one else can join or change dishes, but you can still order.</p> : (
              <label className="field">Share this link
                <span className="row" style={{ flexWrap: "nowrap" }}><input readOnly value={link} onFocus={(e) => e.target.select()} />
                  <button onClick={() => navigator.clipboard.writeText(link).then(() => setCopied(true))}>{copied ? "Copied" : "Copy"}</button></span>
                <small>Friends don't need an account. Works until {new Date(data.expires_at!).toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" })}.</small>
              </label>
            )}
            {data.cart.restaurant_name && <h2>{data.cart.restaurant_name}, {rupees(data.cart.total)}</h2>}
            <People members={data.cart.members ?? []} items={data.cart.items} you={data.you} edit={edit} />
            <p>Ask Genie to find a place that suits everyone, or to add dishes for people. Only you can place the order.</p>
            <div className="row"><a className="button" href="/">Open chat</a>
              {ending ? <><span>This removes everyone's dishes.</span><button onClick={() => act("DELETE")}>End group order</button><button className="second" onClick={() => setEnding(false)}>Keep it</button></>
                : <button className="second" onClick={() => setEnding(true)}>End group order</button>}</div>
          </>
        )}
      </main></>
  );
}
