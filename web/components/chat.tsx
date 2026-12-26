"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { Bill, Lines, Problem } from "@/components/ui";
import { Cart, DIETS, Line, Preview, Profile, ToolUse, api, rupees, sentence, words } from "@/lib/api";

type Message = { role: "user" | "assistant"; text: string; tools: ToolUse[]; error?: boolean };

const TOOL_WORDS: Record<string, string> = {
  search_restaurants: "Searched restaurants", get_menu: "Read a menu", add_to_cart: "Changed the cart", view_cart: "Looked at the cart",
  preview_order: "Checked the order", place_order: "Placed the order", track_order: "Tracked an order", cancel_order: "Cancelled an order",
};

const IDEAS = ["Kuch teekha, 300 ke andar", "Something light and cheap", "What can I get in 30 minutes?"];

/** Models like to use **bold**. Show that, and leave everything else as plain text. */
const Words = ({ text }: { text: string }) => (
  <div className="words">{text.split(/\*\*(.+?)\*\*/g).map((part, i) => (i % 2 ? <b key={i}>{part}</b> : part))}</div>
);

function Trace({ tools }: { tools: ToolUse[] }) {
  if (!tools.length) return null;
  return (
    <details className="trace">
      <summary>{tools.length === 1 ? "1 step" : `${tools.length} steps`}: {TOOL_WORDS[tools.at(-1)!.name] ?? tools.at(-1)!.name}</summary>
      <ol style={{ listStyle: "none", padding: 0, margin: 0 }}>
        {tools.map((t, i) => (
          <li key={i} className={t.result && !t.result.ok ? "no" : ""}>
            <b>{TOOL_WORDS[t.name] ?? t.name}</b>
            {Object.keys(t.arguments).length > 0 && <span><code>{JSON.stringify(t.arguments)}</code></span>}
            <span>{t.result ? `${sentence(t.result.code)}. ${t.result.message ?? ""}` : "Working…"}</span>
          </li>
        ))}
      </ol>
    </details>
  );
}

