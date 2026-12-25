"use client";
import { useState } from "react";
import { Lines, Nav, Problem, useLoad } from "@/components/ui";
import { Order, api, rupees, sentence } from "@/lib/api";

const STAGES = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"];
const time = (s: string) => new Date(s).toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" });

export default function Orders() {
  const { data, error, reload } = useLoad<{ orders: Order[] }>("/orders", 5000);
  const [problem, setProblem] = useState("");
  async function cancel(id: string) {
    const r = await api<Order & { ok: boolean }>(`/orders/${id}/cancel`, "POST").catch((e) => ({ ok: false, message: e.message }));
    setProblem(r.ok ? "" : r.message ?? "");
    reload();
  }
  return (
    <><Nav />
      <main className="page">
        <header><h1>Orders</h1><p>Deliveries here are simulated and run faster than real time.</p></header>
        <Problem>{error || problem}</Problem>
        {data?.orders.length === 0 && <p>No orders yet. <a href="/">Ask Genie for something to eat</a>.</p>}
        <div className="stack">
          {data?.orders.map((o) => (
            <article key={o.order_id} className="block">
              <header><h2>{o.restaurant_name}</h2><b>{sentence(o.status)}</b></header>
              {o.status === "CANCELLED" ? <p>Cancelled at {time(o.history.at(-1)!.at)}.</p> : (
                <ol className="steps" style={{ listStyle: "none", padding: 0, margin: 0 }}>
                  {STAGES.map((s) => {
                    const at = o.history.find((h) => h.status === s)?.at;
                    return <li key={s} className={`${at ? "done" : ""} ${s === o.status ? "now" : ""}`}>{sentence(s)}{at && <><br />{time(at)}</>}</li>;
                  })}
                </ol>
              )}
              <Lines items={o.items} />
              <div className="row" style={{ justifyContent: "space-between" }}><span>{rupees(o.total)} to {o.address}</span>
                {["PLACED", "ACCEPTED"].includes(o.status) && <button className="second" onClick={() => cancel(o.order_id)}>Cancel order</button>}</div>
            </article>
          ))}
        </div>
      </main></>
  );
}
