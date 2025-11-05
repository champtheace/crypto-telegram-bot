import os
import asyncio
import logging
from typing import Optional, Dict

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from telegram import Update
from telegram.ext import ApplicationBuilder, CommandHandler, ContextTypes

# =========================
# 🔧 CONFIG — paste your keys here
# =========================
TELEGRAM_TOKEN = "8276174816:AAEoMIfen8UVeqoSaN3QlJK4XbNAhTiOs9w"
CMC_API_KEY = "96c6a71fb58f4124856e094d69b20fc6"
BINANCE_API_KEY = ""

# =========================
# 📝 LOGGING
# =========================
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("crypto-bot")

# =========================
# 🌐 HTTP SESSION
# =========================
def http_session() -> requests.Session:
    s = requests.Session()
    retries = Retry(
        total=3,
        backoff_factor=0.8,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET"],
        raise_on_status=False,
    )
    s.headers.update({
        "User-Agent": "Mozilla/5.0 CryptoInfoBot/1.0",
        "Accept": "application/json",
        "Connection": "keep-alive",
    })
    s.mount("https://", HTTPAdapter(max_retries=retries))
    s.mount("http://", HTTPAdapter(max_retries=retries))
    return s

SESSION = http_session()

# =========================
# 🔗 ENDPOINTS
# =========================
CMC_QUOTES = "https://pro-api.coinmarketcap.com/v1/cryptocurrency/quotes/latest"
CMC_MAP    = "https://pro-api.coinmarketcap.com/v1/cryptocurrency/map"
COINGECKO_BASE = "https://api.coingecko.com/api/v3"
COINCAP_ASSET = "https://api.coincap.io/v2/assets/"
COINPAPRIKA_SEARCH = "https://api.coinpaprika.com/v1/search"
COINPAPRIKA_TICKER = "https://api.coinpaprika.com/v1/tickers/"
DEFI_LLAMA_PROTOCOLS = "https://api.llama.fi/protocols"
DEFI_LLAMA_TVL = "https://api.llama.fi/tvl/"
COINALYZE_OI = "https://api.coinalyze.net/v1/open-interest-aggregated-ohlc"
BINANCE_OI_NOW = "https://fapi.binance.com/fapi/v1/openInterest"

# =========================
# 💄 FORMATTERS
# =========================
def fmt_usd(x: Optional[float]) -> str:
    if x is None: return "-"
    try: v = float(x)
    except: return "-"
    sign = "-" if v < 0 else ""
    v = abs(v)
    for unit, thr in [("T", 1e12), ("B", 1e9), ("M", 1e6), ("K", 1e3)]:
        if v >= thr:
            return f"{sign}${v/thr:,.2f}{unit}"
    return f"{sign}${v:,.2f}"

def fmt_num(x: Optional[float]) -> str:
    if x is None: return "-"
    try: v = float(x)
    except: return "-"
    return f"{v:,.0f}" if v >= 1 else f"{v:.8f}".rstrip("0").rstrip(".")

# =========================
# 🪙 PRICE FETCHERS
# =========================
def _cmc_fetch(symbol_or_id: str) -> Optional[dict]:
    if not CMC_API_KEY:
        return None
    headers = {"X-CMC_PRO_API_KEY": CMC_API_KEY}
    sym = symbol_or_id.strip().upper()

    try:
        r = SESSION.get(CMC_QUOTES, headers=headers, params={"symbol": sym, "convert": "USD"}, timeout=20)
        if r.ok:
            j = r.json()
            data = (j.get("data") or {}).get(sym)
            if isinstance(data, list) and data: 
                data = data[0]
            if isinstance(data, dict):
                q = (data.get("quote") or {}).get("USD") or {}
                return {
                    "name": data.get("name"),
                    "symbol": data.get("symbol", "").upper(),
                    "price": q.get("price"),
                    "mcap": q.get("market_cap"),
                    "circ": data.get("circulating_supply"),
                    "total": data.get("max_supply") or data.get("total_supply"),
                }
    except Exception as e:
        log.error(f"CMC symbol fetch error: {e}")

    try:
        m = SESSION.get(CMC_MAP, headers=headers, params={"symbol": sym}, timeout=20)
        if m.ok:
            arr = m.json().get("data") or []
            cmc_id = next((it.get("id") for it in arr if (it.get("symbol") or "").upper() == sym), arr[0].get("id") if arr else None)
            if cmc_id:
                r = SESSION.get(CMC_QUOTES, headers=headers, params={"id": cmc_id, "convert": "USD"}, timeout=20)
                if r.ok:
                    j = r.json()
                    data = (j.get("data") or {}).get(str(cmc_id)) or {}
                    q = (data.get("quote") or {}).get("USD") or {}
                    return {
                        "name": data.get("name"),
                        "symbol": (data.get("symbol") or "").upper(),
                        "price": q.get("price"),
                        "mcap": q.get("market_cap"),
                        "circ": data.get("circulating_supply"),
                        "total": data.get("max_supply") or data.get("total_supply"),
                    }
    except Exception as e:
        log.error(f"CMC map fetch error: {e}")
    return None

