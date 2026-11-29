"""Long-only cbBTC scalp bot for the make.fun BTC 4h race.

Idea, in one paragraph: buy the whole $1,000 stake in ten equal $100
pieces on the first bar we are allowed to trade, then sit on it. Get out
in one go — every piece sold at once — as soon as the stake is up 35
basis points on what we paid for it, or at bar 200 at the latest, and
never trade again after that. Nothing here looks at the clock, rolls any
dice, or reads the environment: the same bars in always give the same
orders out.

Money is counted in integer micro-USDC (1 USDC = 1,000,000 units) and the
coin in integer units of 10^-8 BTC. Prices arrive as integers at the
scale the hello message announces, so the bot reads both scales out of
hello instead of assuming them.
"""

import json
import sys

SYMBOL = "CBBTC"
PIECE_NOTIONAL = 100_000_000      # one $100 piece, in micro-USDC
PIECES = 10                       # ten pieces = the full $1,000 stake
PROFIT_TARGET_BPS = 35            # sell everything once up this much
FINAL_BAR = 200                   # ... or at this bar index, whichever first
MAX_SLIP_BPS = 100                # rejection headroom for fills


def quote_value(qty, price, qty_scale, price_scale):
    """Micro-USDC value of qty coin units at an integer price."""
    shift = 6 - qty_scale - price_scale
    raw = qty * price
    if shift >= 0:
        return raw * (10 ** shift)
    return raw // (10 ** (-shift))


def qty_for_value(value, price, qty_scale, price_scale):
    """Coin units worth `value` micro-USDC at an integer price (rounds up)."""
    shift = qty_scale + price_scale - 6
    raw = value * (10 ** shift)
    return raw // price + 1


class Bot:
    """Holds the stake, the running bar count, and the exit state."""

    def __init__(self, hello):
        self.warmup = int(hello.get("warmup_bars", 0))
        caps = hello.get("caps", {})
        self.max_orders = int(caps.get("max_orders_per_bar", 16))
        self.qty_scale = 8
        self.price_scale = 5
        for sym in hello.get("symbols", []):
            if sym.get("symbol") == SYMBOL:
                self.price_scale = int(sym["price_scale"])
                self.qty_scale = int(sym["qty_scale"])
        self.bars_seen = 0
        self.last_close = None
        self.entered = False
        self.leaving = False
        self.finished = False
        self.qty = 0
        self.cost = 0
        self.sell_no = 0

    def apply_fills(self, fills):
        """Fold reported fills into the tracked stake (own orders only)."""
        for fill in fills or []:
            if fill.get("status") != "filled":
                continue
            if str(fill.get("client_id", "")).startswith("_"):
                continue
            if fill.get("symbol") != SYMBOL:
                continue
            amount = int(fill["qty"])
            if fill.get("side") == "buy":
                self.qty += amount
                self.cost += int(fill["notional_quote_units"])
            elif fill.get("side") == "sell" and self.qty > 0:
                taken = amount if amount <= self.qty else self.qty
                self.cost -= self.cost * taken // self.qty
                self.qty -= taken
                if self.qty == 0:
                    self.cost = 0
                    if self.leaving:
                        self.finished = True

    def decide(self, batch):
        """One decision per batch, on the last bar's close."""
        orders = []
        bars = batch.get("bars") or []
        for _bar in bars:
            self.bars_seen += 1
        if bars:
            self.last_close = int(bars[-1]["c"])
        if self.last_close is not None and self.last_close <= 0:
            # Defensive: skip a bar with a non-positive close (invalid
            # price) instead of trading on it; act on the next valid bar.
            self.last_close = None
            return orders
        last_index = self.bars_seen - 1
        if not self.entered:
            if bars and last_index >= self.warmup:
                self.entered = True
                for n in range(PIECES):
                    orders.append({
                        "side": "buy",
                        "client_id": "b%d" % (n + 1),
                        "symbol": SYMBOL,
                        "notional_quote_units": str(PIECE_NOTIONAL),
                        "max_slippage_bps": MAX_SLIP_BPS,
                    })
            return orders
        if self.finished or self.qty <= 0 or self.last_close is None:
            return orders
        if not self.leaving:
            worth = quote_value(
                self.qty, self.last_close, self.qty_scale, self.price_scale
            )
            gain = (worth - self.cost) * 10000 // self.cost if self.cost > 0 else 0
            if gain >= PROFIT_TARGET_BPS or last_index >= FINAL_BAR:
                self.leaving = True
        if self.leaving:
            piece = qty_for_value(
                PIECE_NOTIONAL, self.last_close,
                self.qty_scale, self.price_scale,
            )
            left = self.qty
            while left > 0 and len(orders) < self.max_orders:
                take = left if left <= piece else piece
                self.sell_no += 1
                orders.append({
                    "side": "sell",
                    "client_id": "s%d" % self.sell_no,
                    "symbol": SYMBOL,
                    "qty": str(take),
                    "max_slippage_bps": MAX_SLIP_BPS,
                })
                left -= take
        return orders


def run():
    first = sys.stdin.readline()
    if not first:
        return
    bot = Bot(json.loads(first))
    for line in sys.stdin:
        if not line.strip():
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "done":
            break
        if kind != "batch":
            continue
        bot.apply_fills(msg.get("fills"))
        orders = bot.decide(msg)
        sys.stdout.write(json.dumps(
            {"type": "reply", "seq": msg["seq"], "orders": orders}
        ) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    run()
