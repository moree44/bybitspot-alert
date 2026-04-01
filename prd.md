# PRD: Bybit Spot Scalping Alert Bot (Telegram)

**Versi:** 0.2  
**Tanggal:** 2025-04-01  
**Status:** Planning  
**Label data:** Semua nilai threshold ditandai dengan sumber epistemic-nya.

---

## 1. Ringkasan Produk

Bot Telegram private yang scan pasar spot Bybit setiap 3-5 menit, mendeteksi coin yang memenuhi kombinasi indikator teknikal (Ichimoku Cloud, EMA, RSI, Stochastic, Volume), dan mengirimkan alert scalping ke chat Telegram pribadi.

Bot ini **bukan trading bot** - tidak ada order execution. Fungsinya murni signal/alert untuk keputusan entry manual.

---

## 2. Tujuan & Non-Tujuan

**Tujuan:**
- Deteksi otomatis coin spot Bybit yang memenuhi kondisi "Sniper Buy" berdasarkan Pine Script `Spot Sniper Pullback - Bybit`
- Mengurangi monitoring manual dengan scan tiap N menit
- Memberikan data mentah indikator di setiap alert agar keputusan entry tetap di tangan trader

**Non-Tujuan:**
- Tidak melakukan order otomatis
- Tidak memprediksi harga atau mengklaim akurasi signal
- Tidak multi-user
- Tidak menyimpan histori trade atau PnL

---

## 3. Pengguna

Single user, private use. Bot hanya merespons dari satu `TELEGRAM_CHAT_ID` yang dikonfigurasi via environment variable.

---

## 4. Sumber Data

### 4.1 Bybit V5 REST API (Public - No Auth Required)

[VERIFIED dari Bybit V5 API documentation]

**Host API yang digunakan (dengan fallback):**
- Primary: `https://api.bybit.com`
- Fallback: `https://api.bytick.com`

[Inference] Pada beberapa jaringan/ISP, `api.bybit.com` dapat ter-redirect/blokir. Bot wajib support fallback host agar scan tetap berjalan.

| Endpoint | Kegunaan | Auth |
|---|---|---|
| `GET /v5/market/tickers?category=spot` | Pre-filter: turnover24h, price24hPcnt | Tidak perlu |
| `GET /v5/market/kline?category=spot&symbol={SYM}&interval=5&limit=100` | OHLCV untuk semua kalkulasi indikator | Tidak perlu |

**Jumlah candle yang dibutuhkan:**

| Kebutuhan | Candle |
|---|---|
| Ichimoku Senkou B (52 period) | 52 |
| Displacement offset (26) | +26 |
| Buffer warmup EMA/RSI | +22 |
| **Total fetch** | **100 candle** |

Dengan interval 5 menit, 100 candle = lookback ~8.3 jam.

### 4.2 Pre-screening Sebelum Kalkulasi Indikator

Filter dari `/v5/market/tickers` sebelum fetch kline individual:

```
pair berakhiran USDT
AND turnover24h >= 1,000,000 USDT
AND exclude: USDCUSDT, TUSDUSDT, BUSDUSDT, DAIUSDT
```

[Inference] Threshold `turnover24h >= 1,000,000 USDT` dipilih agar coin punya cukup likuiditas untuk Ichimoku bermakna. Belum divalidasi backtesting.

---

## 5. Spesifikasi Indikator & Threshold

Semua indikator adalah port dari Pine Script `Spot Sniper Pullback - Bybit` ke Python. Timeframe basis: **5 menit**.

---

### 5.1 Parameter Input

[VERIFIED - langsung dari Pine Script yang diberikan]

| Parameter | Nilai |
|---|---|
| RSI Length | 14 |
| RSI Oversold | 30 |
| RSI Overbought | 70 |
| Stoch K | 14 |
| Stoch D | 3 |
| Stoch Low Level | 20 |
| EMA Short | 5 |
| EMA Medium | 8 |
| EMA Long | 20 |
| Tenkan-Sen | 9 |
| Kijun-Sen | 26 |
| Senkou Span B | 52 |
| Displacement | 26 |
| Volume ratio threshold | 1.5x avg 20 bar |

---

### 5.2 Kalkulasi Per Indikator (Python Translation)

#### A. RSI (14)

```python
import pandas_ta as ta

df['rsi']    = ta.rsi(df['close'], length=14)
rsi_val      = df['rsi'].iloc[-2]
rsi_val_prev = df['rsi'].iloc[-3]
```

#### B. Stochastic (14, 3, 3)