def _cg_get(path: str, params: Dict = None, timeout: int = 20) -> Dict:
    url = f"{COINGECKO_BASE}{path}"
    r = SESSION.get(url, params=params or {}, timeout=timeout)
    if not r.ok: 
        raise RuntimeError(f"CG HTTP {r.status_code}")
    return r.json()

def _coincap_fetch(symbol_or_id: str) -> Optional[Dict]:
    try:
        url = COINCAP_ASSET + symbol_or_id.lower()
        j = SESSION.get(url, timeout=20).json()
        d = j.get("data") or {}
        return {
            "name": d.get("name"),
            "symbol": (d.get("symbol") or "").upper(),
            "price": float(d["priceUsd"]) if d.get("priceUsd") else None,
            "mcap": float(d["marketCapUsd"]) if d.get("marketCapUsd") else None,
            "circ": float(d["supply"]) if d.get("supply") else None,
            "total": float(d["maxSupply"]) if d.get("maxSupply") else None,
        }
    except Exception as e:
        log.error(f"CoinCap fetch error: {e}")
        return None

def _coinpaprika_fetch(symbol_or_id: str) -> Optional[Dict]:
    try:
        q = SESSION.get(COINPAPRIKA_SEARCH, params={"q": symbol_or_id, "c": "currencies"}, timeout=20).json()
        items = q.get("currencies") or []
        coin_id = next((it.get("id") for it in items if symbol_or_id.lower() in [it.get("symbol","").lower(), it.get("id","").lower(), it.get("name","").lower()]), items[0].get("id") if items else None)
        if not coin_id: 
            return None
        tick = SESSION.get(COINPAPRIKA_TICKER + coin_id, timeout=20).json()
        qusd = tick.get("quotes", {}).get("USD", {})
        return {
            "name": tick.get("name"),
            "symbol": (tick.get("symbol") or "").upper(),
            "price": qusd.get("price"),
            "mcap": qusd.get("market_cap"),
            "circ": tick.get("circulating_supply"),
            "total": tick.get("max_supply") or tick.get("total_supply"),
        }
    except Exception as e:
        log.error(f"CoinPaprika fetch error: {e}")
        return None

def get_coin_data(coin_id_or_symbol: str) -> Optional[Dict]:
    key = coin_id_or_symbol.strip().lower()
    for fetcher in [_cmc_fetch, _coincap_fetch, _coinpaprika_fetch]:
        out = fetcher(key)
        if out:
            log.info(f"Price source: {fetcher.__name__} ({out.get('symbol')})")
            return out
    
    # CoinGecko fallback
    try:
        s = _cg_get("/search", params={"query": key}, timeout=20)
        coins = s.get("coins") or []
        if coins:
            cg_id = coins[0]["id"]
            j = _cg_get(f"/coins/{cg_id}", params={"market_data": "true"}, timeout=20)
            md = j.get("market_data", {})
            return {
                "name": j.get("name"),
                "symbol": (j.get("symbol") or "").upper(),
                "price": (md.get("current_price") or {}).get("usd"),
                "mcap": (md.get("market_cap") or {}).get("usd"),
                "circ": md.get("circulating_supply"),
                "total": md.get("max_supply") or md.get("total_supply"),
            }
    except Exception as e:
        log.error(f"CoinGecko fetch error: {e}")
    
    return None

# =========================
# 📊 TVL FETCHER (DeFiLlama)
# =========================
def get_chain_tvl(chain_name: str) -> Optional[Dict]:
    """Fetch TVL for a specific blockchain chain"""
    try:
        r = SESSION.get(DEFI_LLAMA_CHAINS, timeout=20)
        if not r.ok:
            log.error(f"DeFiLlama chains fetch failed: {r.status_code}")
            return None
        
        chains = r.json()
        chain_lower = chain_name.lower()
        
        # Search for matching chain
        matching = [c for c in chains if chain_lower in c.get("name", "").lower() or chain_lower == c.get("gecko_id", "").lower()]
        
        if not matching:
            return None
        
        # Get the best match
        chain = matching[0]
        
        return {
            "name": chain.get("name"),
            "tvl": chain.get("tvl"),
            "token_symbol": chain.get("tokenSymbol"),
            "cmc_id": chain.get("cmcId"),
            "type": "chain"
        }
    except Exception as e:
        log.error(f"DeFiLlama chain TVL fetch error: {e}")
        return None

