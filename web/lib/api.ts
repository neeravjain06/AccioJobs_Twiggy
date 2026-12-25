export type Dish = {
  dish_id: string; name: string; price: number; spice_level: number; rating: number; eta_minutes: number;
};
export type MenuDish = Dish & {
  veg_type: "veg" | "egg" | "nonveg"; allergens: string[]; allowed: boolean; blocked_reason?: string | null;
};
export type Restaurant = {
  restaurant_id: string; name: string; cuisine: string; rating: number; dishes: Dish[];
  for_members?: { member_id: number; name: string; choices: number; dishes: Dish[] }[] | null;
};
export type Line = {
  dish_id: string; name: string; quantity: number; price: number; line_total: number;
  member_id?: number | null; member_name?: string | null;
};
export type Member = {
  member_id: number; name: string; is_host: boolean; diet: string; allergens: string[]; unverified_allergens: string[];
};
export type Cart = {
  ok: boolean; code: string; message: string; restaurant_name?: string | null; restaurant_id?: string | null;
  items: Line[]; total: number; eta_minutes?: number | null; members?: Member[] | null;
};
export type ReceiptLine = { check: string; status: "pass" | "warning" | "unverified"; detail: string };
export type Preview = Cart & {
  address?: string | null; receipt?: ReceiptLine[]; needs_acknowledgement?: { code: string; message: string }[];
};
export type Order = {
  order_id: string; status: string; total: number; eta_minutes: number; restaurant_name: string; address: string;
  items: Line[]; history: { status: string; at: string }[]; seconds_left: number | null; message?: string;
};
export type Group = {
  ok: boolean; code: string; message: string; status?: string | null; share_code?: string | null; you?: number | null;
  expires_at?: string | null; cart?: Cart | null;
};
export type Profile = {
  address: string; city: string; diet: string; allergens: string[]; unverified_allergens: string[];
  budget: number | null; lat: number | null; lng: number | null;
};
export type ToolUse = { id?: string; name: string; arguments: Record<string, unknown>; result: any };

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

/** FastAPI validation errors, in words a person can act on. */
function explain(body: any, status: number): string {
  if (typeof body?.detail === "string") return body.detail;
  if (Array.isArray(body?.detail)) {
    return body.detail.map((d: any) => {
      const field = d.loc?.filter((x: unknown) => typeof x === "string" && x !== "body").at(-1);
      return field ? `${String(field).replace(/_/g, " ")}: ${d.msg}` : d.msg;
    }).join(". ");
  }
  return body?.message ?? (status >= 500 ? "Twiggy's server isn't responding. Try again in a moment." : "That didn't work.");
}

/** Refusals (409, 404) that carry a code are returned as results, not thrown. */
export async function api<T>(path: string, method = "GET", body?: unknown): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api${path}`, {
      method, headers: body === undefined ? undefined : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "You seem to be offline. Check your connection and try again.");
  }
  if (response.status === 204) return undefined as T;
  const data = await response.json().catch(() => null);
  if (!response.ok && !data?.code) throw new ApiError(response.status, explain(data, response.status));
  return data as T;
}

export const rupees = (n: number) => `₹${n.toLocaleString("en-IN")}`;
export const words = (s: string) => s.replace(/_/g, " ").toLowerCase();
export const sentence = (s: string) => { const w = words(s); return w.charAt(0).toUpperCase() + w.slice(1); };
export const DIETS: Record<string, string> = { veg: "Vegetarian", eggetarian: "Eggetarian", jain: "Jain", nonveg: "Non-vegetarian" };
export const CITIES = ["Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"];
export const ALLERGENS = ["dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut"];
