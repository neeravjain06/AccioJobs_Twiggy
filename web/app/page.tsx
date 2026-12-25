"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { Chat } from "@/components/chat";
import { Checks, Nav, Problem, PublicNav } from "@/components/ui";
import { ApiError, Profile, ReceiptLine, api } from "@/lib/api";

const PEOPLE = [
  ["asha", "Asha", "Jain, in Mumbai"], ["ravi", "Ravi", "Peanut allergy, in Bengaluru"],
  ["meera", "Meera", "Veg, no dairy, ₹400, in Delhi"], ["sam", "Sam", "Eats egg, in Pune"],
];
const EXAMPLE: ReceiptLine[] = [
  { check: "Diet", status: "pass", detail: "Vegetarian: 1 of 1 dishes pass" },
  { check: "Allergens", status: "pass", detail: "No peanut in any dish's listed allergens" },
  { check: "Can't verify", status: "unverified", detail: "Fish: Twiggy has no fish data" },
];

function Front() {
  const [error, setError] = useState(""), [busy, setBusy] = useState("");
  async function demo(name: string) {
    setBusy(name);
    try { await api(`/auth/demo/${name}`, "POST"); window.location.assign("/"); }
    catch (e) { setError((e as Error).message); setBusy(""); }
  }
  return (
    <>
      <PublicNav />
      <main className="front">
        <div>
          <h1>Say what you feel like eating</h1>
          <p className="lead">Genie finds it and orders it. Code checks your diet and allergies every time, so Genie can't be talked out of them.</p>
          <h2>Try it as</h2>
          <div className="people">
            {PEOPLE.map(([id, name, about]) => (
              <button key={id} onClick={() => demo(id)} disabled={!!busy}>{name}<small>{about}</small></button>
            ))}
          </div>
          <Problem>{error}</Problem>
          <p>Or <Link href="/signup">sign up with your own limits</Link>.</p>
        </div>
        <div className="scene" aria-label="Example">
          <p className="said">Kuch teekha, 300 ke andar. No peanuts!</p>
          <section className="bill">
            <h3>Every order comes with its checks</h3>
            <Checks lines={EXAMPLE} />
          </section>
        </div>
      </main>
    </>
  );
}
export default function Home() {
  const [profile, setProfile] = useState<Profile | null | undefined>();
  const [error, setError] = useState("");
  useEffect(() => {
    api<Profile>("/profile").then(setProfile).catch((e) => {
      if (e instanceof ApiError && e.status === 401) setProfile(null); else setError(e.message);
    });
  }, []);
  if (error) return <><PublicNav /><main className="page"><Problem>{error}</Problem></main></>;
  if (profile === undefined) return null;
  return profile ? <><Nav /><Chat profile={profile} /></> : <Front />;
}
