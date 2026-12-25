import type { NextConfig } from "next";

// The browser only talks to this site, which passes /api on. That keeps the login cookie first-party.
const backend = process.env.BACKEND_URL ?? "http://127.0.0.1:8000";

const config: NextConfig = {
  compress: false, // compression would hold back Genie's streamed replies
  experimental: { proxyTimeout: 180_000 }, // the default drops a chat after 30 quiet seconds
  rewrites: async () => [{ source: "/api/:path*", destination: `${backend}/api/:path*` }],
};
export default config;
