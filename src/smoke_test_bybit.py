import asyncio
import json
import os

import httpx
from dotenv import load_dotenv


def _is_blocked(resp: httpx.Response) -> bool:
    if resp.status_code in (301, 302, 307, 308):
        return "internet-positif.info" in resp.headers.get("location", "")
    return False


async def test_host(host: str) -> None:
    timeout = float(os.getenv("REQUEST_TIMEOUT_SEC", "12"))
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
        print(f"\\n== Testing host: {host}")

        try:
            r1 = await client.get(f"{host}/v5/market/tickers", params={"category": "spot"})
            print(f"tickers status={r1.status_code} blocked_redirect={_is_blocked(r1)}")
            if r1.status_code == 200:
                d1 = r1.json()
                print(
                    f"tickers retCode={d1.get('retCode')} retMsg={d1.get('retMsg')} "
                    f"count={len(d1.get('result', {}).get('list', []))}"
                )
        except Exception as exc:  # noqa: BLE001
            print(f"tickers request error: {exc}")

        try:
            r2 = await client.get(
                f"{host}/v5/market/kline",
                params={"category": "spot", "symbol": "BTCUSDT", "interval": "5", "limit": 5},
            )
            print(f"kline status={r2.status_code} blocked_redirect={_is_blocked(r2)}")
            if r2.status_code == 200:
                d2 = r2.json()
                first = d2.get("result", {}).get("list", [None])[0]
                print(
                    f"kline retCode={d2.get('retCode')} retMsg={d2.get('retMsg')} "
                    f"symbol={d2.get('result', {}).get('symbol')} first={json.dumps(first)}"
                )
        except Exception as exc:  # noqa: BLE001
            print(f"kline request error: {exc}")


async def main() -> None:
    load_dotenv()
    primary = os.getenv("BYBIT_BASE_URL", "https://api.bybit.com").rstrip("/")
    fallback = os.getenv("BYBIT_FALLBACK_BASE_URL", "https://api.bytick.com").rstrip("/")

    await test_host(primary)
    if fallback != primary:
        await test_host(fallback)


if __name__ == "__main__":
    asyncio.run(main())
