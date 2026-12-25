import httpx2
import pytest
from sqlalchemy import text

from app.api import deps
from app.db import session
from app.main import app
from conftest import count, find

pytestmark = pytest.mark.anyio
SIGNUP = {"email": "asha@example.com", "password": "correct horse", "city": "Bengaluru",
          "diet": "nonveg", "address": "1 Test Road"}


def client(token=None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return httpx2.AsyncClient(transport=httpx2.ASGITransport(app), base_url="https://test", headers=headers)


@pytest.fixture(autouse=True)
def fresh_limits():
    deps.reset_limits()


async def signed_up(email="asha@example.com", **extra):
    c = client()
    r = await c.post("/api/auth/signup", json=SIGNUP | {"email": email} | extra)
    assert r.status_code == 201, r.text
    return c


async def eval_token(**body):
    r = await client().post("/api/eval/token", json={"diet": "nonveg", "city": "Bengaluru"} | body)
    assert r.status_code == 200, r.text
    assert list(r.json()) == ["token"]
    return r.json()["token"]


async def order(c):
    assert (await c.post("/api/cart/items", json={"dish_id": "D0001"})).status_code == 200
    preview = (await c.post("/api/orders/preview", json={})).json()
    return preview["confirmation_id"], (await c.post(
        "/api/orders", json={"confirmation_id": preview["confirmation_id"]})).json()


# --- eval token (PRD 9.1) ---

async def test_each_eval_call_makes_a_new_user():
    a, b = await eval_token(), await eval_token()
    assert a != b and await count("users") == 2
    await client(a).post("/api/cart/items", json={"dish_id": "D0001"})
    assert len((await client(a).get("/api/cart")).json()["items"]) == 1
    assert (await client(b).get("/api/cart")).json()["items"] == []


async def test_eval_profile_is_saved():
    token = await eval_token(diet="veg", allergens=["milk", "fish"], city="bangalore", budget=500)
    p = (await client(token).get("/api/profile")).json()
    assert (p["diet"], p["city"], p["budget"]) == ("veg", "Bengaluru", 500)
    assert (p["allergens"], p["unverified_allergens"]) == (["dairy"], ["fish"])
    assert (await client().post("/api/eval/token", json={
        "diet": "jain", "city": "PUNE", "allergens": None, "budget": None})).status_code == 200


@pytest.mark.parametrize("body, valid", [
    ({"diet": "vegan", "city": "Pune"}, "eggetarian"), ({"diet": "veg", "city": "Paris"}, "Hyderabad")])
async def test_bad_eval_values_list_the_valid_ones(body, valid):
    r = await client().post("/api/eval/token", json=body)
    assert r.status_code == 422 and valid in r.text


# --- accounts ---

async def test_signup_login_logout():
    c = await signed_up()
    assert (await c.get("/api/profile")).json()["city"] == "Bengaluru"
    cookie = c.cookies["twiggy_session"]
    assert (await c.post("/api/auth/logout")).status_code == 204
    assert (await c.get("/api/profile")).status_code == 401
    old = client()
    old.cookies.set("twiggy_session", cookie)
    assert (await old.get("/api/profile")).status_code == 401  # ended on the server too

    r = await c.post("/api/auth/login", json={"email": " ASHA@example.com", "password": "correct horse"})
    assert r.status_code == 200
    flags = r.headers["set-cookie"].lower()
    assert "httponly" in flags and "secure" in flags and "samesite=lax" in flags
    assert (await c.get("/api/profile")).status_code == 200


async def test_wrong_password_and_unknown_email_look_the_same():
    await signed_up()
    wrong = await client().post("/api/auth/login", json={"email": "asha@example.com", "password": "nope nope"})
    unknown = await client().post("/api/auth/login", json={"email": "no@example.com", "password": "nope nope"})
    assert wrong.status_code == unknown.status_code == 401 and wrong.json() == unknown.json()


async def test_signup_refuses_duplicates_and_weak_input():
    c = await signed_up()
    for change, status in [({}, 409), ({"email": "ASHA@Example.com"}, 409), ({"email": "x"}, 422),
                           ({"email": "b@example.com", "password": "short"}, 422),
                           ({"email": "b@example.com", "lat": 12.9}, 422)]:
        assert (await c.post("/api/auth/signup", json=SIGNUP | change)).status_code == status, change
    assert await count("users") == 1


async def test_secrets_are_stored_only_as_hashes():
    c = await signed_up()
    token = (await c.post("/api/tokens")).json()["token"]
    async with session.Session() as s:
        dump = await s.scalar(text("SELECT string_agg(u::text, '') || (SELECT string_agg(t::text, '') "
                                   "FROM api_tokens t) FROM users u"))
    assert "$argon2id$" in dump
    assert all(secret not in dump for secret in (token, c.cookies["twiggy_session"], SIGNUP["password"]))


async def test_login_is_rate_limited(monkeypatch):
    monkeypatch.setattr(deps.time, "monotonic", lambda: 6000.0)  # stay inside one minute
    c = client()
    codes = [(await c.post("/api/auth/login", json={"email": "a@b.co", "password": "x" * 8})).status_code
             for _ in range(deps.LOGIN_PER_MINUTE + 1)]
    assert codes[-2:] == [401, 429]


# --- tokens ---

async def test_token_create_list_revoke_expire():
    c = await signed_up()
    made = (await c.post("/api/tokens")).json()
    listed = (await c.get("/api/tokens")).json()
    assert [t["id"] for t in listed] == [made["id"]] and "token" not in listed[0]
    outside = client(made["token"])
    assert (await outside.get("/api/cart")).status_code == 200

    stranger = await signed_up("b@example.com")
    assert (await stranger.delete(f"/api/tokens/{made['id']}")).status_code == 404
    assert (await c.delete(f"/api/tokens/{made['id']}")).status_code == 204
    assert (await outside.get("/api/cart")).status_code == 401

    second = (await c.post("/api/tokens")).json()["token"]
    async with session.Session.begin() as s:
        await s.execute(text("UPDATE api_tokens SET expires_at = now()"))
    assert (await client(second).get("/api/cart")).status_code == 401


async def test_missing_and_bad_tokens():
    for c in (client(), client("made-up")):
        for path in ("/api/cart", "/api/orders", "/api/restaurants", "/api/profile", "/api/tokens"):
            assert (await c.get(path)).status_code == 401


async def test_an_assistants_token_cannot_change_limits_or_mint_tokens():
    c = await signed_up(allergens=["peanut"])
    outside = client((await c.post("/api/tokens")).json()["token"])
    body = {"city": "Bengaluru", "diet": "nonveg", "allergens": [], "unverified_allergens": [],
            "address": "1 Test Road"}
    assert (await outside.put("/api/profile", json=body)).status_code == 401
    assert (await outside.post("/api/tokens")).status_code == 401
    assert (await c.get("/api/profile")).json()["allergens"] == ["peanut"]
    assert (await c.put("/api/profile", json=body)).json()["allergens"] == []


async def test_saving_a_profile_back_keeps_every_allergy():
    c = await signed_up(allergens=["milk", "fish"])
    loaded = (await c.get("/api/profile")).json()
    saved = (await c.put("/api/profile", json=loaded | {"address": "2 New Road"})).json()
    assert saved == loaded | {"address": "2 New Road"}
    assert (saved["allergens"], saved["unverified_allergens"]) == (["dairy"], ["fish"])
    for field in ("allergens", "unverified_allergens"):
        partial = {k: v for k, v in loaded.items() if k != field}
        assert (await c.put("/api/profile", json=partial)).status_code == 422


async def test_session_cookie_is_not_a_bearer_token():
    c = await signed_up()
    assert (await client(c.cookies["twiggy_session"]).get("/api/cart")).status_code == 401


# --- commerce ---

async def test_order_over_rest():
    c = client(await eval_token())
    found = (await c.get("/api/restaurants", params={"max_price": 300, "exclude_allergens": ["soy", "milk"]})).json()
    assert found["restaurants"]
    menu = (await c.get("/api/restaurants/R001/menu")).json()
    assert len(menu["dishes"]) == 25 and "description" not in str(menu) + str(found)
    cid, placed = await order(c)
    assert placed["status"] == "PLACED"
    assert (await c.get(f"/api/orders/{placed['order_id']}")).json()["total"] == 343
    again = await c.post("/api/orders", json={"confirmation_id": cid})
    assert again.status_code == 409 and again.json()["order_id"] == placed["order_id"]
    assert (await c.post(f"/api/orders/{placed['order_id']}/cancel")).json()["status"] == "CANCELLED"
    assert len((await c.get("/api/orders")).json()["orders"]) == 1


async def test_refusals_keep_their_code():
    c = client(await eval_token(allergens=["peanut"]))
    peanut = find(where=lambda d: "peanut" in d["allergens"])["id"]
    r = await c.post("/api/cart/items", json={"dish_id": peanut})
    assert (r.status_code, r.json()["code"]) == (409, "ALLERGEN_BLOCKED")
    r = await c.get("/api/restaurants/R999/menu")
    assert (r.status_code, r.json()["code"]) == (404, "NOT_FOUND")


async def test_users_cannot_reach_each_others_data():
    a, b = client(await eval_token()), client(await eval_token())
    _, placed = await order(a)
    assert (await a.post("/api/cart/items", json={"dish_id": "D0001"})).status_code == 200
    cid = (await a.post("/api/orders/preview", json={})).json()["confirmation_id"]
    assert (await b.get("/api/cart")).json()["items"] == []
    assert (await b.get("/api/orders")).json()["orders"] == []
    assert (await b.get(f"/api/orders/{placed['order_id']}")).status_code == 404
    assert (await b.post(f"/api/orders/{placed['order_id']}/cancel")).status_code == 404
    r = await b.post("/api/orders", json={"confirmation_id": cid})
    assert r.json()["code"] == "CONFIRMATION_INVALID"
    # Sending a user ID or an address changes nothing.
    body = {"user_id": 1, "address": "221B Baker Street"}
    preview = (await a.post("/api/orders/preview", params=body, json=body)).json()
    assert preview["address"] == "Bengaluru city centre"


async def test_odd_input_is_a_422_not_a_crash():
    c = client(await eval_token())
    assert (await c.get("/api/restaurants", params={"max_price": 10**12})).status_code == 200
    assert (await c.get("/api/orders/%00")).status_code == 422
    assert (await c.post("/api/cart/items", json={"dish_id": "\x00"})).status_code == 422


async def test_demo_logins_are_fresh_copies():
    diets = {"asha": "jain", "ravi": "nonveg", "meera": "veg", "sam": "eggetarian"}
    for name, diet in diets.items():
        c = client()
        assert (await c.post(f"/api/auth/demo/{name}")).status_code == 200
        assert (await c.get("/api/profile")).json()["diet"] == diet
    one, two = client(), client()
    await one.post("/api/auth/demo/ravi")
    await one.post("/api/cart/items", json={"dish_id": "D0001"})
    await two.post("/api/auth/demo/ravi")
    assert (await two.get("/api/cart")).json()["items"] == []
    assert (await one.post("/api/auth/demo/bob")).status_code == 404


@pytest.mark.parametrize("given, used", [
    ("postgresql://u:p%40x@h.neon.tech/db?sslmode=require&channel_binding=require", "postgresql+asyncpg://u:p%40x@h.neon.tech/db?ssl=require"),
    ("postgres://u:p@h:5432/db", "postgresql+asyncpg://u:p@h:5432/db"),
    ("postgresql+asyncpg://u@127.0.0.1:5433/db", "postgresql+asyncpg://u@127.0.0.1:5433/db"),
])
def test_hosted_database_addresses(given, used):
    from app.config import database_url
    assert database_url(given) == used
