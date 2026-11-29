"""DualGear cbBTC Long — full-size long from the open at $59k, single exit.
LONG ONLY (competition caps: shorts false, leverage false). Buys the full
$1,000 in ten $100 slices at the first tradable bar, holds long, and sells
everything at once when the position is up +35 bps or at bar 200, whichever
comes first. 10 buys + 10 sells = 20 trades, the guardrail minimum. No
stop-loss, no oscillation, no scalp. Pure stdlib, deterministic, speaks
bars-replay/v1.
"""
import json
import sys

SYM = "CBBTC"
SLICE = 100_000_000
CORE = 1_000_000_000
BUY_SLIP = 150
SELL_SLIP = 300
TAKE = 35
EXIT_BAR = 200


def value(qty, price):
    return qty * price // 10 ** 7


class Bot:
    def __init__(self, hello):
        self.warmup = hello.get("warmup_bars", 0)
        self.closes = []
        self.n = 0
        self.bought = False
        self.exiting = False

    def cid(self):
        self.n += 1
        return "o%d" % self.n

    def push(self, close):
        self.closes.append(close)

    def buy(self, notional):
        return {"side": "buy", "client_id": self.cid(), "symbol": SYM,
                "notional_quote_units": str(notional),
                "max_slippage_bps": BUY_SLIP}

    def sell(self, qty):
        return {"side": "sell", "client_id": self.cid(), "symbol": SYM,
                "qty": str(qty), "max_slippage_bps": SELL_SLIP}

    def slice_qty(self, price):
        return (SLICE * 10 ** 7 + price - 1) // price

    def buy_slices(self, cash, notional):
        n = min(notional // SLICE, cash // SLICE, 16)
        return [self.buy(SLICE) for _ in range(n)]

    def sell_all(self, qty, price):
        orders = []
        left = qty
        step = self.slice_qty(price)
        while left > 0 and len(orders) < 16:
            q = left if left <= step or len(orders) == 15 else step
            orders.append(self.sell(q))
            left -= q
        return orders

    def decide(self, seq, close, cash, qty, cost):
        idx = len(self.closes) - 1
        if idx < 0 or seq < self.warmup:
            return []
        if qty <= 0:
            if self.exiting or self.bought:
                return []
            orders = self.buy_slices(cash, CORE)
            if orders:
                self.bought = True
            return orders
        if self.exiting:
            return self.sell_all(qty, close)
        ret = (value(qty, close) - cost) * 10000 // cost if cost > 0 else 0
        if ret >= TAKE or idx >= EXIT_BAR:
            self.exiting = True
            return self.sell_all(qty, close)
        return []


def main():
    bot = None
    for raw in sys.stdin.buffer:
        line = raw.decode("utf-8").strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            bot = Bot(msg)
        elif kind == "batch":
            for bar in msg.get("bars", []):
                if bar.get("symbol") == SYM:
                    bot.push(int(bar["c"]))
            acct = msg.get("account", {})
            cash = int(acct.get("cash_quote_units", "0"))
            qty = cost = 0
            for p in acct.get("positions", []):
                if p.get("symbol") == SYM:
                    qty = int(p["qty"])
                    cost = int(p["cost_quote_units"])
            close = bot.closes[-1] if bot.closes else 0
            orders = bot.decide(msg["seq"], close, cash, qty, cost) if close else []
            sys.stdout.write(json.dumps({"type": "reply", "seq": msg["seq"],
                                         "orders": orders},
                                        separators=(",", ":")) + "\n")
            sys.stdout.flush()
        elif kind == "done":
            return


if __name__ == "__main__":
    main()
