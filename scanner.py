# scanner.py
# Market scanner with pre-breakout signals & Discord alerts

import os, time, json, requests, traceback
import yfinance as yf
from datetime import datetime, timedelta

# ---------------- CONFIG ----------------
MAX_TICKERS = 1000
BATCH_SIZE = 50
RATE_SLEEP = 1.0
STATE_FILE = "state.json"

GAP_THRESHOLD = 3.0
VOLUME_MULTIPLIER = 2.0
BREAKOUT_LOOKBACK = 20
SENTIMENT_POSITIVE = 0.2
THRESHOLDS = [5, 10, 20]
NEWS_WINDOW_DAYS = 2

FINNHUB_API_KEY = os.environ.get("FINNHUB_API_KEY", "").strip()
DISCORD_WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()

if not FINNHUB_API_KEY or not DISCORD_WEBHOOK_URL:
raise SystemExit("Missing FINNHUB_API_KEY or DISCORD_WEBHOOK_URL.")

def now_ts(): return int(time.time())
def load_state():
try: return json.load(open(STATE_FILE)) if os.path.exists(STATE_FILE) else {}
except: return {}
def save_state(state):
try: json.dump(state, open(STATE_FILE, "w"), indent=2)
except: pass

def get_tickers(state):
tickers = state.get("tickers")
if tickers: return tickers
url = f"https://finnhub.io/api/v1/stock/symbol?exchange=US&token={FINNHUB_API_KEY}"
r = requests.get(url, timeout=15); r.raise_for_status()
data = r.json()
tickers = [s["symbol"] for s in data if "symbol" in s][:MAX_TICKERS]
state["tickers"] = tickers; save_state(state)
return tickers

def batches_for_run(tickers):
if not tickers: return [], 0, 0
slot = int(time.time() // 300)
batches = [tickers[i:i+BATCH_SIZE] for i in range(0, len(tickers), BATCH_SIZE)]
idx = slot % len(batches)
return batches[idx], idx, len(batches)

def fetch_news_headlines(ticker):
to_date = datetime.utcnow().date()
from_date = (datetime.utcnow()-timedelta(days=NEWS_WINDOW_DAYS)).date()
url = f"https://finnhub.io/api/v1/company-news?symbol={ticker}&from={from_date}&to={to_date}&token={FINNHUB_API_KEY}"
try: return requests.get(url, timeout=8).json()[:3]
except: return []

def fetch_news_sentiment(ticker):
url = f"https://finnhub.io/api/v1/news-sentiment?symbol={ticker}&token={FINNHUB_API_KEY}"
try:
data = requests.get(url, timeout=8).json()
bp = data.get("sentiment", {}).get("bullishPercent")
return float(bp)/100.0 if bp else None
except: return None

def send_discord(subject, body):
payload = {"content": f"**{subject}**\n```{body[:1900]}```"}
try: return requests.post(DISCORD_WEBHOOK_URL, json=payload, timeout=10).status_code in (200,204)
except: return False

def analyze_ticker(ticker, alerts_sent):
try:
t = yf.Ticker(ticker)
hist = t.history(period="1mo", interval="1d")
if hist is None or hist.empty: return None
today, yesterday = hist.iloc[-1], hist.iloc[-2]
price, prev_close = float(today["Close"]), float(yesterday["Close"])
if prev_close<=0: return None
change_pct = (price-prev_close)/prev_close*100
vol_today, avg_vol = int(today["Volume"]), int(hist["Volume"].shift(1).tail(30).mean())
gap_pct = (float(today["Open"])-prev_close)/prev_close*100
triggers = []
if gap_pct>=GAP_THRESHOLD: triggers.append(f"Gap {gap_pct:.1f}%")
if vol_today>(VOLUME_MULTIPLIER*avg_vol): triggers.append("Unusual Vol")
if price>hist["High"].shift(1).tail(BREAKOUT_LOOKBACK).max(): triggers.append("Breakout 20d")
sent = fetch_news_sentiment(ticker)
if sent and sent>=SENTIMENT_POSITIVE: triggers.append("Positive News")
new_th = [th for th in THRESHOLDS if change_pct>=th and th not in alerts_sent.get(ticker,[])]
prebreak = len(triggers)>=2 and not alerts_sent.get(ticker,[])

if new_th or prebreak:
headlines = "\n".join([f"- {n['headline']}" for n in fetch_news_headlines(ticker)]) or "No news."
body = f"Price: {price:.2f} | {change_pct:.1f}%\nVol: {vol_today:,} avg {avg_vol:,}\n{headlines}"
if new_th:
for th in new_th: send_discord(f"🚀 {ticker} +{th}% move", body)
if prebreak: send_discord(f"⚡ PRE-BREAKOUT {ticker}: {', '.join(triggers)}", body)
alerts_sent[ticker]=alerts_sent.get(ticker,[])+new_th
if prebreak: alerts_sent[ticker].append("prebreak")
return alerts_sent
except: return alerts_sent

def main():
state = load_state()
alerts_sent = state.get("alerts_sent",{})
tickers = get_tickers(state)
batch, idx, total = batches_for_run(tickers)
print(f"Scanning {len(batch)} tickers (batch {idx+1}/{total})")
for t in batch:
alerts_sent = analyze_ticker(t, alerts_sent); time.sleep(RATE_SLEEP)
state["alerts_sent"]=alerts_sent; save_state(state)

if __name__=="__main__": main()
