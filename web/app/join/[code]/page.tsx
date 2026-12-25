"use client";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { People } from "@/components/group";
import { Limits, LimitsFields, Problem, VegMark, splitWords } from "@/components/ui";
import { Cart, Group, Line, MenuDish, Restaurant, api, rupees } from "@/lib/api";

function JoinForm({ code, joined }: { code: string; joined: (g: Group) => void }) {
  const [name, setName] = useState(""), [limits, setLimits] = useState<Limits>({ diet: "", allergens: [], other: "" }), [error, setError] = useState("");
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!limits.diet) return setError("Choose a diet.");
    const r = await api<Group>(`/join/${code}`, "POST", { name, diet: limits.diet, allergens: [...limits.allergens, ...splitWords(limits.other)] }).catch((x) => { setError(x.message); return null; });
    if (r?.ok) joined(r); else if (r) setError(r.message);
  }
  return (
    <form onSubmit={submit}>
      <p className="note">The host and others in the group will see your name, diet and allergies.</p>
      <label className="field">Your name<input required maxLength={20} value={name} onChange={(e) => setName(e.target.value)} /></label>
      <LimitsFields value={limits} onChange={setLimits} />
      <Problem>{error}</Problem>
      <button style={{ justifySelf: "start" }}>Join group order</button>
    </form>
  );
}

function PickDishes({ cart, you, changed }: { cart: Cart; you: number; changed: () => void }) {
  const [places, setPlaces] = useState<Restaurant[]>([]), [picked, setPicked] = useState(""), [menu, setMenu] = useState<MenuDish[]>([]), [error, setError] = useState("");
  const place = cart.restaurant_id ?? picked;
  useEffect(() => {
    if (!place) api<{ restaurants: Restaurant[] }>("/guest/restaurants").then((r) => setPlaces(r.restaurants)).catch((e) => setError(e.message));
    else api<{ dishes: MenuDish[] }>(`/guest/restaurants/${place}/menu`).then((r) => setMenu(r.dishes)).catch((e) => setError(e.message));
  }, [place, cart.members?.length]);
  const add = (d: MenuDish) => api<Cart>("/guest/items", "POST", { dish_id: d.dish_id }).then((r) => { setError(r.ok ? "" : r.message); changed(); }).catch((e) => setError(e.message));
  if (!place) return (
    <section className="stack">
      <header><h2>Pick a restaurant</h2><p>These have something safe for everyone here. The first dish added decides the restaurant.</p></header>
      <Problem>{error}</Problem>
      {places.map((r) => (
        <div key={r.restaurant_id} className="block"><header><h3>{r.name}</h3><small>{r.cuisine}, rated {r.rating}</small></header>
          <div className="row" style={{ justifyContent: "space-between" }}><span>{r.for_members?.find((m) => m.member_id === you)?.choices} dishes for you</span>
            <button className="second" aria-label={`See menu, ${r.name}`} onClick={() => setPicked(r.restaurant_id)}>See menu</button></div></div>
      ))}
    </section>
  );
  return (
    <section className="stack">
      <header className="row" style={{ justifyContent: "space-between" }}><h2>Add your dishes</h2>
        {!cart.restaurant_id && <button className="second" onClick={() => { setPicked(""); setMenu([]); }}>Other restaurants</button>}</header>
      <Problem>{error}</Problem>
      <ul className="menu block">{menu.map((d) => (
        <li key={d.dish_id} className={d.allowed ? "" : "off"}><VegMark type={d.veg_type} />
          <span>{d.name}{!d.allowed && <small>{d.blocked_reason}</small>}</span><span>{rupees(d.price)}</span>
          <button className="second" disabled={!d.allowed} onClick={() => add(d)} aria-label={`Add ${d.name}`}>Add</button></li>
      ))}</ul>
    </section>
  );
}

export default function JoinPage() {
  const { code } = useParams<{ code: string }>();
  const [group, setGroup] = useState<Group | null>(null), [state, setState] = useState<"loading" | "join" | "in" | "closed">("loading"), [error, setError] = useState("");
  const load = useCallback(() => api<Group>("/guest").then((g) => { setGroup(g); setState(g.ok ? "in" : "closed"); return g.ok; }).catch(() => false), []);
  useEffect(() => {
    // Someone who joined this group before goes straight back in. An old group's cookie is ignored.
    (async () => {
      const mine = sessionStorage.getItem("twiggy-group") === code && await load();
      if (!mine) await api<{ open: boolean }>(`/join/${code}`).then((r) => setState(r.open ? "join" : "closed")).catch((e) => setError(e.message));
    })();
  }, [code, load]);
  useEffect(() => { if (state !== "in") return; const t = setInterval(load, 5000); return () => clearInterval(t); }, [state, load]);
  const edit = (l: Line, quantity: number) => api<Cart>("/guest/items", "POST", { dish_id: l.dish_id, quantity, mode: "set" }).then((r) => { setError(r.ok ? "" : r.message); load(); }).catch((e) => setError(e.message));
  return (
    <><header className="nav"><span className="brand">Twiggy</span></header>
      <main className="page">
        <h1>{state === "join" ? "Join the group order" : "Group order"}</h1>
        <Problem>{error}</Problem>
        {state === "closed" && <p>This group order has ended or the link has expired. Ask the host for a new link.</p>}
        {state === "join" && <JoinForm code={code} joined={(g) => { sessionStorage.setItem("twiggy-group", code); setGroup(g); setState("in"); }} />}
        {state === "in" && group?.status === "ordered" && <p className="note">The host has placed the order. Food's on the way.</p>}
        {state === "in" && group?.cart && group.you && (
          <><People members={group.cart.members ?? []} items={group.cart.items} you={group.you} edit={edit} />
            <PickDishes cart={group.cart} you={group.you} changed={load} /></>
        )}
      </main></>
  );
}