```python
stoch        = ta.stoch(df['high'], df['low'], df['close'], k=14, d=3, smooth_k=3)
df['stoch_k'] = stoch['STOCHk_14_3_3']
df['stoch_d'] = stoch['STOCHd_14_3_3']

stoch_k      = df['stoch_k'].iloc[-2]
stoch_k_prev = df['stoch_k'].iloc[-3]
stoch_d      = df['stoch_d'].iloc[-2]
stoch_d_prev = df['stoch_d'].iloc[-3]
```

#### C. EMA 5, 8, 20

```python
df['ema5']  = ta.ema(df['close'], length=5)
df['ema8']  = ta.ema(df['close'], length=8)
df['ema20'] = ta.ema(df['close'], length=20)

e5      = df['ema5'].iloc[-2]
e5_prev = df['ema5'].iloc[-3]
e8      = df['ema8'].iloc[-2]
e8_prev = df['ema8'].iloc[-3]
e20     = df['ema20'].iloc[-2]
close   = df['close'].iloc[-2]
```

#### D. Ichimoku Cloud

```python
def donchian(df, length):
    return (df['high'].rolling(length).max() + df['low'].rolling(length).min()) / 2

df['tenkan']  = donchian(df, 9)
df['kijun']   = donchian(df, 26)
df['senkouA'] = (df['tenkan'] + df['kijun']) / 2
df['senkouB'] = donchian(df, 52)
```

**CATATAN KRITIS - Displacement:**

Di Pine Script, `senkouA[displacement]` dengan `offset=26` berarti cloud di-plot 26 candle ke depan di chart. Efeknya: harga saat ini dibandingkan dengan Senkou A/B yang dikalkulasi **26 candle lalu**.

Di Python:

```python
# close menggunakan candle closed iloc[-2], jadi cloud referensi = 26 candle sebelum itu
# iloc[-28] = candle ke-26 sebelum candle sinyal (closed)
senkou_a_ref = df['senkouA'].iloc[-2 - 26]
senkou_b_ref = df['senkouB'].iloc[-2 - 26]

is_above_cloud = (close > senkou_a_ref) and (close > senkou_b_ref)
```

[Inference] Jika displacement ini diimplementasikan keliru (misal menggunakan `iloc[-1]`), kondisi `isAboveCloud` akan berbeda dari TradingView. Wajib diverifikasi manual.

#### E. Volume Spike

```python
df['vol_avg20'] = df['volume'].rolling(20).mean()

vol_current = df['volume'].iloc[-2]
vol_avg     = df['vol_avg20'].iloc[-2]

is_high_vol = vol_current > (vol_avg * 1.5)
```

---

### 5.3 Logika Signal

#### Helper: Crossover & Crossunder

```python
def crossover(a_now, a_prev, b_now, b_prev):
    """a melintasi b dari bawah ke atas."""
    return (a_prev < b_prev) and (a_now > b_now)

def crossunder(a_now, a_prev, b_now, b_prev):
    """a melintasi b dari atas ke bawah."""
    return (a_prev > b_prev) and (a_now < b_now)
```

#### Kondisi rsiReverse

```python
# Skenario 1: RSI baru saja keluar dari zona oversold
rsi_cross_oversold = crossover(rsi_val, rsi_val_prev, 30, 30)

# Skenario 2: RSI di zona 30-45 DAN Stoch K baru cross di atas Stoch D
rsi_in_zone       = (rsi_val > 30) and (rsi_val < 45)
stoch_cross_in_zone = crossover(stoch_k, stoch_k_prev, stoch_d, stoch_d_prev)

rsi_reverse = rsi_cross_oversold or (rsi_in_zone and stoch_cross_in_zone)
```

#### Kondisi stochCrossUp

```python
# Stoch K crossover D, dan K masih di bawah 40
stoch_cross_up = crossover(stoch_k, stoch_k_prev, stoch_d, stoch_d_prev) and (stoch_k < 40)
```

#### FINAL BUY SIGNAL

```python
buy_signal = (
    is_above_cloud and
    is_high_vol and
    (rsi_reverse or stoch_cross_up) and
    (close > e20)
)
```

[VERIFIED] Logic ini adalah port 1:1 dari Pine Script yang diberikan.

#### SELL SIGNAL (konteks informasi di alert, bukan trigger alert terpisah)

```python
sell_signal = (
    crossunder(e5, e5_prev, e8, e8_prev) or
    (rsi_val > 70)
)
```

Ditampilkan sebagai peringatan di badan alert jika True bersamaan dengan `buy_signal`.

---

## 6. Format Alert Telegram

### 6.1 Template Pesan (Port dari Pine Script)

[VERIFIED - langsung dari Pine Script yang diberikan]

Format menggunakan Markdown Telegram (parse_mode="Markdown"):

