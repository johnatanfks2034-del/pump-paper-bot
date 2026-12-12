"""Configurações do Bot Paper Trading Pump.fun (7 Módulos)."""

from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)

SMART_WALLETS_FILE = BASE_DIR / "smart_wallets.json"
STATE_FILE = DATA_DIR / "portfolio_state.json"
TRADES_LOG_FILE = DATA_DIR / "trades_log.jsonl"
ACTIVE_PROFILE = "SNIPER"

# --- WebSocket & APIs Gratuitas ---
PUMPPORTAL_WS_URL = "wss://pumpportal.fun/api/data"
RUGCHECK_API_URL = "https://api.rugcheck.xyz/v1/tokens/{mint}/report/summary"
TRENCHBOT_API_URL = "https://trench.bot/api/bundle/bundle_advanced/{mint}"
MAX_PAIR_AGE_HOURS = 6.0           # Foca apenas em runners novos (< 6h de vida)

# --- Carteira Virtual (Paper Trading) ---
INITIAL_SOL_BALANCE = 1.0          # Saldo fictício inicial (1 SOL)
TRADE_SIZE_SOL = 0.10              # Tamanho base (fallback)
DYNAMIC_SIZING_PCT = 0.10          # Sizer dinâmico: 10% do saldo livre por trade
MIN_TRADE_SIZE_SOL = 0.05          # Entrada mínima em SOL
MAX_TRADE_SIZE_SOL = 0.50          # Teto máximo por entrada em SOL
MAX_OPEN_POSITIONS = 5             # Máximo de moedas abertas ao mesmo tempo
PUMP_FEE_PCT = 0.01                # 1% taxa Pump.fun por operação
SLIPPAGE_PCT = 0.015               # 1.5% slippage realista em tokens líquidos
PRIORITY_FEE_SOL = 0.0002          # Taxa de prioridade realista Solana/Jito

# --- Parâmetros dos 4 Filtros ---
# 01 / RUG
MAX_DEV_INITIAL_BUY_SOL = 5.0      # Descarta se o dev comprou demais no deploy
MAX_RUGCHECK_SCORE = 1500          # Score RugCheck (menor = mais seguro)

# 02 / BUNDLE (Snipers no lançamento)
BUNDLE_WINDOW_SECONDS = 8.0        # Janela inicial de análise de snipers
MAX_BUNDLE_SUPPLY_PCT = 20.0       # Máximo 20% do supply comprado na janela inicial
TOTAL_PUMP_SUPPLY = 1_000_000_000  # Supply padrão Pump.fun (1B)

# 03 / WHALES (Smart Wallets / Compradores fortes)
MIN_WHALES_COUNT = 3               # Mínimo de 3 carteiras qualificadas
WHALE_MIN_BUY_SOL = 1.0            # Se não estiver na lista JSON, conta compra >= 1 SOL como baleia
STRICT_SMART_WALLETS_ONLY = False  # True = só aceita carteiras listadas em smart_wallets.json

# 04 / HEAT (Volume / Momentum + Anti-Wash Trading)
HEAT_MIN_VOLUME_SOL = 4.0          # Volume mínimo em SOL para confirmar tração
HEAT_MIN_UNIQUE_BUYERS = 6         # Mínimo de compradores únicos
HEAT_VOLUME_MULTIPLIER = 3.0       # Aceleração 3x em relação à janela inicial
MAX_WASH_TRADE_RATIO = 0.45        # Se unique_traders/total_trades < 45% (com 8+ trades) = wash trade
PRE_BUY_DEV_WATCH = True           # Mata moeda antes da compra se o dev vender cedo
MAX_PRICE_PUMP_PCT = 45.0          # Anti-Chase: rejeita se já subiu > 45% antes da entrada
MIN_PRICE_CHANGE_M5 = 5.0          # Anti-Faca Caindo: exige alta mínima de +5% em 5m
MIN_MCAP_SOL = 45.0                # SNIPER: só entra acima de 45 SOL de mcap
MAX_MCAP_SOL = 5000.0              # Teto de MCap (~$750k): foca em espaço real de upside
MIN_PRICE_CHANGE_H1 = -5.0         # Confluência h1: bloqueia dead cat bounce em queda forte
MIN_TOKEN_AGE_SECONDS = 45.0       # Sobrevivência mínima: evita 1-block rugs (< 45s)
MIN_LIQUIDITY_USD = 8000.0         # Liquidez mínima real no DexScreener
MIN_LIQ_MCAP_RATIO = 0.08          # Liquidez >= 8% do FDV em pools migradas (evita pool fina)
MIN_VOL_MCAP_RATIO = 0.05          # Vol5m/MCap mínimo (evita token estagnado)
MAX_VOL_MCAP_RATIO = 3.5           # Vol5m/MCap máximo (evita volume bot artificial)
DISCORD_WEBHOOK_URL = ""           # Opcional: cole sua URL de Webhook do Discord para alertas ao vivo
ACCOUNT_TARGET_MULTIPLIER = 2.0    # Meta da conta (2.0x = +100%): fecha tudo e trava lucro
DAILY_LOSS_HALT_PCT = -15.0        # Daily Loss Halt: trava novas entradas se cair -15% no dia
MAX_CONSECUTIVE_LOSSES = 2         # Após 2 losses seguidos, ativa cooldown automático
LOSS_COOLDOWN_SECONDS = 180        # 3 minutos de cooldown após 2 losses seguidos
MAX_QUOTE_AGE_SECONDS = 15.0       # Quote Freshness Gate: bloqueia entrada se preço > 15s atrasado

