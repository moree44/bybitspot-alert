import asyncio
import os
from dataclasses import replace

from src.bot import (
    Settings,
    BybitClient,
    build_scan_candidates,
    evaluate_symbol_signal,
    format_alert,
    _to_dataframe,
)


async def main() -> None:
    os.environ.setdefault("TELEGRAM_BOT_TOKEN", "dry-run-token")
    os.environ.setdefault("TELEGRAM_CHAT_ID", "1")
    base = Settings.from_env()
    # Dry-run tidak butuh token/chat id valid
    settings = replace(base, telegram_bot_token="dry-run", telegram_chat_id=1)

    client = BybitClient(settings)
    try:
        tickers = await client.get_spot_tickers()
        candidates = build_scan_candidates(tickers, settings)

        print(f"active_host={client.active_base_url}")
        print(
            "tickers_total="
            f"{len(tickers)} filtered_candidates={len(candidates)} "
            f"min_24h={settings.min_price24h_pcnt * 100:.2f}% "
            f"top_limit={settings.top_gainers_limit}"
        )

        signals = []
        sem = asyncio.Semaphore(settings.symbol_concurrency)

        async def worker(symbol: str) -> None:
            async with sem:
                try:
                    rows = await client.get_kline(symbol=symbol, interval="5")
                    if len(rows) < settings.kline_limit:
                        return
                    df = _to_dataframe(rows)
                    sig = evaluate_symbol_signal(symbol, df, settings)
                    if sig:
                        signals.append(sig)
                except Exception as exc:  # noqa: BLE001
                    print(f"warn symbol={symbol} err={exc}")

        await asyncio.gather(*(worker(s) for s in candidates))

        signals.sort(key=lambda s: s.rsi)
        selected = signals[: settings.max_alerts_per_scan]

        print(f"signals_found={len(signals)} selected_top={len(selected)}")

        if not selected:
            print("no_signal_this_cycle=true")
            return

        for i, sig in enumerate(selected, start=1):
            print("-" * 70)
            print(
                f"#{i} {sig.symbol} close={sig.close:.6f} rsi={sig.rsi:.2f} "
                f"stoch={sig.stoch_k:.2f}/{sig.stoch_d:.2f} vol={sig.vol_ratio:.2f}x"
            )
            print(format_alert(settings, sig))

    finally:
        await client.close()


if __name__ == "__main__":
    asyncio.run(main())