```
🎯 *SPOT SNIPER BUY: XYZ*

💰 Price: 0.4521 USDT
📊 Vol: High Momentum
☁️ Trend: Above Cloud (Bullish)
🚀 Target TP (2.5%): 0.4634 USDT

📈 *Detail Indikator*
RSI(14)   : 32.1
Stoch K/D : 22.4 / 19.8
EMA 5/8   : 0.4510 / 0.4492
EMA 20    : 0.4430
Volume    : 2.1x avg

🔗 [Trade on Bybit](https://www.bybit.com/en-US/trade/spot/XYZ/USDT)

⏱ 14:32:05 WIB | 5m bar closed
```

Jika `sell_signal` True bersamaan:

```
⚠️ WARNING: EMA5 cross di bawah EMA8
```

### 6.2 Python Implementation

```python
def format_alert(symbol: str, close: float, rsi: float,
                 stoch_k: float, stoch_d: float,
                 e5: float, e8: float, e20: float,
                 vol_ratio: float, sell_signal: bool) -> str:

    # Strip USDT suffix untuk URL dan display
    # Contoh: "XYZUSDT" -> "XYZ"
    base_coin = symbol.replace("USDT", "")

    tp_25 = close * 1.025
    bybit_url = f"https://www.bybit.com/en-US/trade/spot/{base_coin}/USDT"

    msg = (
        f"🎯 *SPOT SNIPER BUY: {base_coin}*\n\n"
        f"💰 Price: {close:.4f} USDT\n"
        f"📊 Vol: High Momentum\n"
        f"☁️ Trend: Above Cloud (Bullish)\n"
        f"🚀 Target TP (2.5%): {tp_25:.4f} USDT\n\n"
        f"📈 *Detail Indikator*\n"
        f"RSI(14)   : {rsi:.1f}\n"
        f"Stoch K/D : {stoch_k:.1f} / {stoch_d:.1f}\n"
        f"EMA 5/8   : {e5:.4f} / {e8:.4f}\n"
        f"EMA 20    : {e20:.4f}\n"
        f"Volume    : {vol_ratio:.1f}x avg\n\n"
        f"🔗 [Trade on Bybit]({bybit_url})\n\n"
        f"⏱ {{timestamp}} WIB | 5m bar closed"
    )

    if sell_signal:
        msg += "\n\n⚠️ WARNING: EMA5 cross di bawah EMA8"

    return msg
```

### 6.3 Catatan Penting: `freq_once_per_bar_close`

[VERIFIED - dari Pine Script yang diberikan] Pine Script menggunakan `alert.freq_once_per_bar_close`, artinya alert hanya trigger saat **candle 5 menit sudah ditutup**, bukan saat candle masih berjalan.

Di Python, ini diimplementasikan dengan selalu menggunakan **`iloc[-2]` sebagai candle sinyal**, bukan `iloc[-1]`:

```python
# iloc[-1] = candle yang sedang terbentuk (BELUM closed) -> JANGAN digunakan untuk signal
# iloc[-2] = candle terakhir yang sudah closed -> ini yang digunakan untuk evaluasi signal

rsi_val      = df['rsi'].iloc[-2]       # candle closed
rsi_val_prev = df['rsi'].iloc[-3]       # candle sebelumnya
close        = df['close'].iloc[-2]     # harga close candle yang sudah selesai
# dst untuk semua indikator
```

Dengan pendekatan ini, setiap kali bot scan (misal tiap 3 menit), ia mengevaluasi candle 5m yang terakhir closed - ekuivalen dengan `freq_once_per_bar_close` di Pine Script.

---

## 7. Cooldown & Anti-Spam

- Tiap coin yang sudah di-alert masuk cooldown **30 menit**
- Selama cooldown, coin yang sama tidak di-alert meski signal masih aktif
- Cooldown: in-memory dict `{ "XYZUSDT": datetime_last_alert }`
- Reset saat bot restart (acceptable untuk v1)
- Maksimal **5 alert per siklus scan** - jika lebih, prioritaskan coin dengan RSI terendah

---

## 8. Arsitektur Teknis

### Stack

| Komponen | Library |
|---|---|
| Bahasa | Python 3.11+ |
| Telegram | `python-telegram-bot` >= 20.x (async) |
| HTTP Client | `httpx` (async) |
| Indikator | `pandas` + `pandas-ta` |
| Scheduler | `asyncio.sleep` loop |
| Config | `.env` + `python-dotenv` |
| Deploy | VPS Ubuntu / Raspberry Pi |

### Alur Kerja Per Siklus Scan