# --- 07 / EXIT GUARD (3-Tier Asymmetric Payoff + Breakeven + Stagnation) ---
TAKE_PROFIT_1_PCT = 30.0           # TP1: +30% -> vende 30% para travar lucro
TAKE_PROFIT_2_PCT = 80.0           # TP2: +80% -> vende mais 43% do restante (30% do total)
BREAKEVEN_TRIGGER_PCT = 15.0       # Ao bater +15% de pico, move stop para 0% (breakeven)
TRAILING_STOP_PCT = 15.0           # Moonbag (40%): vende o resto se cair 15% do topo (-10% pós-TP2)
STOP_LOSS_PCT = -10.0              # Stop loss bem curto (-10%) para maximizar Profit Factor
REQUIRE_SOCIALS = True             # Exige Twitter/Telegram/Site no DexScreener (SNIPER)
REQUIRE_TWITTER = False            # Exige conta oficial no X/Twitter (ativado no MOONSHOT)
ONLY_VERIFIED_SOURCES = False      # True = ignora lançamentos crus PUMP; só opera GRADUATED/DEX_PAID/GECKO_TREND
PULLBACK_MODE = False              # v6.0: compra dips (-18% a -2% em 5m) em runners fortes (h1 >= +15%)
STAGNATION_SECONDS = 120           # 2 min: se não passou de +5%, sai de moeda morta
STAGNATION_MIN_PNL_PCT = 5.0       # Lucro mínimo esperado em 2 min
MAX_HOLD_SECONDS = 900             # 15 min máximo
DEV_DUMP_EXIT = True               # Sai imediatamente se o dev vender

# --- Janela de avaliação do token ---
MAX_TRACKED_TOKENS = 40            # Limite de tokens monitorados simultaneamente
EVALUATION_TIMEOUT_SECONDS = 180   # Descarta token se não passar nos 4 filtros em 3 min


def apply_profile(profile: str) -> None:
    """Aplica o perfil de carteira ('sniper' rigoroso ou 'turbo' sensível)."""
    global ACTIVE_PROFILE, STATE_FILE, TRADES_LOG_FILE
    global MIN_WHALES_COUNT, WHALE_MIN_BUY_SOL, HEAT_MIN_VOLUME_SOL, HEAT_MIN_UNIQUE_BUYERS
    global MIN_MCAP_SOL, MAX_MCAP_SOL, MIN_TOKEN_AGE_SECONDS, REQUIRE_SOCIALS, REQUIRE_TWITTER, ONLY_VERIFIED_SOURCES, PULLBACK_MODE, MIN_PRICE_CHANGE_M5
    global MAX_PRICE_PUMP_PCT, DAILY_LOSS_HALT_PCT, LOSS_COOLDOWN_SECONDS
    global TAKE_PROFIT_1_PCT, TAKE_PROFIT_2_PCT, TRAILING_STOP_PCT, STOP_LOSS_PCT

    p = profile.strip().lower()
    if p == "moonshot":
        ACTIVE_PROFILE = "MOONSHOT"
        STATE_FILE = DATA_DIR / "moonshot_state.json"
        TRADES_LOG_FILE = DATA_DIR / "moonshot_trades_log.jsonl"
        MIN_WHALES_COUNT = 1
        WHALE_MIN_BUY_SOL = 0.20
        HEAT_MIN_VOLUME_SOL = 0.8
        HEAT_MIN_UNIQUE_BUYERS = 3
        MIN_MCAP_SOL = 35.0
        MAX_MCAP_SOL = 600.0
        MIN_TOKEN_AGE_SECONDS = 20.0
        MIN_PRICE_CHANGE_M5 = 3.0
        MAX_PRICE_PUMP_PCT = 65.0
        TAKE_PROFIT_1_PCT = 100.0
        TAKE_PROFIT_2_PCT = 900.0
        TRAILING_STOP_PCT = 35.0
        STOP_LOSS_PCT = -15.0
        DAILY_LOSS_HALT_PCT = -35.0
        LOSS_COOLDOWN_SECONDS = 45
        REQUIRE_SOCIALS = True
        REQUIRE_TWITTER = True
        ONLY_VERIFIED_SOURCES = True
        PULLBACK_MODE = True               # v6.0: compra o dip de runners com X/Twitter!
    elif p == "turbo":
        ACTIVE_PROFILE = "TURBO"
        STATE_FILE = DATA_DIR / "turbo_state.json"
        TRADES_LOG_FILE = DATA_DIR / "turbo_trades_log.jsonl"
        MIN_WHALES_COUNT = 1
        WHALE_MIN_BUY_SOL = 0.20
        HEAT_MIN_VOLUME_SOL = 1.0
        HEAT_MIN_UNIQUE_BUYERS = 4
        MIN_MCAP_SOL = 36.0
        MIN_TOKEN_AGE_SECONDS = 25.0
        MIN_PRICE_CHANGE_M5 = 4.0
        MAX_PRICE_PUMP_PCT = 60.0
        DAILY_LOSS_HALT_PCT = -30.0
        LOSS_COOLDOWN_SECONDS = 60
        REQUIRE_SOCIALS = False
        ONLY_VERIFIED_SOURCES = False
        PULLBACK_MODE = True               # v6.0: Pullback Sniper em runners de alta!
    else:
        ACTIVE_PROFILE = "SNIPER"
        STATE_FILE = DATA_DIR / "portfolio_state.json"
        TRADES_LOG_FILE = DATA_DIR / "trades_log.jsonl"
        MIN_MCAP_SOL = 45.0
        MIN_TOKEN_AGE_SECONDS = 45.0
        REQUIRE_SOCIALS = True
        ONLY_VERIFIED_SOURCES = True       # SNIPER agora só opera fontes verificadas!
