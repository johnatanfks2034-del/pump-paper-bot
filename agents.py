"""Os 7 Módulos (Agentes) do pipeline Pump.fun Paper Trading."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

import aiohttp

import config
from paper_broker import PaperBroker, Position


@dataclass
class TrackedToken:
    mint: str
    symbol: str
    name: str
    dev_wallet: str
    created_at: float = field(default_factory=time.time)
    last_trade_at: float = field(default_factory=time.time)
    initial_price_sol: float = 0.0
    prev_price_sol: float = 0.0
    last_price_sol: float = 0.0
    market_cap_sol: float = 0.0

    # Status dos 4 filtros: None = analisando, True = VERDE, False = VERMELHO
    f_rug: Optional[bool] = None
    f_bundle: Optional[bool] = None
    f_whales: Optional[bool] = None
    f_heat: Optional[bool] = None
    kill_reason: str = ""

    # Métricas acumuladas em tempo real
    bundle_tokens_bought: float = 0.0
    whale_wallets: Set[str] = field(default_factory=set)
    whale_sold: bool = False
    unique_buyers: Set[str] = field(default_factory=set)
    unique_traders: Set[str] = field(default_factory=set)
    trades: List[Tuple[float, str, float]] = field(default_factory=list)  # (ts, txType, solAmount)

    def ring_str(self) -> str:
        def dot(val: Optional[bool]) -> str:
            if val is True:
                return "[green]●[/green]"
            if val is False:
                return "[red]●[/red]"
            return "[yellow]○[/yellow]"
        return f"{dot(self.f_rug)}{dot(self.f_bundle)}{dot(self.f_whales)}{dot(self.f_heat)}"

    @property
    def is_killed(self) -> bool:
        return any(f is False for f in (self.f_rug, self.f_bundle, self.f_whales, self.f_heat))

    @property
    def is_all_green(self) -> bool:
        return all(f is True for f in (self.f_rug, self.f_bundle, self.f_whales, self.f_heat))


def extract_price_sol(event: dict) -> float:
    v_sol = float(event.get("vSolInBondingCurve") or 0)
    v_tok = float(event.get("vTokensInBondingCurve") or 0)
    if v_sol > 0 and v_tok > 0:
        return v_sol / v_tok
    sol_amt = float(event.get("solAmount") or 0)
    tok_amt = float(event.get("tokenAmount") or event.get("initialBuy") or 0)
    if sol_amt > 0 and tok_amt > 0:
        return sol_amt / tok_amt
    return 0.0


class SmartWalletRegistry:
    def __init__(self) -> None:
        self.wallets: Set[str] = set()
        self.reload()

    def reload(self) -> None:
        if not config.SMART_WALLETS_FILE.exists():
            return
        try:
            data = json.loads(config.SMART_WALLETS_FILE.read_text(encoding="utf-8"))
            self.wallets = {w.strip() for w in data.get("wallets", []) if isinstance(w, str) and w.strip()}
        except Exception:
            self.wallets = set()


# 02 / RUG AGENT
async def run_rug_check(session: aiohttp.ClientSession, token: TrackedToken, initial_dev_sol: float) -> None:
    if initial_dev_sol > config.MAX_DEV_INITIAL_BUY_SOL:
        token.f_rug = False
        token.kill_reason = f"RUG: dev buy {initial_dev_sol:.1f} SOL"
        return

    # Consulta gratuita no RugCheck (com fallback permissivo se o token acabou de nascer e ainda não indexou)
    url = config.RUGCHECK_API_URL.format(mint=token.mint)
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=4)) as resp:
            if resp.status == 200:
                data = await resp.json()
                score = data.get("score")
                risks = data.get("risks") or []
                # Ignora falsos positivos normais de tokens recém-nascidos na bonding curve do Pump.fun
                ignored_pump_risks = {"low liquidity", "single holder ownership"}
                danger_risks = [
                    r for r in risks
                    if str(r.get("level", "")).lower() == "danger"
                    and str(r.get("name", "")).strip().lower() not in ignored_pump_risks
                ]
                if danger_risks:
                    token.f_rug = False
                    token.kill_reason = f"RUG: {danger_risks[0].get('name', 'danger')}"
                    return
                if isinstance(score, (int, float)) and score > config.MAX_RUGCHECK_SCORE:
                    token.f_rug = False
                    token.kill_reason = f"RUG: score {score}"
                    return
    except Exception:
        pass

    # Pump.fun nativamente trava liquidez na bonding curve e revoga mint/freeze até migrar
    token.f_rug = True


# 03 / BUNDLE AGENT (Trench.bot Block-0 Bundle Check gratuito)
async def run_trenchbot_bundle_check(session: aiohttp.ClientSession, token: TrackedToken) -> None:
    url = config.TRENCHBOT_API_URL.format(mint=token.mint)
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=4)) as resp:
            if resp.status == 200:
                data = await resp.json()
                bundled_pct = float(data.get("total_percentage_bundled") or 0)
                if bundled_pct > config.MAX_BUNDLE_SUPPLY_PCT:
                    token.f_bundle = False
                    token.kill_reason = f"TRENCH.BOT BUNDLE: {bundled_pct:.1f}% block-0"
                    return
                if bundled_pct > 0:
                    token.f_bundle = True
    except Exception:
        pass


# 03 / BUNDLE AGENT
def update_bundle_filter(token: TrackedToken, event: dict) -> None:
    age = time.time() - token.created_at
    tx_type = str(event.get("txType", "")).lower()
    tok_amt = float(event.get("tokenAmount") or event.get("initialBuy") or 0)

    if age <= config.BUNDLE_WINDOW_SECONDS and tx_type in ("buy", "create"):
        token.bundle_tokens_bought += tok_amt
        pct = (token.bundle_tokens_bought / config.TOTAL_PUMP_SUPPLY) * 100.0
        if pct > config.MAX_BUNDLE_SUPPLY_PCT:
            token.f_bundle = False
            token.kill_reason = f"BUNDLE: {pct:.1f}% sniped"
            return

    if age > config.BUNDLE_WINDOW_SECONDS and token.f_bundle is None:
        pct = (token.bundle_tokens_bought / config.TOTAL_PUMP_SUPPLY) * 100.0
        if pct <= config.MAX_BUNDLE_SUPPLY_PCT:
            token.f_bundle = True
        else:
            token.f_bundle = False
            token.kill_reason = f"BUNDLE: {pct:.1f}% sniped"


# 04 / WHALES AGENT (com RECHECK de venda de baleia)
def update_whales_filter(token: TrackedToken, event: dict, registry: SmartWalletRegistry) -> None:
    tx_type = str(event.get("txType", "")).lower()
    trader = str(event.get("traderPublicKey") or "")
    if not trader or trader == token.dev_wallet:
        return

    # RECHECK: se uma baleia que já tinha entrado começou a vender, sinaliza saída
    if tx_type == "sell" and trader in token.whale_wallets:
        token.whale_sold = True
        return

    if tx_type != "buy":
        return

    sol_amt = float(event.get("solAmount") or 0)
    is_smart = trader in registry.wallets
    is_big_buyer = (not config.STRICT_SMART_WALLETS_ONLY) and (sol_amt >= config.WHALE_MIN_BUY_SOL)

    if is_smart or is_big_buyer:
        token.whale_wallets.add(trader)

    if len(token.whale_wallets) >= config.MIN_WHALES_COUNT:
        token.f_whales = True


# DEV WATCH PRÉ-COMPRA
def check_dev_watch_pre_buy(token: TrackedToken, event: dict) -> bool:
    if not config.PRE_BUY_DEV_WATCH:
        return False
    trader = str(event.get("traderPublicKey") or "")
    tx_type = str(event.get("txType", "")).lower()
    if trader and trader == token.dev_wallet and tx_type == "sell":
        token.f_rug = False
        token.kill_reason = "DEV WATCH: dev vendeu antes da compra"
        return True
    return False


# 05 / HEAT AGENT (com filtro Anti-Wash Trading)
def update_heat_filter(token: TrackedToken, event: dict) -> None:
    now = time.time()
    tx_type = str(event.get("txType", "")).lower()
    sol_amt = float(event.get("solAmount") or 0)
    trader = str(event.get("traderPublicKey") or "")

    token.trades.append((now, tx_type, sol_amt))
    if trader:
        token.unique_traders.add(trader)
        if tx_type == "buy":
            token.unique_buyers.add(trader)

    # Mantém janela dos últimos 5 minutos
    cutoff = now - 300.0
    token.trades = [t for t in token.trades if t[0] >= cutoff]

    # Anti-Wash Trading: muitos trades concentrados em pouquíssimas carteiras
    if len(token.trades) >= 8:
        ratio = len(token.unique_traders) / len(token.trades)
        if ratio < config.MAX_WASH_TRADE_RATIO:
            token.f_heat = False
            token.kill_reason = f"WASH TRADE: {len(token.unique_traders)} carteiras / {len(token.trades)} trades"
            return

    total_vol = sum(t[2] for t in token.trades)
    if total_vol >= config.HEAT_MIN_VOLUME_SOL and len(token.unique_buyers) >= config.HEAT_MIN_UNIQUE_BUYERS:
        # Checa aceleração comparando metade recente vs metade anterior (se já tiver >= 15s)
        age = now - token.created_at
        if age >= 15.0:
            mid = now - min(age / 2.0, 60.0)
            early_vol = sum(t[2] for t in token.trades if t[0] < mid)
            recent_vol = sum(t[2] for t in token.trades if t[0] >= mid)
            if early_vol <= 0 or (recent_vol / max(early_vol, 0.2)) >= (config.HEAT_VOLUME_MULTIPLIER / 2.0):
                token.f_heat = True


# 06 / CHIEF AGENT (com Anti-Chase + RECHECK de Whales)
def evaluate_chief(token: TrackedToken, broker: PaperBroker) -> Optional[Position]:
    if token.is_killed or not token.is_all_green:
        return None
    if token.last_price_sol <= 0:
        return None

    # SOBREVIVÊNCIA MÍNIMA: evita 1-block rugs que despejam nos primeiros 30-45s
    if (time.time() - token.created_at) < config.MIN_TOKEN_AGE_SECONDS:
        return None

    # QUOTE FRESHNESS GATE: bloqueia entrada se último preço tem > 15s de atraso
    if (time.time() - token.last_trade_at) > config.MAX_QUOTE_AGE_SECONDS:
        token.f_heat = False
        token.kill_reason = f"STALE QUOTE: >{int(config.MAX_QUOTE_AGE_SECONDS)}s sem trade"
        broker.stats["killed_stale"] = broker.stats.get("killed_stale", 0) + 1
        return None

    # RECHECK: cancela entrada se alguma baleia já começou a despejar
    if token.whale_sold:
        token.f_whales = False
        token.kill_reason = "RECHECK: whale começou a vender"
        broker.stats["killed_recheck"] = broker.stats.get("killed_recheck", 0) + 1
        return None

    # CONFIRMAÇÃO 2 TICKS: só entra se o preço não estiver caindo no último poll (4s)
    if token.prev_price_sol > 0 and token.last_price_sol < token.prev_price_sol:
        return None

    # ANTI-CHASE: não compra se já subiu demais antes da entrada
    if token.initial_price_sol > 0:
        pump_pct = ((token.last_price_sol - token.initial_price_sol) / token.initial_price_sol) * 100.0
        if pump_pct > config.MAX_PRICE_PUMP_PCT:
            token.f_heat = False
            token.kill_reason = f"ANTI-CHASE: já subiu +{pump_pct:.0f}%"
            broker.stats["killed_chase"] = broker.stats.get("killed_chase", 0) + 1
            return None

    return broker.buy(
        mint=token.mint,
        symbol=token.symbol,
        dev_wallet=token.dev_wallet,
        price_sol=token.last_price_sol,
    )


# 07 / EXIT GUARD AGENT
def run_exit_guard(pos: Position, event: dict, broker: PaperBroker) -> Optional[dict]:
    price = extract_price_sol(event)
    if price > 0:
        pos.current_price_sol = price
        if price > pos.peak_price_sol:
            pos.peak_price_sol = price

    trader = str(event.get("traderPublicKey") or "")
    tx_type = str(event.get("txType", "")).lower()

    # 1. Emergência: Dev começou a vender
    if config.DEV_DUMP_EXIT and trader == pos.dev_wallet and tx_type == "sell":
        return broker.sell(pos.mint, 1.0, pos.current_price_sol, "DEV_DUMP")

    # 2. Take Profit 1 (MOONSHOT: +100% vende 50% | Outros: +30% vende 30%)
    if not pos.tp1_hit and pos.pnl_pct >= config.TAKE_PROFIT_1_PCT:
        pos.tp1_hit = True
        frac = 0.5 if config.ACTIVE_PROFILE == "MOONSHOT" else 0.3
        return broker.sell(pos.mint, frac, pos.current_price_sol, "TP1_2X" if frac == 0.5 else "TP1_30PCT")

    # 2.5. Take Profit 2 (MOONSHOT: +900% [10x!] vende 50% | Outros: +80% vende 43%)
    if pos.tp1_hit and not pos.tp2_hit and pos.pnl_pct >= config.TAKE_PROFIT_2_PCT:
        pos.tp2_hit = True
        frac = 0.5 if config.ACTIVE_PROFILE == "MOONSHOT" else 0.43
        return broker.sell(pos.mint, frac, pos.current_price_sol, "TP2_10X" if frac == 0.5 else "TP2_80PCT")

    # 3. Trailing Stop após TP1 (MOONSHOT: largo -35% | Outros: -15%, -10% pós-TP2)
    trail_limit = config.TRAILING_STOP_PCT if config.ACTIVE_PROFILE == "MOONSHOT" else (10.0 if pos.tp2_hit else config.TRAILING_STOP_PCT)
    if pos.tp1_hit and pos.drawdown_from_peak_pct <= -trail_limit:
        return broker.sell(pos.mint, 1.0, pos.current_price_sol, "TRAILING_STOP")

    # 3.5. Breakeven Stop: se já bateu +15% de pico e voltou para <= 0%, sai no zero-a-zero
    peak_pnl_pct = ((pos.peak_price_sol - pos.entry_price_sol) / pos.entry_price_sol) * 100.0 if pos.entry_price_sol > 0 else 0.0
    if not pos.tp1_hit and peak_pnl_pct >= config.BREAKEVEN_TRIGGER_PCT and pos.pnl_pct <= 0.0:
        return broker.sell(pos.mint, 1.0, pos.current_price_sol, "BREAKEVEN_EXIT")

    # 4. Stop Loss rígido
    if pos.pnl_pct <= config.STOP_LOSS_PCT:
        return broker.sell(pos.mint, 1.0, pos.current_price_sol, "STOP_LOSS")

    # 5. Stagnation Exit (moeda morta após 4 min sem subir +5%)
    age = time.time() - pos.opened_at
    if not pos.tp1_hit and age >= config.STAGNATION_SECONDS and pos.pnl_pct < config.STAGNATION_MIN_PNL_PCT:
        return broker.sell(pos.mint, 1.0, pos.current_price_sol, "STAGNATION_EXIT")

    # 6. Timeout máximo (desligado na Moonbag do MOONSHOT após TP1 para poder segurar até 10x+)
    if age >= config.MAX_HOLD_SECONDS and not (config.ACTIVE_PROFILE == "MOONSHOT" and pos.tp1_hit):
        return broker.sell(pos.mint, 1.0, pos.current_price_sol, "TIMEOUT")

    return None