def get_protocol_tvl(protocol_name: str) -> Optional[Dict]:
    """Fetch TVL for a specific DeFi protocol"""
    try:
        r = SESSION.get(DEFI_LLAMA_PROTOCOLS, timeout=20)
        if not r.ok:
            log.error(f"DeFiLlama protocols fetch failed: {r.status_code}")
            return None
        
        protocols = r.json()
        protocol_lower = protocol_name.lower()
        
        # Search for matching protocol
        matching = [p for p in protocols if protocol_lower in p.get("name", "").lower() or protocol_lower in p.get("symbol", "").lower()]
        
        if not matching:
            return None
        
        # Get the best match (highest TVL)
        best_match = max(matching, key=lambda x: x.get("tvl", 0))
        
        return {
            "name": best_match.get("name"),
            "tvl": best_match.get("tvl"),
            "change_1d": best_match.get("change_1d"),
            "change_7d": best_match.get("change_7d"),
            "mcap": best_match.get("mcap"),
            "type": "protocol"
        }
    except Exception as e:
        log.error(f"DeFiLlama protocol TVL fetch error: {e}")
        return None

def get_tvl_data(name: str) -> Optional[Dict]:
    """Fetch TVL data - tries chains first, then protocols"""
    # Try chain first
    chain_data = get_chain_tvl(name)
    if chain_data:
        log.info(f"Found chain TVL for {name}")
        return chain_data
    
    # Fallback to protocol
    protocol_data = get_protocol_tvl(name)
    if protocol_data:
        log.info(f"Found protocol TVL for {name}")
        return protocol_data
    
    return None

# =========================
# 📈 OPEN INTEREST FETCHER (Binance)
# =========================
def get_binance_oi(symbol: str) -> Optional[Dict]:
    try:
        # Format symbol for Binance futures (e.g., BTCUSDT)
        binance_symbol = f"{symbol.upper()}USDT"
        
        r = SESSION.get(BINANCE_OI_NOW, params={"symbol": binance_symbol}, timeout=20)
        if not r.ok:
            log.error(f"Binance OI fetch failed: {r.status_code}")
            return None
        
        data = r.json()
        
        return {
            "symbol": data.get("symbol"),
            "open_interest": float(data.get("openInterest", 0)),
            "timestamp": data.get("time"),
        }
    except Exception as e:
        log.error(f"Binance OI fetch error: {e}")
        return None

# =========================
# 🤖 TELEGRAM COMMANDS
# =========================
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🚀 Welcome to Crypto Info Bot!\n\n"
        "Available commands:\n"
        "/price <symbol> - Get coin price and info\n"
        "/tvl <name> - Get TVL from DeFiLlama\n"
        "/oi <symbol> - Get Open Interest from Binance\n"
        "/all <symbol> - Get all data (price, TVL, OI)\n"
        "/help - Show this message"
    )

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "📊 Crypto Info Bot Commands:\n\n"
        "/price <symbol> - Get price, market cap, and supply info\n"
        "Example: /price btc\n\n"
        "/tvl <name> - Get Total Value Locked from DeFiLlama\n"
        "Example: /tvl aave\n\n"
        "/oi <symbol> - Get Open Interest from Binance\n"
        "Example: /oi btc\n\n"
        "/all <symbol> - Get all available data\n"
        "Example: /all eth\n\n"
        "/help - Show this help message"
    )

async def price_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("❌ Please provide a coin symbol.\nExample: /price btc")
        return
    
    symbol = context.args[0]
    await update.message.reply_text(f"🔍 Fetching price data for {symbol.upper()}...")
    
    data = get_coin_data(symbol)
    
    if not data:
        await update.message.reply_text(f"❌ Could not find price data for '{symbol}'. Please check the symbol and try again.")
        return
    
    msg = f"💰 {data.get('name', 'Unknown')} ({data.get('symbol', 'N/A')})\n\n"
    msg += f"💵 Price: {fmt_usd(data.get('price'))}\n"
    msg += f"📊 Market Cap: {fmt_usd(data.get('mcap'))}\n"
    msg += f"🔄 Circulating: {fmt_num(data.get('circ'))}\n"
    msg += f"🎯 Max Supply: {fmt_num(data.get('total'))}\n"
    
    await update.message.reply_text(msg)

