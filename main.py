"""Pump.fun 6h paper bot: small momentum scalps with hard exits.

Buys 0.05 SOL clips of curves that already show real traction (reserves and
trade count), sells at +28% versus cost, -18% stop, or after a bounded hold
so capital keeps rotating through at least twenty coins. Deterministic:
sorted iteration, no clock, no randomness.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bot

CLIP_LAMPORTS = 50_000_000  # 0.05 SOL, safely above the 0.01 SOL round-trip bar
TAKE_PROFIT_BPS = 2800
STOP_LOSS_BPS = 1800
MAX_HOLD_SLOTS = 1200
MAX_OPEN = 5
ENTRY_SLOT = {}
BOUGHT = set()


def curve_value_lamports(curve, token_amount):
    if curve is None or curve.virtual_token_reserves <= 0:
        return 0
    return token_amount * curve.virtual_quote_reserves // curve.virtual_token_reserves


def qualifies(curve):
    if curve.complete or curve.trades < 6:
        return False
    reserves = curve.real_quote_reserves
    # Traction without chasing a nearly-complete curve.
    return 1_500_000_000 <= reserves <= 45_000_000_000


def on_batch(state, batch):
    orders = []
    cap = state.hello["caps"]["max_orders_per_batch"]

    # Exits first: take profit, stop loss, or time stop.
    for mint in sorted(state.positions):
        holding = state.positions[mint]
        if holding.token_amount <= 0 or len(orders) >= cap:
            continue
        curve = state.curves.get(mint)
        worth = curve_value_lamports(curve, holding.token_amount)
        entered = ENTRY_SLOT.get(mint, state.slot)
        aged = state.slot - entered >= MAX_HOLD_SLOTS
        hit_target = holding.cost_lamports > 0 and worth * 10000 >= holding.cost_lamports * (10000 + TAKE_PROFIT_BPS)
        hit_stop = holding.cost_lamports > 0 and worth * 10000 <= holding.cost_lamports * (10000 - STOP_LOSS_BPS)
        if hit_target or hit_stop or aged or (curve is not None and curve.complete):
            orders.append({"side": "sell", "mint": mint,
                           "token_amount": holding.token_amount, "max_slippage_bps": 800})
    if orders:
        return orders

    open_count = state.committed_position_count()
    if open_count >= MAX_OPEN:
        return []
    free = state.free_cash_lamports()
    # Keep a fee/cash buffer; never commit the last SOL.
    budget = free - makefun_bot.LAMPORTS_PER_SOL
    if budget < CLIP_LAMPORTS:
        return []

    # Self-check: clip must clear the round-trip minimum with margin.
    assert CLIP_LAMPORTS > 10_000_000
    candidates = []
    for mint in sorted(state.curves):
        if mint in state.positions or mint in BOUGHT:
            continue
        curve = state.curves[mint]
        if qualifies(curve):
            candidates.append((curve.trades, curve.real_quote_reserves, mint))
    candidates.sort(reverse=True)

    for _trades, _reserves, mint in candidates:
        if len(orders) >= cap or open_count >= MAX_OPEN or budget < CLIP_LAMPORTS:
            break
        allowed = state.max_buy_lamports(mint)
        clip = min(CLIP_LAMPORTS, allowed)
        if clip < 15_000_000:  # stay above the 0.01 SOL round-trip minimum
            continue
        orders.append({"side": "buy", "mint": mint, "quote_lamports": clip,
                       "max_slippage_bps": 800})
        ENTRY_SLOT[mint] = state.slot
        BOUGHT.add(mint)
        open_count += 1
        budget -= clip
    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
