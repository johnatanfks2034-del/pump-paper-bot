"""Orquestrador principal do Bot Paper Trading Pump.fun (7 Módulos)."""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import time
from collections import deque
from typing import Dict

import aiohttp
from aiohttp import web
import websockets
from rich.console import Console
from rich.layout import Layout
from rich.live import Live
from rich.panel import Panel
from rich.table import Table

import config
from agents import (
    SmartWalletRegistry,
    TrackedToken,
    check_dev_watch_pre_buy,
    evaluate_chief,
    extract_price_sol,
    run_exit_guard,
    run_rug_check,
    run_trenchbot_bundle_check,
    update_bundle_filter,
    update_heat_filter,
    update_whales_filter,
)
from learner import AdaptiveBrain
from paper_broker import PaperBroker

console = Console()


class PumpPaperBot:
    def __init__(self) -> None:
        self.broker = PaperBroker()
        self.brain = AdaptiveBrain()
        self.registry = SmartWalletRegistry()
        self.tracked: Dict[str, TrackedToken] = {}
        self.events_log: deque[str] = deque(maxlen=14)
        self.plain_logs: deque[str] = deque(maxlen=30)
        self.ws = None
        self.sol_crash_shield: bool = False
        self.started_at = time.time()

    def log(self, msg: str) -> None:
        ts = time.strftime("%H:%M:%S")
        self.events_log.append(f"[dim]{ts}[/dim] {msg}")
        clean = re.sub(r"\[/?[^\]]+\]", "", msg)
        self.plain_logs.append(f"{ts}  {clean}")

    async def notify_webhook(self, session: aiohttp.ClientSession, text: str) -> None:
        if not config.DISCORD_WEBHOOK_URL:
            return
        try:
            await session.post(
                config.DISCORD_WEBHOOK_URL,
                json={"content": f"[{config.ACTIVE_PROFILE}] {text}"},
                timeout=aiohttp.ClientTimeout(total=4),
            )
        except Exception:
            pass

    def get_web_state(self) -> dict:
        sorted_tokens = sorted(self.tracked.values(), key=lambda t: t.created_at, reverse=True)[:24]
        return {
            "profile": config.ACTIVE_PROFILE,
            "initial_sol": config.INITIAL_SOL_BALANCE,
            "sol_balance": self.broker.sol_balance,
            "total_equity_sol": self.broker.total_equity_sol,
            "target_hit": self.broker.target_hit,
            "target_mult": config.ACCOUNT_TARGET_MULTIPLIER,
            "paused": self.broker.paused,
            "daily_loss_halted": self.broker.daily_loss_halted,
            "daily_loss_limit_pct": config.DAILY_LOSS_HALT_PCT,
            "sol_shield": self.sol_crash_shield,
            "profit_factor": self.broker.profit_factor,
            "win_streak": self.broker.consecutive_wins,
            "max_open": config.MAX_OPEN_POSITIONS,
            "stats": self.broker.stats,
            "tracked": [
                {
                    "mint": t.mint,
                    "symbol": t.symbol,
                    "source": t.name if t.name in ("GRADUATED", "DEX_PAID", "DEX_TOP", "DEX_BOOST", "GECKO_TREND") else "PUMP",
                    "f_rug": t.f_rug,
                    "f_bundle": t.f_bundle,
                    "f_whales": t.f_whales,
                    "f_heat": t.f_heat,
                    "whales": len(t.whale_wallets),
                    "buyers": len(t.unique_buyers),
                    "vol_sol": round(sum(x[2] for x in t.trades), 3),
                    "mcap_sol": round(t.market_cap_sol, 2),
                }
                for t in sorted_tokens
            ],
            "positions": [
                {
                    "mint": p.mint,
                    "symbol": p.symbol,
                    "pnl_pct": round(p.pnl_pct, 2),
                    "current_value_sol": round(p.current_value_sol, 5),
                    "tp1_hit": p.tp1_hit,
                }
                for p in self.broker.positions.values()
            ],
            "closed_trades": self.broker.closed_trades[-10:],
            "logs": list(self.plain_logs),
        }

    async def start_web_server(self, port: int = 8765) -> None:
        app = web.Application()
        html_path = config.BASE_DIR / "dashboard.html"

        async def handle_index(_request: web.Request) -> web.Response:
            return web.Response(text=html_path.read_text(encoding="utf-8"), content_type="text/html")

        async def handle_state(_request: web.Request) -> web.Response:
            return web.json_response(self.get_web_state())

        async def handle_pause(_request: web.Request) -> web.Response:
            self.broker.paused = not self.broker.paused
            st = "PAUSADO" if self.broker.paused else "ATIVO"
            self.log(f"[yellow]CONTROLE MANUAL: Novas entradas -> {st}[/yellow]")
            return web.json_response({"paused": self.broker.paused})

        async def handle_liquidate(_request: web.Request) -> web.Response:
            closed = self.broker.liquidate_all("MANUAL_LIQUIDATE")
            self.log(f"[red]LIQUIDATE ALL: {len(closed)} posição(ões) fechada(s) manualmente[/red]")
            return web.json_response({"closed": len(closed)})

        async def handle_health(_request: web.Request) -> web.Response:
            return web.json_response({"status": "ok", "profile": config.ACTIVE_PROFILE})

        app.router.add_get("/", handle_index)
        app.router.add_get("/health", handle_health)
        app.router.add_get("/api/state", handle_state)
        app.router.add_post("/api/pause", handle_pause)
        app.router.add_post("/api/liquidate", handle_liquidate)
        runner = web.AppRunner(app)
        await runner.setup()
        host = os.environ.get("HOST", "0.0.0.0")
        site = web.TCPSite(runner, host, port)
        await site.start()
        self.log(f"[cyan]Dashboard visual ativo em http://{host}:{port}[/cyan]")

    async def subscribe_token(self, mint: str) -> None:
        if self.ws is None:
            return
        try:
            await self.ws.send(json.dumps({"method": "subscribeTokenTrade", "keys": [mint]}))
        except Exception:
            pass

    async def unsubscribe_token(self, mint: str) -> None:
        if self.ws is None:
            return
        try:
            await self.ws.send(json.dumps({"method": "unsubscribeTokenTrade", "keys": [mint]}))
        except Exception:
            pass

    async def handle_new_token(self, session: aiohttp.ClientSession, event: dict) -> None:
        mint = str(event.get("mint") or "")
        if not mint or mint in self.tracked or mint in self.broker.positions:
            return

        self.broker.stats["tokens_seen"] += 1

        # Mantém limite de tokens rastreados
        if len(self.tracked) >= config.MAX_TRACKED_TOKENS:
            oldest_mint = min(self.tracked, key=lambda m: self.tracked[m].created_at)
            del self.tracked[oldest_mint]
            await self.unsubscribe_token(oldest_mint)

        symbol = str(event.get("symbol") or "???")[:10]
        name = str(event.get("name") or "")[:20]
        dev_wallet = str(event.get("traderPublicKey") or "")
        price = extract_price_sol(event)
        initial_dev_sol = float(event.get("solAmount") or 0)

        token = TrackedToken(
            mint=mint,
            symbol=symbol,
            name=name,
            dev_wallet=dev_wallet,
            initial_price_sol=price,
            last_price_sol=price,
            market_cap_sol=float(event.get("marketCapSol") or 0),
        )
        token.bundle_tokens_bought = float(event.get("initialBuy") or 0)
        self.tracked[mint] = token
        await self.subscribe_token(mint)

        # Dispara filtro 02 / RUG + 03 / TRENCH.BOT BUNDLE em paralelo
        asyncio.create_task(self._check_rug_async(session, token, initial_dev_sol))
        asyncio.create_task(self._check_trenchbot_async(session, token))

    async def _check_trenchbot_async(self, session: aiohttp.ClientSession, token: TrackedToken) -> None:
        await asyncio.sleep(6)  # aguarda 6s para o Trench.bot indexar o bloco 0
        if token.mint not in self.tracked:
            return
        await run_trenchbot_bundle_check(session, token)
        if token.f_bundle is False:
            self.broker.stats["killed_bundle"] += 1
            self.log(f"[red]KILL[/red] ${token.symbol} — {token.kill_reason}")
            self.tracked.pop(token.mint, None)
            await self.unsubscribe_token(token.mint)

    async def _check_rug_async(self, session: aiohttp.ClientSession, token: TrackedToken, dev_sol: float) -> None:
        await run_rug_check(session, token, dev_sol)
        if token.f_rug is False:
            self.broker.stats["killed_rug"] += 1
            self.log(f"[red]KILL[/red] ${token.symbol} — {token.kill_reason}")
            self.tracked.pop(token.mint, None)
            await self.unsubscribe_token(token.mint)

    async def handle_trade(self, event: dict) -> None:
        mint = str(event.get("mint") or "")
        if not mint:
            return

        # 07 / EXIT GUARD se já estamos posicionados
        if mint in self.broker.positions:
            pos = self.broker.positions[mint]
            res = run_exit_guard(pos, event, self.broker)
            if res:
                color = "green" if res["pnl_sol"] >= 0 else "red"
                self.log(
                    f"[{color}]{res['event']}[/{color}] ${res['symbol']} ({res['reason']}) "
                    f"PnL: {res['pnl_pct']:+.1f}% ({res['pnl_sol']:+.4f} SOL)"
                )
                if mint not in self.broker.positions:
                    await self.unsubscribe_token(mint)

            # Verifica Meta da Conta (Account Target Exit) e Daily Loss Halt
            target_closes = self.broker.check_account_target()
            if target_closes:
                self.log(
                    f"[bold cyan]ACCOUNT TARGET {config.ACCOUNT_TARGET_MULTIPLIER:.1f}x ATINGIDO![/bold cyan] "
                    f"Todas as posições fechadas com lucro travado."
                )
            if not self.broker.daily_loss_halted and self.broker.check_daily_loss_halt():
                self.log(
                    f"[bold red]DAILY LOSS HALT ({config.DAILY_LOSS_HALT_PCT:.0f}%) ATIVADO![/bold red] "
                    f"Novas entradas bloqueadas."
                )
            return

        token = self.tracked.get(mint)
        if not token:
            return

        price = extract_price_sol(event)
        if price > 0:
            token.last_price_sol = price
            token.last_trade_at = time.time()
        if event.get("marketCapSol"):
            token.market_cap_sol = float(event["marketCapSol"])

        # DEV WATCH pré-compra: se o dev vender cedo, mata imediatamente
        if check_dev_watch_pre_buy(token, event):
            self.broker.stats["killed_dev_watch"] = self.broker.stats.get("killed_dev_watch", 0) + 1
            self.log(f"[red]KILL[/red] ${token.symbol} — {token.kill_reason}")
            self.tracked.pop(mint, None)
            await self.unsubscribe_token(mint)
            return

        # Atualiza filtros 03 / BUNDLE, 04 / WHALES e 05 / HEAT
        update_bundle_filter(token, event)
        if token.f_bundle is False:
            self.broker.stats["killed_bundle"] += 1
            self.log(f"[red]KILL[/red] ${token.symbol} — {token.kill_reason}")
            self.tracked.pop(mint, None)
            await self.unsubscribe_token(mint)
            return

        update_whales_filter(token, event, self.registry)
        update_heat_filter(token, event)
        if token.f_heat is False:
            self.broker.stats["killed_wash"] = self.broker.stats.get("killed_wash", 0) + 1
            self.log(f"[red]KILL[/red] ${token.symbol} — {token.kill_reason}")
            self.tracked.pop(mint, None)
            await self.unsubscribe_token(mint)
            return

        # 06 / CHIEF decide compra (com Anti-Chase e RECHECK)
        pos = evaluate_chief(token, self.broker)
        if pos:
            self.log(
                f"[bold green]BUY[/bold green] ${pos.symbol} @ {pos.entry_price_sol:.9f} SOL "
                f"(4/4 VERDE | Investido: {pos.invested_sol:.2f} SOL)"
            )
            self.tracked.pop(mint, None)
        elif token.is_killed and token.kill_reason:
            self.log(f"[red]KILL[/red] ${token.symbol} — {token.kill_reason}")
            self.tracked.pop(mint, None)
            await self.unsubscribe_token(mint)

    async def geckoterminal_and_sol_shield_loop(self, session: aiohttp.ClientSession) -> None:
        """SCOUT gratuito GeckoTerminal Trending Solana + Escudo Macro SOL/USD."""
        seen_gecko: set[str] = set()
        while True:
            # 1. SOL/USD Macro Flash-Crash Shield
            try:
                async with session.get(
                    "https://api.dexscreener.com/tokens/v1/solana/So11111111111111111111111111111111111111112",
                    timeout=aiohttp.ClientTimeout(total=6),
                ) as resp:
                    if resp.status == 200:
                        pairs = await resp.json()
                        if isinstance(pairs, list) and pairs:
                            sol_chg = float((pairs[0].get("priceChange") or {}).get("m5") or 0)
                            was_active = self.sol_crash_shield
                            self.sol_crash_shield = sol_chg <= -1.5
                            if self.sol_crash_shield and not was_active:
                                self.log(f"[bold red]SOL SHIELD ATIVO[/bold red] SOL {sol_chg:.2f}% em 5m — pausando compras")
                            elif not self.sol_crash_shield and was_active:
                                self.log("[green]SOL SHIELD DESATIVADO[/green] SOL estabilizou")
            except Exception:
                pass

            # 2. GeckoTerminal Trending Solana Pools (volume orgânico real)
            try:
                async with session.get(
                    "https://api.geckoterminal.com/api/v2/networks/solana/trending_pools?page=1",
                    headers={"Accept": "application/json"},
                    timeout=aiohttp.ClientTimeout(total=6),
                ) as resp:
                    if resp.status == 200:
                        payload = await resp.json()
                        for pool in (payload.get("data") or [])[:12]:
                            rel = (pool.get("relationships") or {}).get("base_token") or {}
                            tid = str((rel.get("data") or {}).get("id") or "")
                            if not tid.startswith("solana_"):
                                continue
                            mint = tid.replace("solana_", "", 1)
                            if not mint or mint in seen_gecko or mint in self.tracked or mint in self.broker.positions:
                                continue
                            seen_gecko.add(mint)
                            if len(seen_gecko) > 400:
                                seen_gecko.clear()
                            self.broker.stats["tokens_seen"] += 1
                            token = TrackedToken(
                                mint=mint,
                                symbol=mint[:6],
                                name="GECKO_TREND",
                                dev_wallet="",
                                created_at=time.time() - 60.0,
                                f_bundle=True,
                            )
                            self.tracked[mint] = token
                            asyncio.create_task(self._check_rug_async(session, token, 0.0))
            except Exception:
                pass
            await asyncio.sleep(30)

    async def dexscreener_boosts_scout(self, session: aiohttp.ClientSession) -> None:
        """SCOUT secundário gratuito: injeta tokens Solana em destaque (Boosts + DEX Paid Profiles)."""
        seen_boosts: set[str] = set()
        endpoints = [
            ("DEX_BOOST", "https://api.dexscreener.com/token-boosts/latest/v1"),
            ("DEX_TOP", "https://api.dexscreener.com/token-boosts/top/v1"),
            ("DEX_PAID", "https://api.dexscreener.com/token-profiles/latest/v1"),
        ]
        while True:
            for tag, url in endpoints:
                try:
                    async with session.get(url, timeout=aiohttp.ClientTimeout(total=6)) as resp:
                        if resp.status == 200:
                            items = await resp.json()
                            if isinstance(items, list):
                                for item in items:
                                    if item.get("chainId") != "solana":
                                        continue
                                    mint = str(item.get("tokenAddress") or "")
                                    if not mint or mint in seen_boosts or mint in self.tracked or mint in self.broker.positions:
                                        continue
                                    seen_boosts.add(mint)
                                    if len(seen_boosts) > 600:
                                        seen_boosts.clear()

                                    self.broker.stats["tokens_seen"] += 1
                                    token = TrackedToken(
                                        mint=mint,
                                        symbol=mint[:6],
                                        name=tag,
                                        dev_wallet="",
                                        created_at=time.time() - 60.0,
                                        f_bundle=True,
                                    )
                                    self.tracked[mint] = token
                                    asyncio.create_task(self._check_rug_async(session, token, 0.0))
                except Exception:
                    pass
            await asyncio.sleep(20)

    async def dexscreener_poll_loop(self, session: aiohttp.ClientSession) -> None:
        """Poller 100% gratuito via DexScreener (até 30 mints/req) para preço, volume e trades 5m."""
        while True:
            await asyncio.sleep(4)
            mints = list(set(list(self.broker.positions.keys()) + list(self.tracked.keys())))
            if not mints:
                continue

            # Processa em lotes de até 28 mints por requisição
            for i in range(0, len(mints), 28):
                batch = mints[i:i + 28]
                url = f"https://api.dexscreener.com/tokens/v1/solana/{','.join(batch)}"
                try:
                    async with session.get(url, timeout=aiohttp.ClientTimeout(total=6)) as resp:
                        if resp.status != 200:
                            continue
                        pairs = await resp.json()
                        if not isinstance(pairs, list):
                            continue
                except Exception:
                    continue

                # Mantém o par com maior liquidez/volume por mint
                best_by_mint: Dict[str, dict] = {}
                for p in pairs:
                    base = p.get("baseToken") or {}
                    m = base.get("address")
                    if not m:
                        continue
                    vol = float((p.get("volume") or {}).get("m5") or 0)
                    prev = best_by_mint.get(m)
                    if not prev or vol > float((prev.get("volume") or {}).get("m5") or 0):
                        best_by_mint[m] = p

                now = time.time()
                bought_this_batch = False
                for m, p in best_by_mint.items():
                    price_sol = float(p.get("priceNative") or 0)
                    price_usd = float(p.get("priceUsd") or 0)
                    sol_usd = (price_usd / price_sol) if (price_sol > 0 and price_usd > 0) else 150.0
                    vol_m5_usd = float((p.get("volume") or {}).get("m5") or 0)
                    vol_h1_usd = float((p.get("volume") or {}).get("h1") or 0)
                    vol_m5_sol = vol_m5_usd / max(sol_usd, 1.0)
                    txns_m5 = (p.get("txns") or {}).get("m5") or {}
                    buys_m5 = int(txns_m5.get("buys") or 0)
                    sells_m5 = int(txns_m5.get("sells") or 0)
                    chg_m5 = float((p.get("priceChange") or {}).get("m5") or 0)
                    chg_h1 = float((p.get("priceChange") or {}).get("h1") or 0)

                    # 1. Atualiza posições abertas (07 / EXIT GUARD)
                    if m in self.broker.positions and price_sol > 0:
                        pos = self.broker.positions[m]
                        fake_ev = {"vSolInBondingCurve": price_sol, "vTokensInBondingCurve": 1.0}
                        res = run_exit_guard(pos, fake_ev, self.broker)
                        if res:
                            color = "green" if res["pnl_sol"] >= 0 else "red"
                            self.log(
                                f"[{color}]{res['event']}[/{color}] ${res['symbol']} ({res['reason']}) "
                                f"PnL: {res['pnl_pct']:+.1f}% ({res['pnl_sol']:+.4f} SOL)"
                            )
                            brain_msg = self.brain.review_and_adapt(self.broker.closed_trades)
                            if brain_msg:
                                self.log(f"[bold cyan]BRAIN[/bold cyan] {brain_msg}")
                        target_closes = self.broker.check_account_target()
                        if target_closes:
                            self.log(f"[bold cyan]ACCOUNT TARGET {config.ACCOUNT_TARGET_MULTIPLIER:.1f}x ATINGIDO![/bold cyan]")
                        if not self.broker.daily_loss_halted and self.broker.check_daily_loss_halt():
                            self.log(f"[bold red]DAILY LOSS HALT ({config.DAILY_LOSS_HALT_PCT:.0f}%) ATIVADO![/bold red]")
                        continue

                    # 2. Atualiza tokens monitorados (BUNDLE, WHALES, HEAT, CHIEF)
                    token = self.tracked.get(m)
                    if not token:
                        continue

                    if price_sol > 0:
                        base_sym = (p.get("baseToken") or {}).get("symbol")
                        if base_sym and (token.symbol == token.mint[:6] or token.symbol == "???"):
                            token.symbol = str(base_sym)[:10]
                        if token.initial_price_sol <= 0:
                            token.initial_price_sol = price_sol
                        if token.last_price_sol > 0:
                            token.prev_price_sol = token.last_price_sol
                        token.last_price_sol = price_sol
                        token.last_trade_at = now

                    # Atualiza métricas visíveis no radar
                    token.trades = [(now, "buy", vol_m5_sol)] if vol_m5_sol > 0 else []
                    token.unique_buyers = {f"b{k}" for k in range(buys_m5)}

                    # 03 / BUNDLE: valida concentração inicial após 8s
                    if (now - token.created_at) >= config.BUNDLE_WINDOW_SECONDS and token.f_bundle is None:
                        pct = (token.bundle_tokens_bought / config.TOTAL_PUMP_SUPPLY) * 100.0
                        if pct <= config.MAX_BUNDLE_SUPPLY_PCT:
                            token.f_bundle = True
                        else:
                            token.f_bundle = False
                            self.broker.stats["killed_bundle"] += 1
                            self.log(f"[red]KILL[/red] ${token.symbol} — BUNDLE: {pct:.1f}% sniped")
                            self.tracked.pop(m, None)
                            continue

                    # 04 / WHALES: estima entradas fortes pelo volume médio por compra
                    avg_buy_sol = (vol_m5_sol / max(buys_m5 + sells_m5, 1)) if (buys_m5 + sells_m5) > 0 else 0.0
                    est_whales = int(vol_m5_sol / max(config.WHALE_MIN_BUY_SOL, 0.1)) if avg_buy_sol >= (config.WHALE_MIN_BUY_SOL * 0.5) else 0
                    token.whale_wallets = {f"w{k}" for k in range(min(est_whales, 10))}
                    if len(token.whale_wallets) >= config.MIN_WHALES_COUNT:
                        token.f_whales = True

                    # Filtro Pair Age < 6h (foca apenas em runners novos, ignora moedas velhas)
                    pair_created_ms = float(p.get("pairCreatedAt") or 0)
                    if pair_created_ms > 0:
                        pair_age_h = (now - (pair_created_ms / 1000.0)) / 3600.0
                        if pair_age_h > config.MAX_PAIR_AGE_HOURS:
                            self.tracked.pop(m, None)
                            continue

                    # 05 / HEAT + Socials + Breakout MCap + Anti-Faca Caindo + Buy/Sell Pressure + Anti-Chase
                    liq_usd = float((p.get("liquidity") or {}).get("usd") or 0)
                    fdv_usd = float(p.get("fdv") or p.get("marketCap") or 0)
                    mcap_sol_live = (fdv_usd / max(sol_usd, 1.0)) if fdv_usd > 0 else token.market_cap_sol
                    token.market_cap_sol = mcap_sol_live

                    info = p.get("info") or {}
                    socials = info.get("socials") or []
                    has_socials = bool(socials or info.get("websites"))
                    has_twitter = any(str(s.get("type", "")).lower() == "twitter" for s in socials if isinstance(s, dict))
                    bad_sym = token.symbol.strip().lower() in {"???", "test", "rug", "scam", "fake"}

                    is_verified_src = token.name in ("GRADUATED", "DEX_PAID", "DEX_TOP", "DEX_BOOST", "GECKO_TREND")
                    min_vol_req = config.HEAT_MIN_VOLUME_SOL if is_verified_src else (config.HEAT_MIN_VOLUME_SOL * 2.5)
                    if config.PULLBACK_MODE:
                        min_ratio_req = 1.05
                    else:
                        min_ratio_req = self.brain.min_buy_sell_ratio if is_verified_src else max(self.brain.min_buy_sell_ratio, 1.6)

                    buy_sell_ratio = buys_m5 / max(sells_m5, 1)
                    if buys_m5 >= config.HEAT_MIN_UNIQUE_BUYERS and vol_m5_sol >= min_vol_req:
                        if config.ONLY_VERIFIED_SOURCES and not is_verified_src:
                            continue
                        if bad_sym:
                            continue
                        if config.REQUIRE_TWITTER and not has_twitter:
                            continue
                        if config.REQUIRE_SOCIALS and not has_socials:
                            continue
                        if (liq_usd > 0 and liq_usd < config.MIN_LIQUIDITY_USD) or mcap_sol_live < config.MIN_MCAP_SOL or mcap_sol_live > config.MAX_MCAP_SOL:
                            continue
                        if liq_usd > 0 and fdv_usd > 0 and (liq_usd / fdv_usd) < config.MIN_LIQ_MCAP_RATIO:
                            continue
                        vol_mcap_ratio = vol_m5_sol / max(mcap_sol_live, 1.0)
                        if vol_mcap_ratio < config.MIN_VOL_MCAP_RATIO:
                            continue
                        if vol_mcap_ratio > config.MAX_VOL_MCAP_RATIO:
                            token.f_heat = False
                            self.broker.stats["killed_wash"] = self.broker.stats.get("killed_wash", 0) + 1
                            self.log(f"[red]KILL[/red] ${token.symbol} — VOL BOT TRAP: Vol/MCap {vol_mcap_ratio:.1f}x")
                            self.tracked.pop(m, None)
                            continue
                        if config.PULLBACK_MODE:
                            # v6.2 PULLBACK SNIPER: runner forte na 1h (+8%+) fazendo dip/virada em 5m (-25% a +3%)
                            if chg_h1 < 8.0 or not (-25.0 <= chg_m5 <= 3.0):
                                continue
                            # Exige estabilização/reversão no último poll (preço parou de cair)
                            if token.prev_price_sol <= 0 or token.last_price_sol < token.prev_price_sol:
                                continue
                        else:
                            if chg_m5 < config.MIN_PRICE_CHANGE_M5 or chg_h1 < config.MIN_PRICE_CHANGE_H1:
                                continue
                            # Aceleração real de volume: últimos 5m >= 1.8x a média de 5m da última hora
                            if vol_h1_usd > 0:
                                avg_5m_h1 = vol_h1_usd / 12.0
                                if vol_m5_usd < (avg_5m_h1 * 1.8):
                                    continue
                        if buy_sell_ratio < 1.0:
                            token.f_heat = False
                            self.broker.stats["killed_wash"] = self.broker.stats.get("killed_wash", 0) + 1
                            self.log(f"[red]KILL[/red] ${token.symbol} — PRESSÃO VENDEDORA: {buys_m5}B/{sells_m5}S ({buy_sell_ratio:.2f}x)")
                            self.tracked.pop(m, None)
                            continue
                        if buy_sell_ratio < min_ratio_req:
                            continue
                        if chg_m5 > self.brain.max_price_pump_pct:
                            token.f_heat = False
                            self.broker.stats["killed_chase"] = self.broker.stats.get("killed_chase", 0) + 1
                            self.log(f"[red]KILL[/red] ${token.symbol} — ANTI-CHASE: +{chg_m5:.0f}% > {self.brain.max_price_pump_pct:.0f}%")
                            self.tracked.pop(m, None)
                            continue
                        token.f_heat = True

                    # 06 / CHIEF decide compra (máximo 1 compra por ciclo + anti-clone + SOL shield)
                    if bought_this_batch or self.sol_crash_shield or self.broker.is_symbol_blacklisted(token.symbol):
                        continue
                    pos = evaluate_chief(token, self.broker)
                    if pos:
                        bought_this_batch = True
                        msg_buy = (
                            f"BUY ${pos.symbol} @ {pos.entry_price_sol:.9f} SOL "
                            f"(4/4 VERDE | Vol5m: {vol_m5_sol:.2f} SOL | Investido: {pos.invested_sol:.2f} SOL)"
                        )
                        self.log(f"[bold green]{msg_buy}[/bold green]")
                        asyncio.create_task(self.notify_webhook(session, f"🟢 {msg_buy}"))
                        self.tracked.pop(m, None)

    async def cleanup_loop(self) -> None:
        while True:
            await asyncio.sleep(5)
            now = time.time()
            expired = [
                m for m, t in self.tracked.items()
                if (now - t.created_at) > config.EVALUATION_TIMEOUT_SECONDS
            ]
            for m in expired:
                self.tracked.pop(m, None)
                self.broker.stats["killed_timeout"] += 1
                await self.unsubscribe_token(m)

    def render_dashboard(self) -> Layout:
        layout = Layout()
        layout.split_column(
            Layout(name="header", size=5),
            Layout(name="body"),
            Layout(name="footer", size=12),
        )
        layout["body"].split_row(
            Layout(name="radar", ratio=3),
            Layout(name="positions", ratio=2),
        )

        # Header
        eq = self.broker.total_equity_sol
        pnl = eq - config.INITIAL_SOL_BALANCE
        pnl_pct = (pnl / config.INITIAL_SOL_BALANCE) * 100.0
        pnl_color = "green" if pnl >= 0 else "red"
        wins = self.broker.stats["wins"]
        losses = self.broker.stats["losses"]
        total_closed = wins + losses
        wr = (wins / total_closed * 100.0) if total_closed > 0 else 0.0

        header_text = (
            f"[bold cyan]PUMP.FUN 7-AGENT PAPER BOT[/bold cyan]  |  "
            f"Saldo Livre: [bold]{self.broker.sol_balance:.4f} SOL[/bold]  |  "
            f"Patrimônio: [bold]{eq:.4f} SOL[/bold] ([{pnl_color}]{pnl:+.4f} SOL / {pnl_pct:+.1f}%[/{pnl_color}])\n"
            f"Tokens Vistos: {self.broker.stats['tokens_seen']}  |  "
            f"Kills (Rug/Bundle/Timeout): {self.broker.stats['killed_rug']}/{self.broker.stats['killed_bundle']}/{self.broker.stats['killed_timeout']}  |  "
            f"Trades: {self.broker.stats['buys']}  |  Winrate: {wr:.0f}% ({wins}W/{losses}L)  |  "
            f"Dev Dumps Evitados: {self.broker.stats['dev_dumps_avoided']}"
        )
        layout["header"].update(Panel(header_text, title="Carteira Virtual (Paper Trading — 0 Dinheiro Real)"))

        # Radar de tokens (4 filtros)
        radar_table = Table(expand=True, box=None)
        radar_table.add_column("Token", style="bold")
        radar_table.add_column("R B W H", justify="center")
        radar_table.add_column("Whales", justify="right")
        radar_table.add_column("Buyers", justify="right")
        radar_table.add_column("Vol (SOL)", justify="right")
        radar_table.add_column("MCap", justify="right")

        sorted_tokens = sorted(self.tracked.values(), key=lambda t: t.created_at, reverse=True)[:15]
        for t in sorted_tokens:
            vol = sum(x[2] for x in t.trades)
            radar_table.add_row(
                f"${t.symbol}",
                t.ring_str(),
                str(len(t.whale_wallets)),
                str(len(t.unique_buyers)),
                f"{vol:.2f}",
                f"{t.market_cap_sol:.1f}",
            )
        layout["radar"].update(Panel(radar_table, title=f"SCOUT / FILTROS AO VIVO ({len(self.tracked)} monitorados)"))

        # Posições abertas (EXIT GUARD)
        pos_table = Table(expand=True, box=None)
        pos_table.add_column("Token", style="bold")
        pos_table.add_column("PnL %", justify="right")
        pos_table.add_column("Valor", justify="right")
        pos_table.add_column("Status", justify="center")

        for p in self.broker.positions.values():
            c = "green" if p.pnl_pct >= 0 else "red"
            st = "TP1✓ TRAIL" if p.tp1_hit else "GUARD"
            pos_table.add_row(
                f"${p.symbol}",
                f"[{c}]{p.pnl_pct:+.1f}%[/{c}]",
                f"{p.current_value_sol:.4f}",
                st,
            )
        layout["positions"].update(Panel(pos_table, title=f"EXIT GUARD ({len(self.broker.positions)}/{config.MAX_OPEN_POSITIONS} abertas)"))

        # Logs
        logs_text = "\n".join(self.events_log) if self.events_log else "[dim]Aguardando novos lançamentos no Pump.fun...[/dim]"
        layout["footer"].update(Panel(logs_text, title="Log de Eventos & Trades"))
        return layout

    async def run(self, headless: bool = False, port: int = 8765) -> None:
        await self.start_web_server(port)
        self.log(f"[{config.ACTIVE_PROFILE}] Iniciando conexão com PumpPortal WebSocket...")
        asyncio.create_task(self.cleanup_loop())

        async with aiohttp.ClientSession() as session:
            asyncio.create_task(self.dexscreener_poll_loop(session))
            asyncio.create_task(self.dexscreener_boosts_scout(session))
            asyncio.create_task(self.geckoterminal_and_sol_shield_loop(session))
            while True:
                try:
                    async with websockets.connect(config.PUMPPORTAL_WS_URL, ping_interval=20) as ws:
                        self.ws = ws
                        await ws.send(json.dumps({"method": "subscribeNewToken"}))
                        await ws.send(json.dumps({"method": "subscribeMigration"}))
                        # Reinscreve posições abertas caso tenha reconectado
                        if self.broker.positions:
                            await ws.send(json.dumps({
                                "method": "subscribeTokenTrade",
                                "keys": list(self.broker.positions.keys()),
                            }))
                        self.log("[green]Conectado ao PumpPortal! Escutando novos tokens...[/green]")

                        if headless:
                            async for raw in ws:
                                data = json.loads(raw)
                                if data.get("txType") == "create":
                                    await self.handle_new_token(session, data)
                                elif data.get("txType") == "migrate":
                                    mint = str(data.get("mint") or "")
                                    if mint and mint not in self.tracked and mint not in self.broker.positions:
                                        self.broker.stats["tokens_seen"] += 1
                                        tok = TrackedToken(
                                            mint=mint,
                                            symbol=str(data.get("symbol") or mint[:6])[:10],
                                            name="GRADUATED",
                                            dev_wallet="",
                                            created_at=time.time() - 60.0,
                                            f_bundle=True,
                                        )
                                        self.tracked[mint] = tok
                                        self.log(f"[bold cyan]GRADUATED[/bold cyan] ${tok.symbol} migrou da bonding curve!")
                                        asyncio.create_task(self._check_rug_async(session, tok, 0.0))
                                elif data.get("txType") in ("buy", "sell"):
                                    await self.handle_trade(data)
                        else:
                            with Live(self.render_dashboard(), refresh_per_second=2, console=console) as live:
                                async for raw in ws:
                                    data = json.loads(raw)
                                    if data.get("txType") == "create":
                                        await self.handle_new_token(session, data)
                                    elif data.get("txType") in ("buy", "sell"):
                                        await self.handle_trade(data)
                                    live.update(self.render_dashboard())
                except Exception as exc:
                    self.log(f"[yellow]Reconectando em 3s... ({exc})[/yellow]")
                    await asyncio.sleep(3)


if __name__ == "__main__":
    headless_mode = "--headless" in sys.argv or os.environ.get("HEADLESS", "").lower() in ("1", "true", "yes")
    profile_arg = os.environ.get("PROFILE", "sniper")
    port_arg = int(os.environ.get("PORT", "8765"))
    if "--profile" in sys.argv:
        idx = sys.argv.index("--profile")
        if idx + 1 < len(sys.argv):
            profile_arg = sys.argv[idx + 1]
    if "--port" in sys.argv:
        idx = sys.argv.index("--port")
        if idx + 1 < len(sys.argv):
            port_arg = int(sys.argv[idx + 1])

    config.apply_profile(profile_arg)
    bot = PumpPaperBot()
    try:
        asyncio.run(bot.run(headless=headless_mode, port=port_arg))
    except KeyboardInterrupt:
        bot.broker.save_state()
        console.print(f"\n[bold yellow]Bot ({config.ACTIVE_PROFILE}) encerrado. Estado salvo.[/bold yellow]")
