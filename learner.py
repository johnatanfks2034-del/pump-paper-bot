"""08 / ADAPTIVE BRAIN — Auto-aprendizado baseado nos resultados reais dos trades."""

from __future__ import annotations

import json
import time
from typing import List, Optional

import config


class AdaptiveBrain:
    """Analisa trades fechados e ajusta os parâmetros do bot automaticamente."""

    def __init__(self) -> None:
        self.learnings_file = config.DATA_DIR / f"{config.ACTIVE_PROFILE.lower()}_brain.json"
        is_turbo = config.ACTIVE_PROFILE == "TURBO"
        self.min_buy_sell_ratio: float = 1.05 if is_turbo else 1.40
        self.max_price_pump_pct: float = 80.0 if is_turbo else 45.0
        self.stagnation_seconds: int = 240      # 4 min sem subir +5% -> sai fora
        self.stagnation_min_pnl: float = 5.0
        self.tp1_pct: float = 40.0              # Realiza 50% em +40%
        self.trailing_stop_pct: float = 15.0    # Trailing stop mais justo após TP1
        self.last_review_count: int = 0
        self.history: List[dict] = []
        self._load()

    def _load(self) -> None:
        if not self.learnings_file.exists():
            return
        try:
            d = json.loads(self.learnings_file.read_text(encoding="utf-8"))
            self.min_buy_sell_ratio = float(d.get("min_buy_sell_ratio", self.min_buy_sell_ratio))
            self.max_price_pump_pct = float(d.get("max_price_pump_pct", self.max_price_pump_pct))
            self.tp1_pct = float(d.get("tp1_pct", self.tp1_pct))
            self.last_review_count = int(d.get("last_review_count", 0))
            self.history = d.get("history", [])[-20:]
        except Exception:
            pass

    def _save(self) -> None:
        payload = {
            "profile": config.ACTIVE_PROFILE,
            "min_buy_sell_ratio": round(self.min_buy_sell_ratio, 2),
            "max_price_pump_pct": round(self.max_price_pump_pct, 1),
            "tp1_pct": round(self.tp1_pct, 1),
            "dynamic_sizing_pct": round(config.DYNAMIC_SIZING_PCT, 3),
            "last_review_count": self.last_review_count,
            "history": self.history[-20:],
            "updated_at": time.time(),
        }
        self.learnings_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def review_and_adapt(self, closed_trades: List[dict]) -> Optional[str]:
        """Roda a cada 3 trades fechados e calibra os filtros automaticamente."""
        total = len(closed_trades)
        if total < 3 or (total - self.last_review_count) < 3:
            return None

        self.last_review_count = total
        recent = closed_trades[-5:]
        wins = sum(1 for t in recent if float(t.get("pnl_sol", 0)) > 0)
        losses = len(recent) - wins
        winrate = (wins / len(recent)) * 100.0
        avg_pnl = sum(float(t.get("pnl_pct", 0)) for t in recent) / len(recent)

        action = ""
        if winrate < 40.0 or avg_pnl < -8.0:
            # Modo defensivo: aperta filtros e reduz mão
            self.max_price_pump_pct = max(20.0, self.max_price_pump_pct - 10.0)
            self.min_buy_sell_ratio = min(2.2, self.min_buy_sell_ratio + 0.15)
            config.DYNAMIC_SIZING_PCT = max(0.05, config.DYNAMIC_SIZING_PCT - 0.02)
            action = (
                f"DEFENSIVO (WR {winrate:.0f}%, avg {avg_pnl:+.1f}%): "
                f"Anti-Chase->{self.max_price_pump_pct:.0f}%, BuyRatio->{self.min_buy_sell_ratio:.2f}x, "
                f"Sizer->{config.DYNAMIC_SIZING_PCT*100:.0f}%"
            )
        elif winrate >= 60.0 and avg_pnl > 5.0:
            # Modo expansão: aumenta mão gradualmente
            config.DYNAMIC_SIZING_PCT = min(0.15, config.DYNAMIC_SIZING_PCT + 0.01)
            action = (
                f"EXPANSÃO (WR {winrate:.0f}%, avg {avg_pnl:+.1f}%): "
                f"Mantendo filtros vencedores, Sizer->{config.DYNAMIC_SIZING_PCT*100:.0f}%"
            )
        else:
            action = f"ESTÁVEL (WR {winrate:.0f}%, avg {avg_pnl:+.1f}%): Mantendo parâmetros atuais"

        self.history.append({"ts": time.time(), "trades": total, "winrate": round(winrate, 1), "action": action})
        self._save()
        return action