async def tvl_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("❌ Please provide a chain or protocol name.\nExample: /tvl linea or /tvl ethereum or /tvl aave")
        return
    
    name = " ".join(context.args)
    await update.message.reply_text(f"🔍 Fetching TVL data for {name}...")
    
    data = get_tvl_data(name)
    
    if not data:
        await update.message.reply_text(f"❌ Could not find TVL data for '{name}'. Try a blockchain name (ethereum, linea, arbitrum) or DeFi protocol (aave, uniswap, curve).")
        return
    
    data_type = data.get('type', 'unknown')
    
    if data_type == 'chain':
        msg = f"⛓️ {data.get('name', 'Unknown')} (Blockchain)\n\n"
        msg += f"💎 Total TVL: {fmt_usd(data.get('tvl'))}\n"
        if data.get('token_symbol'):
            msg += f"🪙 Token: {data.get('token_symbol')}\n"
    else:
        msg = f"🏦 {data.get('name', 'Unknown')} (Protocol)\n\n"
        msg += f"💎 TVL: {fmt_usd(data.get('tvl'))}\n"
        
        if data.get('change_1d'):
            change = data.get('change_1d')
            emoji = "📈" if change > 0 else "📉"
            msg += f"{emoji} 24h Change: {change:+.2f}%\n"
        
        if data.get('change_7d'):
            change = data.get('change_7d')
            emoji = "📈" if change > 0 else "📉"
            msg += f"{emoji} 7d Change: {change:+.2f}%\n"
        
        if data.get('mcap'):
            msg += f"📊 Market Cap: {fmt_usd(data.get('mcap'))}\n"
    
    await update.message.reply_text(msg)

async def oi_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("❌ Please provide a coin symbol.\nExample: /oi btc")
        return
    
    symbol = context.args[0]
    await update.message.reply_text(f"🔍 Fetching Open Interest for {symbol.upper()}...")
    
    data = get_binance_oi(symbol)
    
    if not data:
        await update.message.reply_text(f"❌ Could not find Open Interest data for '{symbol}'. Make sure it's available on Binance Futures.")
        return
    
    msg = f"📈 Open Interest - {data.get('symbol', 'N/A')}\n\n"
    msg += f"🎯 Open Interest: {fmt_num(data.get('open_interest'))} contracts\n"
    msg += f"\n💡 Data from Binance Futures"
    
    await update.message.reply_text(msg)

async def all_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("❌ Please provide a coin symbol.\nExample: /all btc")
        return
    
    symbol = context.args[0]
    await update.message.reply_text(f"🔍 Fetching all data for {symbol.upper()}...")
    
    # Get price data
    price_data = get_coin_data(symbol)
    
    if not price_data:
        await update.message.reply_text(f"❌ Could not find data for '{symbol}'.")
        return
    
    coin_name = price_data.get('name', symbol)
    
    msg = f"📊 {coin_name} ({price_data.get('symbol', 'N/A')})\n"
    msg += "=" * 30 + "\n\n"
    
    # Price info
    msg += "💰 PRICE DATA\n"
    msg += f"💵 Price: {fmt_usd(price_data.get('price'))}\n"
    msg += f"📊 Market Cap: {fmt_usd(price_data.get('mcap'))}\n"
    msg += f"🔄 Circulating: {fmt_num(price_data.get('circ'))}\n"
    msg += f"🎯 Max Supply: {fmt_num(price_data.get('total'))}\n\n"
    
    # TVL data
    tvl_data = get_tvl_data(coin_name)
    if tvl_data:
        msg += "🏦 TVL DATA (DeFiLlama)\n"
        msg += f"💎 TVL: {fmt_usd(tvl_data.get('tvl'))}\n"
        if tvl_data.get('change_1d'):
            msg += f"📈 24h: {tvl_data.get('change_1d'):+.2f}%\n"
        msg += "\n"
    
    # OI data
    oi_data = get_binance_oi(symbol)
    if oi_data:
        msg += "📈 OPEN INTEREST (Binance)\n"
        msg += f"🎯 OI: {fmt_num(oi_data.get('open_interest'))} contracts\n"
    
    await update.message.reply_text(msg)

# =========================
# 🚀 MAIN
# =========================
def main():
    if not TELEGRAM_TOKEN:
        log.error("❌ TELEGRAM_TOKEN is not set!")
        return
    
    log.info("🚀 Starting Crypto Info Bot...")
    
    app = ApplicationBuilder().token(TELEGRAM_TOKEN).build()
    
    # Register command handlers
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("price", price_command))
    app.add_handler(CommandHandler("tvl", tvl_command))
    app.add_handler(CommandHandler("oi", oi_command))
    app.add_handler(CommandHandler("all", all_command))
    
    log.info("✅ Bot is running! Press Ctrl+C to stop.")
    app.run_polling()

if __name__ == "__main__":
    main()