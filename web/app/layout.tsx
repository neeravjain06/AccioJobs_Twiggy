import type { Metadata, Viewport } from "next";
import { Baloo_2, Mukta } from "next/font/google";
import "./globals.css";

// Both from Indian type foundry Ek Type, and both cover Devanagari for Hindi replies.
const display = Baloo_2({ subsets: ["latin", "devanagari"], weight: ["600", "700"], variable: "--display" });
const body = Mukta({ subsets: ["latin", "devanagari"], weight: ["400", "600", "700"], variable: "--body" });

export const metadata: Metadata = {
  title: "Twiggy",
  description: "Order food in your own words. Your diet and allergies are checked by code, every time.",
};
export const viewport: Viewport = { themeColor: "#f6b80c" };

export default function Layout({ children }: { children: React.ReactNode }) {
  return <html lang="en" className={`${display.variable} ${body.variable}`}><body>{children}</body></html>;
}