```
[asyncio sleep N menit]
        |
        v
[GET /v5/market/tickers - semua spot USDT]
        |
        v
[Jika gagal network/TLS/redirect blokir -> switch ke host fallback]
        |
        v
[Pre-filter: turnover >= 1M, exclude stables]
        |
        v
[Untuk setiap coin yang lolos]
        |
        v
[GET /v5/market/kline 5m, 100 candle]
        |
        v
[Kalkulasi: RSI, Stoch K/D, EMA 5/8/20,
 Ichimoku Tenkan/Kijun/SenkouA/B,
 Volume ratio]
        |
        v
[Evaluasi buy_signal]
        |
        v
[Cek cooldown - skip jika < 30 menit]
        |
        v
[Tambahkan ke candidates list]
        |
        v
[Sort by RSI terendah, ambil top 5]
        |
        v
[Kirim alert Telegram + update cooldown]
```

### Environment Variables (.env)

```env
TELEGRAM_BOT_TOKEN=
TELEGRAM_CHAT_ID=

BYBIT_BASE_URL=https://api.bybit.com
BYBIT_FALLBACK_BASE_URL=https://api.bytick.com

SCAN_INTERVAL_MINUTES=3
MIN_TURNOVER_USDT=1000000

RSI_LENGTH=14
RSI_OVERSOLD=30
RSI_OVERBOUGHT=70
STOCH_K=14
STOCH_D=3
STOCH_LOW=20
EMA_SHORT=5
EMA_MED=8
EMA_LONG=20
TENKAN_LEN=9
KIJUN_LEN=26
SENKOU_B_LEN=52
DISPLACEMENT=26
VOLUME_RATIO=1.5
KLINE_LIMIT=100

COOLDOWN_MINUTES=30
MAX_ALERTS_PER_SCAN=5
```

---

## 9. Command Telegram

| Command | Fungsi |
|---|---|
| `/start` | Konfirmasi bot aktif + tampilkan config |
| `/status` | Jumlah cooldown aktif + waktu scan terakhir |
| `/clear` | Reset semua cooldown |
| `/scan` | Trigger manual scan sekali jalan |

---

## 10. Error Handling

| Kondisi | Handling |
|---|---|
| Bybit API timeout | Retry 1x setelah 5 detik, skip cycle jika masih gagal |
| Bybit host utama gagal (DNS/TLS/redirect ke halaman blokir) | Switch ke `BYBIT_FALLBACK_BASE_URL`, retry request sekali, log warning host failover |
| HTTP 429 rate limit | Skip cycle, log warning |
| Kline data < 100 candle | Skip coin |
| NaN pada output indikator | Skip coin |
| Telegram send error | Log error, lanjut cycle |
| Pesan dari Chat ID tidak terdaftar | Tidak merespons |

---

## 11. Validasi Wajib Setelah Implementasi

[Inference] Seluruh logika adalah port Pine Script ke Python. Perbedaan kecil pada warmup EMA, smoothing Stochastic, atau displacement Ichimoku dapat menghasilkan signal yang berbeda dari TradingView.

**Prosedur validasi minimum sebelum bot dipercaya:**

1. Jalankan bot dalam mode `dry-run` (print ke terminal, tidak kirim Telegram)
2. Pilih 3-5 coin secara manual di Bybit
3. Buka TradingView dengan Pine Script yang sama, timeframe 5m
4. Bandingkan output bot vs shape `SNIPER BUY` di TradingView pada candle yang sama
5. Jika ada perbedaan - periksa displacement Ichimoku (`iloc[-28]` saat sinyal pakai `iloc[-2]`) terlebih dahulu

---

## 12. Yang Tidak Termasuk v1

- Websocket realtime (polling REST saja)
- Histori alert ke database
- Backtest engine
- Chikou Span Ichimoku
- Multi-timeframe analysis
- Sell/TP alert otomatis
- Support futures / perpetual

---

## 13. Risiko

Cannot be verified with available data: Win rate atau expected value dari kombinasi signal ini tidak dapat diestimasi tanpa backtesting pada data historis Bybit aktual.

[Inference] Pada kondisi market sideways, filter `isAboveCloud` kemungkinan jarang terpenuhi sehingga alert sangat jarang muncul. Ini expected behavior bukan bug.

---

## 14. Kriteria Done (v1)

- [ ] Bot aktif dan merespons `/start`
- [ ] Scan otomatis tiap N menit sesuai config
- [ ] Semua 5 indikator terhitung dengan benar (diverifikasi vs TradingView)
- [ ] Displacement Ichimoku diimplementasikan dengan `iloc[-28]` (karena sinyal pakai candle closed `iloc[-2]`)
- [ ] Alert terkirim ke Telegram dengan format lengkap
- [ ] Cooldown berfungsi
- [ ] Error tidak menyebababkan crash
- [ ] Semua parameter bisa diubah via `.env`
- [ ] Bot hanya merespons Chat ID terdaftar
- [ ] Validasi manual vs TradingView selesai pada minimal 3 coin

---

*Living document. Kirimkan tambahan indikator atau modifikasi logic untuk dimasukkan ke versi berikutnya.*
