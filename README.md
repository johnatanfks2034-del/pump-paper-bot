---
title: Pump Paper Bot
emoji: 🚀
colorFrom: green
colorTo: blue
sdk: docker
app_port: 7860
pinned: false
---

# Pump.fun 7-Agent Paper Trading Bot (100% Gratuito / Sem Dinheiro Real)

Bot de simulação ao vivo (*Paper Trading*) inspirado na estrutura de 7 módulos:
1. **SCOUT** — Escuta todos os lançamentos do Pump.fun via WebSocket (`PumpPortal`).
2. **RUG** — Valida segurança via API gratuita do `RugCheck` + tamanho de compra do dev.
3. **BUNDLE** — Descarta tokens com > 20% do supply sniped na janela inicial.
4. **WHALES** — Conta entradas de *Smart Wallets* (`smart_wallets.json`) e compradores fortes.
5. **HEAT** — Mede volume em SOL e compradores únicos em tempo real.
6. **CHIEF** — Só executa compra simulada quando os 4 filtros ficam verdes (`●●●●`).
7. **EXIT GUARD** — Monitora posições abertas com proteção contra **Dev Dump**, TP1, Trailing Stop e Stop Loss.

## Rodar na Nuvem 24/7 Grátis (Hugging Face Spaces — Sem Cartão)

1. Crie uma conta grátis em [huggingface.co](https://huggingface.co/join) (não pede cartão).
2. Clique em **New Space** -> escolha um nome -> **SDK: Docker** -> **Blank** -> **Free (2 vCPU, 16 GB RAM)** -> **Create Space**.
3. Na aba **Files**, clique em **Add file -> Upload files** e envie todos os arquivos desta pasta (incluindo `Dockerfile`, `README.md`, `requirements.txt`, `main.py`, `agents.py`, `config.py`, `learner.py`, `paper_broker.py`, `dashboard.html`, `smart_wallets.json`).
4. Aguarde ~1 minuto o build terminar: o dashboard ao vivo abrirá direto na aba **App**!
5. *(Opcional — para nunca hibernar após 48h)*: Crie um monitor grátis no [UptimeRobot](https://uptimerobot.com) fazendo ping HTTP a cada 30 min em `https://SEU-USUARIO-SEU-SPACE.hf.space/health`.
6. *(Opcional — mudar perfil)*: Em **Settings -> Variables and secrets**, adicione a variável `PROFILE` com valor `sniper`, `turbo` ou `moonshot`.

## Rodar Localmente
```powershell
pip install -r requirements.txt
python main.py
```

Os resultados e o histórico completo ficam salvos em `data/portfolio_state.json` e `data/trades_log.jsonl`.
