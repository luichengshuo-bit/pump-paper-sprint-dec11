import sys
import os

vendor_path = os.path.join(os.path.dirname(__file__), 'vendor')
if vendor_path not in sys.path:
    sys.path.insert(0, vendor_path)

import makefun_bot

mint_data = {}
entered_mints = set()

def get_price(curve):
    vt = float(curve.virtual_token_reserves)
    if vt <= 0:
        return 0.0
    return float(curve.virtual_quote_reserves) / vt

def on_batch(state, batch):
    orders = []
    slot = int(batch.get("slot", 0))
    events = batch.get("events", [])
    
    for ev in events:
        if not isinstance(ev, dict) or ev.get("event") != "TradeEvent":
            continue
        m = ev.get("mint")
        if not m:
            continue
        curve = state.curves.get(m)
        if not curve:
            continue
        price = get_price(curve)
        data = mint_data.setdefault(m, {
            "first_price": price,
            "first_seen": slot,
            "trades": []
        })
        if price > 0 and data["first_price"] == 0:
            data["first_price"] = price
        is_buy = bool(ev.get("is_buy", False))
        data["trades"].append(is_buy)
        if len(data["trades"]) > 20:
            data["trades"].pop(0)

    cash = state.free_cash_lamports()
    committed_val = 0.0
    for m, pos in state.positions.items():
        curve = state.curves.get(m)
        if curve:
            amt = float(pos.token_amount)
            committed_val += amt * get_price(curve) * 0.98 / 1e9

    equity = (cash / 1e9) + committed_val
    stake_mult = 1.0
    allow_entries = True
    if equity < 4.5:
        allow_entries = False
    elif equity < 6.0:
        stake_mult = 0.5

    exits = []
    entries = []

    sorted_positions = sorted(state.positions.items())
    for mint, pos in sorted_positions:
        curve = state.curves.get(mint)
        if not curve:
            continue
        price = get_price(curve)
        data = mint_data.get(mint, {})
        entry_price = data.get("entry_price", price)
        entry_slot = data.get("entry_slot", slot)
        
        token_amt = int(pos.token_amount)
        if token_amt <= 0:
            continue
            
        real_q = float(getattr(curve, "real_quote_reserves", 0))
        
        should_sell_all = False
        
        if price <= entry_price * 0.80:
            should_sell_all = True
        elif price >= entry_price * 1.70:
            should_sell_all = True
        elif slot - entry_slot > 150 and price < entry_price * 1.02:
            should_sell_all = True
        elif real_q >= 60_000_000_000:
            should_sell_all = True

        if should_sell_all:
            exits.append({
                "side": "sell",
                "mint": mint,
                "token_amount": token_amt,
                "max_slippage_bps": 1000
            })

    if allow_entries and len(state.positions) < 5 and len(orders) + len(exits) < 16:
        tier_b_count = sum(1 for m in state.positions if mint_data.get(m, {}).get("is_tier_b", False))
        
        sorted_mints = sorted(state.curves.keys())
        for mint in sorted_mints:
            if mint in entered_mints or mint in state.positions:
                continue
            curve = state.curves[mint]
            if curve.complete:
                continue
            data = mint_data.get(mint)
            if not data:
                continue
                
            price = get_price(curve)
            first_price = data["first_price"]
            if first_price <= 0:
                continue
                
            trades_list = data["trades"]
            if not trades_list:
                continue
            buy_ratio = sum(1 for t in trades_list if t) / len(trades_list)
            age = slot - data["first_seen"]
            real_q = float(getattr(curve, "real_quote_reserves", 0))
            trades_count = int(getattr(curve, "trades", 0))
            
            is_tier_a = (
                trades_count >= 12 and
                age <= 90 and
                price >= 1.80 * first_price and
                buy_ratio >= 0.70 and
                real_q >= 2_500_000_000
            )
            
            is_tier_b = (
                not is_tier_a and
                tier_b_count < 2 and
                trades_count >= 8 and
                age <= 130 and
                price >= 1.55 * first_price and
                buy_ratio >= 0.70 and
                real_q >= 1_200_000_000
            )
            
            if is_tier_a or is_tier_b:
                base_stake = 50_000_000 if is_tier_a else 15_000_000
                stake = int(base_stake * stake_mult)
                max_buy = state.max_buy_lamports(mint)
                stake = min(stake, max_buy)
                if stake >= 12_000_000 and state.free_cash_lamports() > stake + 200_000:
                    data["entry_price"] = price
                    data["entry_slot"] = slot
                    data["is_tier_b"] = is_tier_b
                    entered_mints.add(mint)
                    if is_tier_b:
                        tier_b_count += 1
                    entries.append({
                        "side": "buy",
                        "mint": mint,
                        "quote_lamports": stake,
                        "max_slippage_bps": 1000
                    })
                    if len(exits) + len(entries) >= 16:
                        break

    orders = exits + entries
    return orders

if __name__ == '__main__':
    makefun_bot.run(on_batch)
