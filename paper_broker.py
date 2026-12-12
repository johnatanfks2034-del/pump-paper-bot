"""Carteira virtual (Paper Trading) com taxas, slippage e persistência."""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from typing import Dict, List, Optional

import config


@dataclass
class Position:
    mint: str
    symbol: str
    dev_wallet: str
    entry_price_sol: float
    current_price_sol: float
    peak_price_sol: float
    tokens_held: float
    invested_sol: float
    realized_sol: float = 0.0
    tp1_hit: bool = False
    tp2_hit: bool = False
    opened_at: float = field(default_factory=time.time)

    @property
    def current_value_sol(self) -> float:
        return self.tokens_held * self.current_price_sol

    @property
    def pnl_pct(self) -> float:
        if self.entry_price_sol <= 0:
            return 0.0
        return ((self.current_price_sol - self.entry_price_sol) / self.entry_price_sol) * 100.0

    @property
    def drawdown_from_peak_pct(self) -> float:
        if self.peak_price_sol <= 0:
            return 0.0
        return ((self.current_price_sol - self.peak_price_sol) / self.peak_price_sol) * 100.0


class PaperBroker:
    def __init__(self) -> None:
        self.sol_balance: float = config.INITIAL_SOL_BALANCE
        self.positions: Dict[str, Position] = {}
        self.closed_trades: List[dict] = []
        self.target_hit: bool = False
        self.paused: bool = False
        self.daily_loss_halted: bool = False
        self.consecutive_losses: int = 0
        self.consecutive_wins: int = 0
        self.cooldown_until: float = 0.0
        self.symbol_blacklist: Dict[str, float] = {}  # symbol_lower -> unblock_ts
        self.stats = {
            "tokens_seen": 0,
            "killed_rug": 0,
            "killed_bundle": 0,
            "killed_dev_watch": 0,
            "killed_wash": 0,
            "killed_chase": 0,
            "killed_recheck": 0,
            "killed_stale": 0,
            "killed_timeout": 0,
            "buys": 0,
            "wins": 0,
            "losses": 0,
            "dev_dumps_avoided": 0,
        }
        self._load_state()

    def _load_state(self) -> None:
        if not config.STATE_FILE.exists():
            return
        try:
            data = json.loads(config.STATE_FILE.read_text(encoding="utf-8"))
            self.sol_balance = float(data.get("sol_balance", config.INITIAL_SOL_BALANCE))
            self.stats.update(data.get("stats", {}))
            for mint, pos_data in data.get("positions", {}).items():
                self.positions[mint] = Position(**pos_data)
            self.closed_trades = data.get("closed_trades", [])[-50:]
        except Exception:
            pass

    def save_state(self) -> None:
        payload = {
            "sol_balance": round(self.sol_balance, 6),
            "stats": self.stats,
            "positions": {m: asdict(p) for m, p in self.positions.items()},
            "closed_trades": self.closed_trades[-50:],
            "updated_at": time.time(),
        }
        config.STATE_FILE.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def _log_trade(self, record: dict) -> None:
        with config.TRADES_LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")

    def compute_trade_size(self) -> float:
        mult = 1.25 if self.consecutive_wins >= 2 else 1.0
        sized = self.sol_balance * config.DYNAMIC_SIZING_PCT * mult
        return round(max(config.MIN_TRADE_SIZE_SOL, min(config.MAX_TRADE_SIZE_SOL, sized)), 4)

    @property
    def profit_factor(self) -> float:
        gross_win = sum(float(t.get("pnl_sol", 0)) for t in self.closed_trades if float(t.get("pnl_sol", 0)) > 0)
        gross_loss = abs(sum(float(t.get("pnl_sol", 0)) for t in self.closed_trades if float(t.get("pnl_sol", 0)) < 0))
        if gross_loss <= 0:
            return round(gross_win * 10.0, 2) if gross_win > 0 else 0.0
        return round(gross_win / gross_loss, 2)

    def is_symbol_blacklisted(self, symbol: str) -> bool:
        key = symbol.strip().lower()
        return time.time() < self.symbol_blacklist.get(key, 0.0)

    def can_buy(self, mint: str) -> bool:
        if self.target_hit or self.paused or self.daily_loss_halted:
            return False
        if time.time() < self.cooldown_until:
            return False
        if mint in self.positions:
            return False
        if len(self.positions) >= config.MAX_OPEN_POSITIONS:
            return False
        total_cost = self.compute_trade_size() + config.PRIORITY_FEE_SOL
        return self.sol_balance >= total_cost

    def check_daily_loss_halt(self) -> bool:
        """Trava novas compras se a perda diária bater DAILY_LOSS_HALT_PCT."""
        if self.daily_loss_halted:
            return True
        dd_pct = ((self.total_equity_sol - config.INITIAL_SOL_BALANCE) / config.INITIAL_SOL_BALANCE) * 100.0
        if dd_pct <= config.DAILY_LOSS_HALT_PCT:
            self.daily_loss_halted = True
            self.save_state()
            return True
        return False

    def liquidate_all(self, reason: str = "MANUAL_LIQUIDATE") -> List[dict]:
        """Fecha todas as posições abertas imediatamente."""
        results = []
        for mint in list(self.positions.keys()):
            pos = self.positions[mint]
            res = self.sell(mint, 1.0, pos.current_price_sol, reason)
            if res:
                results.append(res)
        self.save_state()
        return results

    def check_account_target(self) -> List[dict]:
        """Fecha todas as posições e trava lucro ao atingir a meta da conta."""
        if self.target_hit:
            return []
        target_sol = config.INITIAL_SOL_BALANCE * config.ACCOUNT_TARGET_MULTIPLIER
        if self.total_equity_sol >= target_sol:
            self.target_hit = True
            results = []
            for mint in list(self.positions.keys()):
                pos = self.positions[mint]
                res = self.sell(mint, 1.0, pos.current_price_sol, "ACCOUNT_TARGET")
                if res:
                    results.append(res)
            self.save_state()
            return results
        return []

    def buy(self, mint: str, symbol: str, dev_wallet: str, price_sol: float) -> Optional[Position]:
        if price_sol <= 0 or not self.can_buy(mint):
            return None

        sol_spend = self.compute_trade_size()
        # Aplica taxa Pump.fun + slippage na compra
        effective_sol = sol_spend * (1.0 - config.PUMP_FEE_PCT)
        effective_price = price_sol * (1.0 + config.SLIPPAGE_PCT)
        tokens_bought = effective_sol / effective_price

        self.sol_balance -= (sol_spend + config.PRIORITY_FEE_SOL)
        pos = Position(
            mint=mint,
            symbol=symbol,
            dev_wallet=dev_wallet,
            entry_price_sol=effective_price,
            current_price_sol=price_sol,
            peak_price_sol=price_sol,
            tokens_held=tokens_bought,
            invested_sol=sol_spend,
        )
        self.positions[mint] = pos
        self.stats["buys"] += 1
        self._log_trade({
            "event": "BUY",
            "ts": time.time(),
            "mint": mint,
            "symbol": symbol,
            "price_sol": effective_price,
            "sol_spent": sol_spend,
            "tokens": tokens_bought,
        })
        self.save_state()
        return pos

    def sell(self, mint: str, fraction: float, price_sol: float, reason: str) -> Optional[dict]:
        pos = self.positions.get(mint)
        if not pos or price_sol <= 0:
            return None

        fraction = max(0.0, min(1.0, fraction))
        tokens_to_sell = pos.tokens_held * fraction
        effective_price = price_sol * (1.0 - config.SLIPPAGE_PCT)
        gross_sol = tokens_to_sell * effective_price
        net_sol = max(0.0, gross_sol * (1.0 - config.PUMP_FEE_PCT) - config.PRIORITY_FEE_SOL)

        self.sol_balance += net_sol
        pos.realized_sol += net_sol
        pos.tokens_held -= tokens_to_sell

        is_full_close = fraction >= 0.999 or pos.tokens_held <= 1e-9
        pnl_sol = (pos.realized_sol + pos.current_value_sol) - pos.invested_sol
        pnl_pct = (pnl_sol / pos.invested_sol) * 100.0 if pos.invested_sol > 0 else 0.0

        record = {
            "event": "SELL_FULL" if is_full_close else "SELL_PARTIAL",
            "ts": time.time(),
            "mint": mint,
            "symbol": pos.symbol,
            "reason": reason,
            "net_sol": round(net_sol, 6),
            "pnl_sol": round(pnl_sol, 6),
            "pnl_pct": round(pnl_pct, 2),
        }
        self._log_trade(record)

        if is_full_close:
            del self.positions[mint]
            self.closed_trades.append(record)
            if pnl_sol >= 0:
                self.stats["wins"] += 1
                self.consecutive_losses = 0
                self.consecutive_wins += 1
            else:
                self.stats["losses"] += 1
                self.consecutive_wins = 0
                self.consecutive_losses += 1
                self.symbol_blacklist[pos.symbol.strip().lower()] = time.time() + 900.0  # 15 min anti-clone
                if self.consecutive_losses >= config.MAX_CONSECUTIVE_LOSSES:
                    self.cooldown_until = time.time() + config.LOSS_COOLDOWN_SECONDS
                    self.consecutive_losses = 0
            if reason == "DEV_DUMP":
                self.stats["dev_dumps_avoided"] += 1

        self.save_state()
        return record

    @property
    def total_equity_sol(self) -> float:
        open_val = sum(p.current_value_sol for p in self.positions.values())
        return self.sol_balance + open_val
