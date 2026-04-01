import asyncio
import logging
import os
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import httpx
import pandas as pd
import pandas_ta as ta
from dotenv import load_dotenv
from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import Application, ApplicationBuilder, CommandHandler, ContextTypes


LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()
logging.basicConfig(
    level=LOG_LEVEL,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger("bybit-alert")

STABLE_EXCLUDE = {"USDCUSDT", "TUSDUSDT", "BUSDUSDT", "DAIUSDT"}


@dataclass
class Settings:
    telegram_bot_token: str
    telegram_chat_id: int
    telegram_message_thread_id: Optional[int]
    bybit_base_url: str
    bybit_fallback_base_url: str

    scan_interval_minutes: int
    min_turnover_usdt: float
    min_price24h_pcnt: float
    top_gainers_limit: int

    rsi_length: int
    rsi_oversold: float
    rsi_overbought: float
    stoch_k: int
    stoch_d: int
    stoch_low: float

    ema_short: int
    ema_med: int
    ema_long: int

    tenkan_len: int
    kijun_len: int
    senkou_b_len: int
    displacement: int

    volume_ratio: float
    kline_limit: int

    cooldown_minutes: int
    max_alerts_per_scan: int
    request_timeout_sec: float
    symbol_concurrency: int
    timezone: str

    @staticmethod
    def from_env() -> "Settings":
        load_dotenv()
        token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
        if not token:
            raise ValueError("TELEGRAM_BOT_TOKEN wajib diisi")
        if not chat_id:
            raise ValueError("TELEGRAM_CHAT_ID wajib diisi")

        return Settings(
            telegram_bot_token=token,
            telegram_chat_id=int(chat_id),
            telegram_message_thread_id=(
                int(os.getenv("TELEGRAM_MESSAGE_THREAD_ID"))
                if os.getenv("TELEGRAM_MESSAGE_THREAD_ID", "").strip()
                else None
            ),
            bybit_base_url=os.getenv("BYBIT_BASE_URL", "https://api.bybit.com").rstrip("/"),
            bybit_fallback_base_url=os.getenv("BYBIT_FALLBACK_BASE_URL", "https://api.bytick.com").rstrip("/"),
            scan_interval_minutes=int(os.getenv("SCAN_INTERVAL_MINUTES", "3")),
            min_turnover_usdt=float(os.getenv("MIN_TURNOVER_USDT", "1000000")),
            min_price24h_pcnt=float(os.getenv("MIN_PRICE24H_PCNT", "0.03")),
            top_gainers_limit=int(os.getenv("TOP_GAINERS_LIMIT", "40")),
            rsi_length=int(os.getenv("RSI_LENGTH", "14")),
            rsi_oversold=float(os.getenv("RSI_OVERSOLD", "30")),
            rsi_overbought=float(os.getenv("RSI_OVERBOUGHT", "70")),
            stoch_k=int(os.getenv("STOCH_K", "14")),
            stoch_d=int(os.getenv("STOCH_D", "3")),
            stoch_low=float(os.getenv("STOCH_LOW", "20")),
            ema_short=int(os.getenv("EMA_SHORT", "5")),
            ema_med=int(os.getenv("EMA_MED", "8")),
            ema_long=int(os.getenv("EMA_LONG", "20")),
            tenkan_len=int(os.getenv("TENKAN_LEN", "9")),
            kijun_len=int(os.getenv("KIJUN_LEN", "26")),
            senkou_b_len=int(os.getenv("SENKOU_B_LEN", "52")),
            displacement=int(os.getenv("DISPLACEMENT", "26")),
            volume_ratio=float(os.getenv("VOLUME_RATIO", "1.5")),
            kline_limit=int(os.getenv("KLINE_LIMIT", "100")),
            cooldown_minutes=int(os.getenv("COOLDOWN_MINUTES", "30")),
            max_alerts_per_scan=int(os.getenv("MAX_ALERTS_PER_SCAN", "5")),
            request_timeout_sec=float(os.getenv("REQUEST_TIMEOUT_SEC", "12")),
            symbol_concurrency=int(os.getenv("SYMBOL_CONCURRENCY", "20")),
            timezone=os.getenv("TIMEZONE", "Asia/Jakarta"),
        )


@dataclass
class CoinSignal:
    symbol: str
    close: float
    rsi: float
    stoch_k: float
    stoch_d: float
    e5: float
    e8: float
    e20: float
    vol_ratio: float
    sell_signal: bool


class BybitClient:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.base_url = settings.bybit_base_url
        self.fallback_url = settings.bybit_fallback_base_url
        self.active_base_url = self.base_url
        self._client = httpx.AsyncClient(timeout=settings.request_timeout_sec, follow_redirects=False)

    async def close(self) -> None:
        await self._client.aclose()

    async def _request(self, path: str, params: Dict[str, Any]) -> Dict[str, Any]:
        try_urls = [self.active_base_url]
        if self.active_base_url != self.base_url:
            try_urls.append(self.base_url)
        if self.fallback_url not in try_urls:
            try_urls.append(self.fallback_url)

        last_error: Optional[Exception] = None
        for base in try_urls:
            url = f"{base}{path}"
            try:
                response = await self._client.get(url, params=params)
                if self._is_block_redirect(response):
                    raise RuntimeError(f"Blocked redirect detected from {base}")
                response.raise_for_status()
                data = response.json()
                if data.get("retCode") != 0:
                    raise RuntimeError(f"Bybit retCode={data.get('retCode')} retMsg={data.get('retMsg')}")

                if base != self.active_base_url:
                    logger.warning("Switched active Bybit host to %s", base)
                self.active_base_url = base
                return data
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                logger.warning("Request failed on host %s path %s: %s", base, path, exc)
                continue

        raise RuntimeError(f"All Bybit hosts failed for {path}: {last_error}")

    @staticmethod
    def _is_block_redirect(response: httpx.Response) -> bool:
        if response.status_code in (301, 302, 307, 308):
            location = response.headers.get("location", "")
            return "internet-positif.info" in location
        return False

    async def get_spot_tickers(self) -> List[Dict[str, Any]]:
        data = await self._request("/v5/market/tickers", {"category": "spot"})
        return data["result"]["list"]

    async def get_kline(self, symbol: str, interval: str = "5") -> List[List[str]]:
        data = await self._request(
            "/v5/market/kline",
            {
                "category": "spot",
                "symbol": symbol,
                "interval": interval,
                "limit": self.settings.kline_limit,
            },
        )
        return data["result"]["list"]


class BotState:
    def __init__(self, settings: Settings, bybit: BybitClient):
        self.settings = settings
        self.bybit = bybit
        self.cooldowns: Dict[str, datetime] = {}
        self.last_scan_at: Optional[datetime] = None
        self.scan_lock = asyncio.Lock()
        self.scan_task: Optional[asyncio.Task] = None

    def is_authorized(self, update: Update) -> bool:
        chat = update.effective_chat
        msg = update.effective_message
        if not chat or chat.id != self.settings.telegram_chat_id:
            return False

        configured_thread = self.settings.telegram_message_thread_id
        if configured_thread is None:
            return True
        if msg is None:
            return False
        return msg.message_thread_id == configured_thread

    def purge_expired_cooldowns(self) -> None:
        now = datetime.now(ZoneInfo(self.settings.timezone))
        cutoff = now - timedelta(minutes=self.settings.cooldown_minutes)
        expired = [s for s, ts in self.cooldowns.items() if ts < cutoff]
        for symbol in expired:
            self.cooldowns.pop(symbol, None)

    def in_cooldown(self, symbol: str) -> bool:
        ts = self.cooldowns.get(symbol)
        if not ts:
            return False
        now = datetime.now(ZoneInfo(self.settings.timezone))
        return (now - ts) < timedelta(minutes=self.settings.cooldown_minutes)

    def set_cooldown(self, symbol: str) -> None:
        self.cooldowns[symbol] = datetime.now(ZoneInfo(self.settings.timezone))


async def send_text(state: BotState, app: Application, text: str, parse_mode: Optional[str] = None) -> None:
    kwargs: Dict[str, Any] = {
        "chat_id": state.settings.telegram_chat_id,
        "text": text,
    }
    if parse_mode:
        kwargs["parse_mode"] = parse_mode
    if state.settings.telegram_message_thread_id is not None:
        kwargs["message_thread_id"] = state.settings.telegram_message_thread_id
    await app.bot.send_message(**kwargs)


def donchian(df: pd.DataFrame, length: int) -> pd.Series:
    return (df["high"].rolling(length).max() + df["low"].rolling(length).min()) / 2


def crossover(a_now: float, a_prev: float, b_now: float, b_prev: float) -> bool:
    return (a_prev < b_prev) and (a_now > b_now)


def crossunder(a_now: float, a_prev: float, b_now: float, b_prev: float) -> bool:
    return (a_prev > b_prev) and (a_now < b_now)


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except Exception:  # noqa: BLE001
        return default


def build_scan_candidates(tickers: List[Dict[str, Any]], settings: Settings) -> List[str]:
    scored: List[Tuple[str, float]] = []
    for t in tickers:
        symbol = t.get("symbol", "")
        if not symbol.endswith("USDT"):
            continue
        if symbol in STABLE_EXCLUDE:
            continue

        turnover = _safe_float(t.get("turnover24h"))
        if turnover < settings.min_turnover_usdt:
            continue

        price24h_pcnt = _safe_float(t.get("price24hPcnt"))
        if price24h_pcnt < settings.min_price24h_pcnt:
            continue

        scored.append((symbol, price24h_pcnt))

    scored.sort(key=lambda x: x[1], reverse=True)
    limited = scored[: settings.top_gainers_limit]
    return [symbol for symbol, _ in limited]


def _to_dataframe(kline_rows: List[List[str]]) -> pd.DataFrame:
    # Bybit returns latest first; reverse to ascending time for indicator math
    rows = list(reversed(kline_rows))
    df = pd.DataFrame(
        rows,
        columns=["start_time", "open", "high", "low", "close", "volume", "turnover"],
    )
    for col in ["open", "high", "low", "close", "volume", "turnover"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    return df


def evaluate_symbol_signal(symbol: str, df: pd.DataFrame, settings: Settings) -> Optional[CoinSignal]:
    if len(df) < settings.kline_limit:
        return None

    df["rsi"] = ta.rsi(df["close"], length=settings.rsi_length)

    stoch = ta.stoch(
        df["high"],
        df["low"],
        df["close"],
        k=settings.stoch_k,
        d=settings.stoch_d,
        smooth_k=3,
    )
    df["stoch_k"] = stoch.iloc[:, 0]
    df["stoch_d"] = stoch.iloc[:, 1]

    df["ema_short"] = ta.ema(df["close"], length=settings.ema_short)
    df["ema_med"] = ta.ema(df["close"], length=settings.ema_med)
    df["ema_long"] = ta.ema(df["close"], length=settings.ema_long)

    df["tenkan"] = donchian(df, settings.tenkan_len)
    df["kijun"] = donchian(df, settings.kijun_len)
    df["senkouA"] = (df["tenkan"] + df["kijun"]) / 2
    df["senkouB"] = donchian(df, settings.senkou_b_len)

    df["vol_avg20"] = df["volume"].rolling(20).mean()

    sig_idx = -2
    prev_idx = -3
    cloud_idx = sig_idx - settings.displacement

    if abs(cloud_idx) > len(df):
        return None

    series_needed = [
        "rsi",
        "stoch_k",
        "stoch_d",
        "ema_short",
        "ema_med",
        "ema_long",
        "senkouA",
        "senkouB",
        "vol_avg20",
        "close",
        "volume",
    ]
    for col in series_needed:
        if pd.isna(df[col].iloc[sig_idx]) or pd.isna(df[col].iloc[prev_idx]):
            return None
    if pd.isna(df["senkouA"].iloc[cloud_idx]) or pd.isna(df["senkouB"].iloc[cloud_idx]):
        return None

    rsi_val = float(df["rsi"].iloc[sig_idx])
    rsi_prev = float(df["rsi"].iloc[prev_idx])

    stoch_k_now = float(df["stoch_k"].iloc[sig_idx])
    stoch_k_prev = float(df["stoch_k"].iloc[prev_idx])
    stoch_d_now = float(df["stoch_d"].iloc[sig_idx])
    stoch_d_prev = float(df["stoch_d"].iloc[prev_idx])

    e5 = float(df["ema_short"].iloc[sig_idx])
    e5_prev = float(df["ema_short"].iloc[prev_idx])
    e8 = float(df["ema_med"].iloc[sig_idx])
    e8_prev = float(df["ema_med"].iloc[prev_idx])
    e20 = float(df["ema_long"].iloc[sig_idx])

    close = float(df["close"].iloc[sig_idx])

    senkou_a_ref = float(df["senkouA"].iloc[cloud_idx])
    senkou_b_ref = float(df["senkouB"].iloc[cloud_idx])

    vol_current = float(df["volume"].iloc[sig_idx])
    vol_avg = float(df["vol_avg20"].iloc[sig_idx])
    if vol_avg <= 0:
        return None
    vol_ratio = vol_current / vol_avg

    is_above_cloud = (close > senkou_a_ref) and (close > senkou_b_ref)
    is_high_vol = vol_ratio > settings.volume_ratio

    rsi_cross_oversold = crossover(rsi_val, rsi_prev, settings.rsi_oversold, settings.rsi_oversold)
    rsi_in_zone = (rsi_val > settings.rsi_oversold) and (rsi_val < 45)
    stoch_cross_in_zone = crossover(stoch_k_now, stoch_k_prev, stoch_d_now, stoch_d_prev)

    rsi_reverse = rsi_cross_oversold or (rsi_in_zone and stoch_cross_in_zone)

    stoch_cross_up = crossover(stoch_k_now, stoch_k_prev, stoch_d_now, stoch_d_prev) and (
        stoch_k_now < 40
    )

    buy_signal = is_above_cloud and is_high_vol and (rsi_reverse or stoch_cross_up) and (close > e20)
    if not buy_signal:
        return None

    sell_signal = crossunder(e5, e5_prev, e8, e8_prev) or (rsi_val > settings.rsi_overbought)

    return CoinSignal(
        symbol=symbol,
        close=close,
        rsi=rsi_val,
        stoch_k=stoch_k_now,
        stoch_d=stoch_d_now,
        e5=e5,
        e8=e8,
        e20=e20,
        vol_ratio=vol_ratio,
        sell_signal=sell_signal,
    )


def format_alert(settings: Settings, signal: CoinSignal) -> str:
    base_coin = signal.symbol.replace("USDT", "")
    tp_25 = signal.close * 1.025
    bybit_url = f"https://www.bybit.com/en-US/trade/spot/{base_coin}/USDT"

    now = datetime.now(ZoneInfo(settings.timezone))
    timestamp = now.strftime("%H:%M:%S")

    msg = (
        f"🎯 *SPOT SNIPER BUY: {base_coin}*\n\n"
        f"💰 Price: {signal.close:.4f} USDT\n"
        f"📊 Vol: High Momentum\n"
        f"☁️ Trend: Above Cloud (Bullish)\n"
        f"🚀 Target TP (2.5%): {tp_25:.4f} USDT\n\n"
        f"📈 *Detail Indikator*\n"
        f"RSI(14)   : {signal.rsi:.1f}\n"
        f"Stoch K/D : {signal.stoch_k:.1f} / {signal.stoch_d:.1f}\n"
        f"EMA 5/8   : {signal.e5:.4f} / {signal.e8:.4f}\n"
        f"EMA 20    : {signal.e20:.4f}\n"
        f"Volume    : {signal.vol_ratio:.1f}x avg\n\n"
        f"🔗 [Trade on Bybit]({bybit_url})\n\n"
        f"⏱ {timestamp} WIB | 5m bar closed"
    )

    if signal.sell_signal:
        msg += "\n\n⚠️ WARNING: EMA5 cross di bawah EMA8"

    return msg


async def scan_once(state: BotState, app: Application, notify: bool = True) -> Tuple[int, int]:
    settings = state.settings
    state.purge_expired_cooldowns()

    tickers = await state.bybit.get_spot_tickers()
    candidates = build_scan_candidates(tickers, settings)

    logger.info(
        "Scan tickers=%d filtered=%d top_limit=%d min_24h=%.2f%%",
        len(tickers),
        len(candidates),
        settings.top_gainers_limit,
        settings.min_price24h_pcnt * 100,
    )

    semaphore = asyncio.Semaphore(settings.symbol_concurrency)
    signals: List[CoinSignal] = []

    async def process_symbol(symbol: str) -> None:
        async with semaphore:
            try:
                rows = await state.bybit.get_kline(symbol=symbol, interval="5")
                if len(rows) < settings.kline_limit:
                    return
                df = _to_dataframe(rows)
                sig = evaluate_symbol_signal(symbol, df, settings)
                if not sig:
                    return
                if state.in_cooldown(symbol):
                    return
                signals.append(sig)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Failed symbol=%s: %s", symbol, exc)

    await asyncio.gather(*(process_symbol(symbol) for symbol in candidates))

    signals.sort(key=lambda s: s.rsi)
    selected = signals[: settings.max_alerts_per_scan]

    sent = 0
    if notify:
        for sig in selected:
            text = format_alert(settings, sig)
            send_kwargs: Dict[str, Any] = {
                "chat_id": settings.telegram_chat_id,
                "text": text,
                "parse_mode": ParseMode.MARKDOWN,
                "disable_web_page_preview": True,
            }
            if settings.telegram_message_thread_id is not None:
                send_kwargs["message_thread_id"] = settings.telegram_message_thread_id
            await app.bot.send_message(**send_kwargs)
            state.set_cooldown(sig.symbol)
            sent += 1

    state.last_scan_at = datetime.now(ZoneInfo(settings.timezone))
    logger.info("Scan complete signals=%d sent=%d", len(signals), sent)
    return len(signals), sent


def ensure_authorized(func):
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        state: BotState = context.application.bot_data["state"]
        if not state.is_authorized(update):
            return
        await func(update, context)

    return wrapper


@ensure_authorized
async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    state: BotState = context.application.bot_data["state"]
    s = state.settings
    text = (
        "Bot aktif.\n"
        f"Host primary: `{s.bybit_base_url}`\n"
        f"Host fallback: `{s.bybit_fallback_base_url}`\n"
        f"Topic thread: `{s.telegram_message_thread_id if s.telegram_message_thread_id is not None else 'disabled'}`\n"
        f"Scan interval: `{s.scan_interval_minutes}` menit\n"
        f"Min turnover: `{int(s.min_turnover_usdt):,}` USDT\n"
        f"Min 24h gain: `{s.min_price24h_pcnt * 100:.1f}%`\n"
        f"Top gainers limit: `{s.top_gainers_limit}`\n"
        f"Cooldown: `{s.cooldown_minutes}` menit\n"
        f"Max alert/scan: `{s.max_alerts_per_scan}`"
    )
    await send_text(state, context.application, text, parse_mode=ParseMode.MARKDOWN)


@ensure_authorized
async def status_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    state: BotState = context.application.bot_data["state"]
    state.purge_expired_cooldowns()

    last_scan = state.last_scan_at.strftime("%Y-%m-%d %H:%M:%S") if state.last_scan_at else "belum ada"
    text = (
        f"Cooldown aktif: `{len(state.cooldowns)}`\n"
        f"Last scan: `{last_scan}` WIB\n"
        f"Active host: `{state.bybit.active_base_url}`"
    )
    await send_text(state, context.application, text, parse_mode=ParseMode.MARKDOWN)


@ensure_authorized
async def clear_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    state: BotState = context.application.bot_data["state"]
    state.cooldowns.clear()
    await send_text(state, context.application, "Cooldown direset.")


@ensure_authorized
async def scan_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    state: BotState = context.application.bot_data["state"]
    if state.scan_lock.locked():
        await send_text(state, context.application, "Scan sedang berjalan, coba lagi sebentar.")
        return

    await send_text(state, context.application, "Manual scan dimulai...")
    async with state.scan_lock:
        try:
            total_signals, sent = await scan_once(state, context.application, notify=True)
            await send_text(
                state,
                context.application,
                f"Scan selesai. Candidate signal: {total_signals}, alert terkirim: {sent}.",
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception("Manual scan failed: %s", exc)
            await send_text(state, context.application, f"Scan gagal: {exc}")


async def scan_loop(app: Application) -> None:
    state: BotState = app.bot_data["state"]
    interval = state.settings.scan_interval_minutes * 60

    while True:
        try:
            if not state.scan_lock.locked():
                async with state.scan_lock:
                    await scan_once(state, app, notify=True)
            await asyncio.sleep(interval)
        except asyncio.CancelledError:
            logger.info("Scan loop cancelled")
            raise
        except Exception as exc:  # noqa: BLE001
            logger.exception("Scan loop error: %s", exc)
            await asyncio.sleep(10)


async def post_init(app: Application) -> None:
    state: BotState = app.bot_data["state"]
    state.scan_task = asyncio.create_task(scan_loop(app))
    logger.info("Background scan loop started")


async def post_shutdown(app: Application) -> None:
    state: BotState = app.bot_data["state"]
    if state.scan_task:
        state.scan_task.cancel()
        try:
            await state.scan_task
        except asyncio.CancelledError:
            pass
    await state.bybit.close()
    logger.info("Shutdown complete")


def main() -> None:
    settings = Settings.from_env()
    bybit = BybitClient(settings)
    state = BotState(settings, bybit)

    app = (
        ApplicationBuilder()
        .token(settings.telegram_bot_token)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )

    app.bot_data["state"] = state

    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("status", status_cmd))
    app.add_handler(CommandHandler("clear", clear_cmd))
    app.add_handler(CommandHandler("scan", scan_cmd))

    logger.info("Bot started")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
