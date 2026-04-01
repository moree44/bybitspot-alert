# Bybit Spot Scalping Alert Bot

Implementasi v1 dari PRD: scanner spot Bybit 5m + alert Telegram (tanpa auto-trade).

## Fitur

- Scan market spot Bybit tiap N menit.
- Filter pair USDT + turnover minimum.
- Hitung indikator: RSI, Stochastic, EMA 5/8/20, Ichimoku, Volume spike.
- Evaluasi signal pakai candle closed (`iloc[-2]`).
- Cooldown per coin 30 menit (default).
- Maksimal alert per scan (default 5, sort RSI terendah).
- Command bot: `/start`, `/status`, `/clear`, `/scan`.
- Fallback host Bybit otomatis:
  - Primary: `https://api.bybit.com`
  - Fallback: `https://api.bytick.com`

## Setup

1. Buat virtualenv lalu install dependency.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

2. Siapkan `.env`.

```bash
cp .env.example .env
```

Isi minimal:

- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_CHAT_ID`
- `MIN_PRICE24H_PCNT` dan `TOP_GAINERS_LIMIT` untuk fokus ke top gainer
- `TELEGRAM_MESSAGE_THREAD_ID` (opsional, isi jika kirim ke topic group tertentu)

## Jalankan Bot

```bash
python run_bot.py
```

## Smoke Test Endpoint Bybit

```bash
python -m src.smoke_test_bybit
```

Script ini cek endpoint:

- `/v5/market/tickers?category=spot`
- `/v5/market/kline?category=spot&symbol=BTCUSDT&interval=5&limit=5`

untuk host primary dan fallback.
