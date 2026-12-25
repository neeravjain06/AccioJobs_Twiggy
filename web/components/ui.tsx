"use client";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { ALLERGENS, ApiError, DIETS, Line, Preview, ReceiptLine, api, rupees, sentence } from "@/lib/api";

export function Nav() {
  const path = usePathname();
  const links = [["/", "Chat"], ["/orders", "Orders"], ["/group", "Group"], ["/activity", "Activity"], ["/profile", "Profile"]];
  async function logout() { await api("/auth/logout", "POST"); window.location.assign("/"); }
  return (
    <header className="nav">
      <Link href="/" className="brand">Twiggy</Link>
      <nav aria-label="Main">
        {links.map(([href, label]) => <Link key={href} href={href} aria-current={path === href ? "page" : undefined}>{label}</Link>)}
        <button className="plain" onClick={logout}>Log out</button>
      </nav>
    </header>
  );
}

export function PublicNav() {
  return (
    <header className="nav">
      <Link href="/" className="brand">Twiggy</Link>
      <nav aria-label="Main"><Link href="/break">Try to break it</Link><Link href="/login">Log in</Link><Link href="/signup">Sign up</Link></nav>
    </header>
  );
}

/** Loads something for a signed-in page. Sends people who aren't signed in to the login page. */
export function useLoad<T>(path: string, every?: number) {
  const router = useRouter();
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try { setData(await api<T>(path)); setError(""); }
    catch (e) {
      if (e instanceof ApiError && e.status === 401) router.replace("/login");
      else setError((e as Error).message);
    }
  }, [path, router]);
  useEffect(() => {
    load();
    if (!every) return;
    const timer = setInterval(load, every);
    return () => clearInterval(timer);
  }, [load, every]);
  return { data, setData, error, reload: load };
}

export const Problem = ({ children }: { children?: React.ReactNode }) =>
  children ? <p role="alert" className="problem">{children}</p> : null;

/** The square-and-dot mark printed on every food packet in India. */
export function VegMark({ type }: { type: "veg" | "egg" | "nonveg" }) {
  const label = { veg: "Vegetarian", egg: "Contains egg", nonveg: "Non-vegetarian" }[type];
  return <span className={`mark ${type}`} role="img" aria-label={label} title={label} />;
}

const SIGNS = { pass: ["✓", "Passed"], warning: ["!", "Warning"], unverified: ["?", "Can't verify"] } as const;

export function Checks({ lines }: { lines: ReceiptLine[] }) {
  return (
    <ul className="checks">
      {lines.map((l, i) => (
        <li key={i} className={l.status}>
          <span className="sign" role="img" aria-label={SIGNS[l.status][1]}>{SIGNS[l.status][0]}</span>
          <span><b>{l.check}</b> {l.detail}</span>
        </li>
      ))}
    </ul>
  );
}

export function Lines({ items, edit }: { items: Line[]; edit?: (line: Line, quantity: number) => void }) {
  return (
    <ul className="lines">
      {items.map((i) => (
        <li key={`${i.dish_id}-${i.member_id ?? ""}`}>
          <span className="what">{i.name}{i.member_name && <small>for {i.member_name}</small>}</span>
          {edit ? (
            <span className="qty">
              <button onClick={() => edit(i, i.quantity - 1)} aria-label={i.quantity === 1 ? `Remove ${i.name}` : `One less ${i.name}`}>−</button>
              <span aria-label="Quantity">{i.quantity}</span>
              <button onClick={() => edit(i, i.quantity + 1)} disabled={i.quantity >= 50} aria-label={`One more ${i.name}`}>+</button>
            </span>
          ) : <span className="qty">× {i.quantity}</span>}
          <span className="amount">{rupees(i.line_total)}</span>
        </li>
      ))}
    </ul>
  );
}

/** The bill: what will be ordered, and what the code checked. */
export function Bill({ preview, children }: { preview: Preview; children?: React.ReactNode }) {
  return (
    <section className="bill" aria-label="Order preview">
      <h3>{preview.restaurant_name}</h3>
      {preview.address && <p className="to">To {preview.address}</p>}
      <Lines items={preview.items} />
      <p className="total"><span>Total</span><span>{rupees(preview.total)}</span></p>
      <p className="fine">No delivery fee or tax</p>
      {preview.receipt && <Checks lines={preview.receipt} />}
      {children}
    </section>
  );
}

export type Limits = { diet: string; allergens: string[]; other: string };

/** Diet and allergies, used on sign up, profile and the group join page. */
export function LimitsFields({ value, onChange }: { value: Limits; onChange: (v: Limits) => void }) {
  const toggle = (a: string) => onChange({
    ...value, allergens: value.allergens.includes(a) ? value.allergens.filter((x) => x !== a) : [...value.allergens, a],
  });
  return (
    <>
      <fieldset>
        <legend>Diet</legend>
        <div className="choices">
          {Object.entries(DIETS).map(([key, label]) => (
            <label key={key}><input type="radio" name="diet" checked={value.diet === key} onChange={() => onChange({ ...value, diet: key })} />{label}</label>
          ))}
        </div>
      </fieldset>
      <fieldset>
        <legend>Allergies</legend>
        <div className="choices">
          {ALLERGENS.map((a) => (
            <label key={a}><input type="checkbox" checked={value.allergens.includes(a)} onChange={() => toggle(a)} />{sentence(a)}</label>
          ))}
        </div>
      </fieldset>
      <label className="field">Anything else to avoid
        <input value={value.other} onChange={(e) => onChange({ ...value, other: e.target.value })} placeholder="fish, sesame" maxLength={300} />
        <small>Twiggy has no data on these, so you'll get a warning before every order.</small>
      </label>
    </>
  );
}
export const splitWords = (s: string) => s.split(",").map((x) => x.trim()).filter(Boolean);