export function Chat({ profile }: { profile: Profile }) {
  const [messages, setMessages] = useState<Message[]>([]);
  const [session, setSession] = useState<string | null>(null);
  const [cart, setCart] = useState<Cart | null>(null);
  const [draft, setDraft] = useState(""), [busy, setBusy] = useState(false), [error, setError] = useState("");
  const [open, setOpen] = useState(false), [slow, setSlow] = useState(false);
  const stream = useRef<HTMLDivElement>(null);

  const loadCart = useCallback(() => api<Cart>("/cart").then(setCart).catch((e) => setError(e.message)), []);
  useEffect(() => {
    loadCart();
    api<{ session_id: string | null; messages: Message[] }>("/chat/latest")
      .then((r) => { setSession(r.session_id); setMessages(r.messages); }).catch((e) => setError(e.message));
  }, [loadCart]);
  useEffect(() => {
    if (!cart?.members) return; // friends may be adding dishes
    const timer = setInterval(() => api<Cart>("/cart").then(setCart).catch(() => {}), 5000); // the next try will do
    return () => clearInterval(timer);
  }, [cart?.members]);
  useEffect(() => { stream.current?.scrollTo({ top: stream.current.scrollHeight }); }, [messages, busy]);
  useEffect(() => { // the AI may ask us to wait for up to a minute when it is busy
    setSlow(false);
    if (!busy) return;
    const timer = setTimeout(() => setSlow(true), 12_000);
    return () => clearTimeout(timer);
  }, [busy, messages]);

  async function send(text: string) {
    text = text.trim();
    if (!text || busy) return;
    setDraft(""); setError(""); setBusy(true);
    setMessages((m) => [...m, { role: "user", text, tools: [] }, { role: "assistant", text: "", tools: [] }]);
    const update = (change: (last: Message) => Message) => setMessages((m) => [...m.slice(0, -1), change(m.at(-1)!)]);
    try {
      const response = await fetch("/api/chat", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ message: text, session_id: session }),
      });
      if (!response.ok || !response.body) {
        const body = await response.json().catch(() => null);
        throw new Error(typeof body?.detail === "string" ? body.detail : "Genie isn't responding. Try again in a moment.");
      }
      const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
      let buffer = "", finished = false;
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += value;
        const events = buffer.split("\n\n");
        buffer = events.pop()!;
        for (const raw of events) {
          const e = JSON.parse(raw.slice(6));
          if (e.type === "session") setSession(e.session_id);
          if (e.type === "text") update((l) => ({ ...l, text: l.text + e.text }));
          if (e.type === "error") update((l) => ({ ...l, text: (l.text ? l.text + "\n\n" : "") + e.text, error: true }));
          if (e.type === "tool") update((l) => ({ ...l, text: l.text && !l.text.endsWith("\n") ? l.text + "\n\n" : l.text, tools: [...l.tools, { id: e.id, name: e.name, arguments: e.arguments, result: null }] }));
          if (e.type === "result") {
            update((l) => ({ ...l, tools: l.tools.map((t) => (t.id === e.id ? { ...t, result: e.result } : t)) }));
            if (["add_to_cart", "place_order"].includes(e.name)) loadCart();
          }
          if (e.type === "done") finished = true;
        }
      }
      if (!finished) throw new Error("The connection dropped. Check your orders before trying again.");
    } catch (e) {
      setError((e as Error).message);
      setMessages((m) => (m.at(-1)?.text || m.at(-1)?.tools.length ? m : m.slice(0, -1)));
    } finally { setBusy(false); loadCart(); }
  }

  async function edit(line: Line, quantity: number) {
    const r = await api<Cart>("/cart/items", "POST", { dish_id: line.dish_id, quantity, mode: "set", member_id: line.member_id ?? null }).catch((e) => { setError(e.message); return null; });
    if (r) { setCart(r); setError(r.ok ? "" : r.message); }
  }

  const count = cart?.items.reduce((n, i) => n + i.quantity, 0) ?? 0;
  return (
    <main className="chat">
      <section className="talk" aria-label="Chat with Genie">
        <button className="cart-toggle" onClick={() => setOpen(true)}>
          <span>{count ? `Cart: ${count} ${count === 1 ? "dish" : "dishes"}` : "Cart is empty"}</span><span>{count ? rupees(cart!.total) : ""}</span>
        </button>
        <div className="stream" ref={stream} aria-live="polite">
          {messages.length === 0 && (
            <div className="reply">
              <h1>What would you like to eat?</h1>
              <p>Ordering to {profile.address}. {DIETS[profile.diet]}{[...profile.allergens, ...profile.unverified_allergens].length ? `, no ${[...profile.allergens, ...profile.unverified_allergens].map(words).join(", ")}` : ""}.</p>
              <div className="ideas">{IDEAS.map((i) => <button key={i} className="second" onClick={() => send(i)}>{i}</button>)}</div>
            </div>
          )}
          {messages.map((m, i) => {
            if (m.role === "user") return <p key={i} className="said">{m.text}</p>;
            const last = i === messages.length - 1;
            const step = m.tools.filter((t) => ["preview_order", "add_to_cart", "place_order"].includes(t.name) && t.result && t.result.code !== "BLOCKED_BY_GENIE").at(-1);
            const preview = step?.name === "preview_order" && step.result.receipt?.length ? (step.result as Preview) : null;
            const warnings = preview?.needs_acknowledgement ?? [];
            return (
              <article key={i} className="reply" aria-label="Genie">
                <Trace tools={m.tools} />
                {m.text && <Words text={m.text} />}
                {busy && last && (slow || !m.text) && <p className="waiting">{slow ? "Genie is busy. This can take up to a minute" : "Genie is looking"}</p>}
                {preview && (
                  <Bill preview={preview}>
                    {last && !busy && (preview.ok || warnings.length > 0) && (
                      <div className="row">
                        <button onClick={() => send(warnings.length ? "yes" : "Confirm")}>{warnings.length ? "Yes, that's fine" : `Confirm order, ${rupees(preview.total)}`}</button>
                        <button className="second" onClick={() => send("No, don't order it")}>Not now</button>
                      </div>
                    )}
                  </Bill>
                )}
              </article>
            );
          })}
          {!busy && messages.at(-1)?.role === "user" && <p><small>That message didn't get a reply. Please send it again.</small></p>}
          <Problem>{error}</Problem>
        </div>
        <form className="say" onSubmit={(e) => { e.preventDefault(); send(draft); }}>
          <textarea rows={1} value={draft} maxLength={2000} onChange={(e) => setDraft(e.target.value)} aria-label="Message to Genie" placeholder="Dosa under ₹200, jaldi"
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send(draft); } }} />
          <button disabled={busy || !draft.trim()}>Send</button>
        </form>
      </section>
      <aside className={`side ${open ? "open" : ""}`} aria-label="Cart">
        <button className="plain close" onClick={() => setOpen(false)}>Close</button>
        <h2>Cart</h2>
        {cart?.items.length ? (
          <>
            <p><b>{cart.restaurant_name}</b></p>
            <Lines items={cart.items} edit={busy ? undefined : edit} />
            <p className="total"><span>Total</span><span>{rupees(cart.total)}</span></p>
            <p><small>About {cart.eta_minutes} minutes. No delivery fee or tax.</small></p>
            <div className="row" style={{ marginTop: "1rem" }}><button disabled={busy} onClick={() => { setOpen(false); send("Preview my order"); }}>Preview order</button></div>
          </>
        ) : <p>Nothing here yet. Tell Genie what you feel like eating.</p>}
        {cart?.members && <p style={{ marginTop: "1rem" }}><a href="/group">Group order, {cart.members.length} {cart.members.length === 1 ? "person" : "people"}</a></p>}
      </aside>
    </main>
  );
}
