"""PRD 13: lifecycle, simulator and cancelling."""
import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from app import config
from app.services import cart, orders
from conftest import make_user, shift_order

pytestmark = pytest.mark.anyio
NOW = datetime(2026, 1, 1, tzinfo=UTC)


async def placed(user):
    assert (await cart.add(user, "D0001")).ok
    r = await orders.place(user, (await orders.preview(user)).confirmation_id)
    assert r.ok and r.status == "PLACED"
    return r.order_id


@pytest.mark.parametrize("seconds, status", [
    (0, "PLACED"), (19.9, "PLACED"), (20, "ACCEPTED"), (59.9, "ACCEPTED"), (60, "PREPARING"),
    (119.9, "PREPARING"), (120, "OUT_FOR_DELIVERY"), (239.9, "OUT_FOR_DELIVERY"),
    (240, "DELIVERED"), (99999, "DELIVERED"),
])
def test_status_comes_from_the_clock(seconds, status):
    history = orders.history(NOW, None, NOW + timedelta(seconds=seconds))
    assert history[-1].status == status


def test_speed_setting(monkeypatch):
    monkeypatch.setattr(config, "SIM_SPEED", 10.0)
    assert orders.history(NOW, None, NOW + timedelta(seconds=6))[-1].status == "PREPARING"


async def test_order_moves_through_all_five_stages():
    user = await make_user()
    order = await placed(user)
    seen = []
    for step in (0, 21, 40, 60, 120):
        await shift_order(order, step)
        r = await orders.track(user, order)
        seen.append(r.status)
        assert [h.status for h in r.history] == seen
    assert seen == ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
    assert r.seconds_left == 0


async def test_track_defaults_to_the_latest_order():
    user = await make_user()
    assert (await orders.track(user)).code == "NOT_FOUND"
    old = await placed(user)
    await shift_order(old, 500)
    new = await placed(user)
    r = await orders.track(user)
    assert r.order_id == new and r.items[0].dish_id == "D0001" and 0 < r.seconds_left <= 240
    assert [o.order_id for o in (await orders.recent(user)).orders] == [new, old]


@pytest.mark.parametrize("age, ok", [(0, True), (30, True), (61, False), (130, False), (300, False)])
async def test_cancel_only_before_preparing(age, ok):
    user = await make_user()
    order = await placed(user)
    await shift_order(order, age)
    r = await orders.cancel(user, order)
    assert (r.ok, r.code) == ((True, "OK") if ok else (False, "CANNOT_CANCEL"))
    await shift_order(order, 0)
    assert ((await orders.track(user, order)).status == "CANCELLED") == ok


async def test_cancelled_stays_cancelled_and_repeat_is_harmless():
    user = await make_user()
    order = await placed(user)
    results = await asyncio.gather(orders.cancel(user, order), orders.cancel(user, order))
    assert [r.status for r in results] == ["CANCELLED"] * 2
    await shift_order(order, 9999)
    r = await orders.cancel(user, order)
    assert r.ok and r.status == "CANCELLED" and r.seconds_left is None


async def test_another_users_order_looks_like_a_missing_one():
    order = await placed(await make_user())
    other = await make_user()
    assert await orders.track(other, order) == await orders.track(other, "nope")
    assert await orders.cancel(other, order) == await orders.cancel(other, "nope")
    assert (await orders.track(other, order)).code == "NOT_FOUND"
