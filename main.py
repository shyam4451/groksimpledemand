from fastapi import FastAPI, Query, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from typing import List, Dict
from datetime import datetime, timedelta
import httpx

from demand_zone import DemandZoneDetector

app = FastAPI(title="Demand Zone Scanner")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

detector = DemandZoneDetector()

SYMBOL_TO_SECURITY_ID = {
    "RELIANCE": "2885", "TCS": "11536", "HDFCBANK": "1333", "INFY": "1594",
    "SBIN": "3045", "ICICIBANK": "4963", "ITC": "1660", "BAJFINANCE": "317",
    "SUNPHARMA": "3351", "TATAMOTORS": "3456", "WIPRO": "3787", "JSWSTEEL": "11723",
    "DLF": "14732", "MARUTI": "10999", "TITAN": "3506", "ASIANPAINT": "236",
    "BHARTIARTL": "10604", "KOTAKBANK": "1922", "LT": "11483", "AXISBANK": "5900",
}


def headers(token: str):
    return {"access-token": token, "Content-Type": "application/json", "Accept": "application/json"}


async def get_candles(security_id: str, token: str, interval: str = "daily") -> List[Dict]:
    to_date = datetime.now().strftime("%Y-%m-%d")
    if interval == "daily":
        from_date = (datetime.now() - timedelta(days=120)).strftime("%Y-%m-%d")
        url = "https://api.dhan.co/v2/charts/historical"
        payload = {
            "securityId": security_id, "exchangeSegment": "NSE_EQ", "instrument": "EQUITY",
            "expiryCode": 0, "oi": False, "fromDate": from_date, "toDate": to_date,
        }
    else:
        from_date = (datetime.now() - timedelta(days=40)).strftime("%Y-%m-%d")
        url = "https://api.dhan.co/v2/charts/intraday"
        payload = {
            "securityId": security_id, "exchangeSegment": "NSE_EQ", "instrument": "EQUITY",
            "interval": "60", "fromDate": from_date, "toDate": to_date,
        }

    async with httpx.AsyncClient(timeout=25.0) as client:
        r = await client.post(url, json=payload, headers=headers(token))
        if r.status_code != 200:
            return []
        data = r.json()
        if "timestamp" not in data:
            return []

        candles = []
        for i in range(len(data["timestamp"])):
            candles.append({
                "datetime": datetime.utcfromtimestamp(data["timestamp"][i]),
                "open": data["open"][i],
                "high": data["high"][i],
                "low": data["low"][i],
                "close": data["close"][i],
                "volume": data.get("volume", [0])[i] if data.get("volume") else 0,
            })
        return candles


def to_4h(candles: List[Dict]) -> List[Dict]:
    if not candles:
        return []
    # Simple 4-hour grouping
    result = []
    bucket = []
    for c in candles:
        bucket.append(c)
        if len(bucket) >= 4:
            result.append({
                "datetime": bucket[0]["datetime"],
                "open": bucket[0]["open"],
                "high": max(x["high"] for x in bucket),
                "low": min(x["low"] for x in bucket),
                "close": bucket[-1]["close"],
                "volume": sum(x["volume"] for x in bucket),
            })
            bucket = []
    return result


@app.get("/", response_class=HTMLResponse)
def home():
    with open("index.html", "r", encoding="utf-8") as f:
        return f.read()


@app.get("/scan")
async def scan(
    symbols: str = Query("RELIANCE,TCS,HDFCBANK,INFY,SBIN,ICICIBANK,ITC,BAJFINANCE"),
    timeframe: str = Query("both"),
    token: str = Query(...),
):
    if not token or len(token) < 40:
        raise HTTPException(400, "Valid Dhan Access Token required")

    symbol_list = [s.strip().upper() for s in symbols.split(",") if s.strip()]
    results = []

    for symbol in symbol_list:
        sid = SYMBOL_TO_SECURITY_ID.get(symbol)
        if not sid:
            continue
        try:
            if timeframe in ("daily", "both"):
                daily = await get_candles(sid, token, "daily")
                if daily:
                    for z in detector.detect(daily, symbol, "Daily"):
                        results.append(z.to_dict())

            if timeframe in ("4h", "both"):
                hourly = await get_candles(sid, token, "60")
                if hourly:
                    h4 = to_4h(hourly)
                    for z in detector.detect(h4, symbol, "4H"):
                        results.append(z.to_dict())
        except Exception as e:
            print("Error", symbol, e)

    results = sorted(results, key=lambda x: x.get("strength_score", 0), reverse=True)
    return {"count": len(results), "scanned_at": datetime.now().isoformat(), "zones": results}
