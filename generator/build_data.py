#!/usr/bin/env python3
"""
Opening Bell data builder for the Tradeswift poster.

Pulls the previous session's NSE data (equity + F&O bhavcopies, index closes,
F&O ban list) plus global markets from Yahoo Finance, works out every number on
the poster, and writes data.enc.json (encrypted with POSTER_PASSWORD) or, when
no password is set, a plain data.json.

Run:  python generator/build_data.py                (writes to the repo root)
      python generator/build_data.py --gift 26068 --gift-time "08:00 AM"
"""
from __future__ import annotations

import argparse, base64, datetime as dt, io, json, os, sys, time, zipfile
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import requests

IST = ZoneInfo("Asia/Kolkata")
ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / ".cache" / "nse"
NSE = "https://nsearchives.nseindia.com"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
    "Accept": "*/*", "Accept-Language": "en-US,en;q=0.9", "Referer": "https://www.nseindia.com/",
}
WARN: list[str] = []
OFFLINE = False


def warn(msg: str):
    print("WARNING:", msg, file=sys.stderr)
    WARN.append(msg)


# --------------------------------------------------------------------------- download helpers
_session = None


def session():
    global _session
    if _session is None:
        _session = requests.Session()
        _session.headers.update(HEADERS)
        try:  # cookies help with some NSE endpoints
            _session.get("https://www.nseindia.com", timeout=15)
        except Exception:
            pass
    return _session


def fetch(url: str, cache_name: str | None = None) -> bytes | None:
    """GET with retries and a disk cache. Returns None on 404 / no data."""
    path = CACHE / cache_name if cache_name else None
    if path and path.exists() and path.stat().st_size > 0:
        return path.read_bytes()
    if path and path.with_suffix(path.suffix + ".missing").exists():
        return None
    if OFFLINE:
        return None
    for attempt in range(3):
        try:
            r = session().get(url, timeout=25)
            if r.status_code == 404:
                return None  # holiday, or not published yet
            r.raise_for_status()
            if path:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(r.content)
            return r.content
        except Exception as e:  # noqa: BLE001
            if attempt == 2:
                warn(f"download failed: {url.rsplit('/', 1)[-1]} ({e.__class__.__name__})")
            time.sleep(2 + attempt * 3)
    return None


def read_zip_csv(blob: bytes) -> pd.DataFrame:
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        name = [n for n in z.namelist() if n.lower().endswith(".csv")][0]
        return pd.read_csv(z.open(name))


def cm_bhav(d: dt.date) -> pd.DataFrame | None:
    ymd = d.strftime("%Y%m%d")
    blob = fetch(f"{NSE}/content/cm/BhavCopy_NSE_CM_0_0_0_{ymd}_F_0000.csv.zip", f"cm_{ymd}.zip")
    if not blob:
        return None
    df = read_zip_csv(blob)
    df.columns = [c.strip() for c in df.columns]
    df = df[df["SctySrs"].astype(str).str.strip() == "EQ"]
    out = pd.DataFrame({
        "date": d, "sym": df["TckrSymb"].astype(str).str.strip(),
        "open": df["OpnPric"], "high": df["HghPric"], "low": df["LwPric"],
        "close": df["ClsPric"], "prev": df["PrvsClsgPric"], "vol": df["TtlTradgVol"],
    })
    return out


def fo_bhav(d: dt.date) -> pd.DataFrame | None:
    ymd = d.strftime("%Y%m%d")
    blob = fetch(f"{NSE}/content/fo/BhavCopy_NSE_FO_0_0_0_{ymd}_F_0000.csv.zip", f"fo_{ymd}.zip")
    if not blob:
        return None
    df = read_zip_csv(blob)
    df.columns = [c.strip() for c in df.columns]
    return df


def index_close(d: dt.date) -> pd.DataFrame | None:
    blob = fetch(f"{NSE}/content/indices/ind_close_all_{d.strftime('%d%m%Y')}.csv", f"ind_{d:%Y%m%d}.csv")
    if not blob:
        return None
    df = pd.read_csv(io.BytesIO(blob))
    df.columns = [c.strip() for c in df.columns]
    df["Index Name"] = df["Index Name"].astype(str).str.strip().str.upper()
    return df.set_index("Index Name")


def fo_ban(d: dt.date) -> list[str] | None:
    blob = fetch(f"{NSE}/content/fo/fo_secban_{d.strftime('%d%m%Y')}.csv")
    if blob is None:
        return None
    syms = []
    for line in blob.decode("utf-8", "ignore").splitlines()[1:]:
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 2 and parts[1] and parts[1].upper() != "NIL":
            syms.append(parts[1].upper())
    return syms


def gift_nifty_moneycontrol():
    """GIFT Nifty last price + time from Moneycontrol's GIFT Nifty page (its embedded page data)."""
    import re
    if OFFLINE:
        return None
    try:
        r = requests.get("https://www.moneycontrol.com/live-index/gift-nifty", headers=HEADERS, timeout=25)
        r.raise_for_status()
        return parse_gift(r.text)
    except Exception as e:  # noqa: BLE001
        warn(f"GIFT Nifty (Moneycontrol) failed: {e.__class__.__name__}")
        return None


def parse_gift(html: str):
    import re
    m = re.search(r'"current_price":"([\d,\.]+)","name":"GIFT NIFTY"', html)
    if not m:
        return None
    t = re.search(r'"name":"GIFT NIFTY"[^}]*?"lastupd":"([^"]+)"', html)
    when = None
    if t:
        try:
            when = dt.datetime.strptime(t.group(1).strip(), "%d %b, %Y %H:%M")
        except ValueError:
            pass
    return {"value": float(m.group(1).replace(",", "")), "when": when}


# --------------------------------------------------------------------------- maths
def r5(x: float) -> int:
    return int(round(x / 5.0) * 5)


def pivots(h: float, l: float, c: float) -> dict:
    """Classic floor pivots: support S1-S2, resistance R1-R2, breakdown target S3."""
    p = (h + l + c) / 3
    return {"s1": r5(2 * p - h), "s2": r5(p - (h - l)), "r1": r5(2 * p - l), "r2": r5(p + (h - l)),
            "target": r5(l - 2 * (h - p))}


def clamp(x, a=0.0, b=1.0):
    return max(a, min(b, x))


# --------------------------------------------------------------------------- yahoo
def yf_hist(ticker: str, period="3mo", interval="1d") -> pd.DataFrame | None:
    if OFFLINE:
        return None
    try:
        import yfinance as yf
        h = yf.Ticker(ticker).history(period=period, interval=interval, auto_adjust=False)
        return h if len(h) else None
    except Exception as e:  # noqa: BLE001
        warn(f"Yahoo {ticker}: {e.__class__.__name__}")
        return None


def last_close_and_pct(ticker: str, upto: dt.date | None = None):
    h = yf_hist(ticker, period="15d")
    if h is None or len(h) < 2:
        return None
    if upto is not None:
        h = h[[i.date() <= upto for i in h.index]]
        if len(h) < 2:
            return None
    c, p = float(h["Close"].iloc[-1]), float(h["Close"].iloc[-2])
    return {"value": round(c, 2), "pct": round((c / p - 1) * 100, 2), "date": h.index[-1].date()}


# --------------------------------------------------------------------------- main build
def trading_days(end: dt.date, n: int) -> list[tuple[dt.date, pd.DataFrame]]:
    out, d, tries = [], end, 0
    while len(out) < n and tries < n * 2 + 25:
        if d.weekday() < 5:
            df = cm_bhav(d)
            if df is not None and len(df):
                out.append((d, df))
        d -= dt.timedelta(days=1)
        tries += 1
    return out[::-1]


def build(args) -> dict:
    now = dt.datetime.now(IST)
    poster = dt.date.fromisoformat(args.date) if args.date else now.date()
    while poster.weekday() >= 5:  # weekend run -> Monday's poster
        poster += dt.timedelta(days=1)

    days = trading_days(poster - dt.timedelta(days=1), 36)
    if not days:
        raise SystemExit("No NSE bhavcopy could be downloaded — NSE may be blocking this network. Try again later.")
    mdate = days[-1][0]
    hist = pd.concat([df for _, df in days], ignore_index=True)
    print(f"market date {mdate}, {len(days)} sessions loaded", file=sys.stderr)

    data: dict = {"generated_at": now.isoformat(timespec="seconds"), "market_date": mdate.isoformat(),
                  "poster_date": poster.isoformat()}

    # ---- F&O universe + OI buildups
    fo = fo_bhav(mdate)
    universe: set[str] = set()
    data["oi"] = {"long_buildup": [], "short_covering": [], "long_unwinding": [], "short_buildup": []}
    if fo is None:
        warn("F&O bhavcopy missing — derivative positions empty")
    else:
        stf = fo[fo["FinInstrmTp"].astype(str).str.strip() == "STF"].copy()
        stf["sym"] = stf["TckrSymb"].astype(str).str.strip()
        universe = set(stf["sym"])
        stf["exp"] = pd.to_datetime(stf["XpryDt"])
        near = stf.sort_values("exp").groupby("sym").first()
        agg = stf.groupby("sym").agg(oi=("OpnIntrst", "sum"), doi=("ChngInOpnIntrst", "sum"))
        agg["px"] = (near["ClsPric"] / near["PrvsClsgPric"] - 1) * 100
        agg = agg[(agg["oi"] - agg["doi"]) > 0]
        agg["oi_pct"] = agg["doi"] / (agg["oi"] - agg["doi"]) * 100
        buckets = {
            "long_buildup": agg[(agg.px > 0) & (agg.doi > 0)],
            "short_buildup": agg[(agg.px < 0) & (agg.doi > 0)],
            "short_covering": agg[(agg.px > 0) & (agg.doi < 0)],
            "long_unwinding": agg[(agg.px < 0) & (agg.doi < 0)],
        }
        for k, b in buckets.items():
            b = b.reindex(b["oi_pct"].abs().sort_values(ascending=False).index).head(3)
            data["oi"][k] = [{"sym": s, "chg": round(float(v), 2)} for s, v in b["oi_pct"].items()]

    if universe:
        hist = hist[hist["sym"].isin(universe)]
    hist = hist.sort_values(["sym", "date"])
    g = hist.groupby("sym")

    # ---- unusual volume (vs 20-session average, excluding the day itself)
    hist["avg20"] = g["vol"].transform(lambda s: s.shift(1).rolling(20, min_periods=15).mean())
    hist["sma30"] = g["close"].transform(lambda s: s.rolling(30, min_periods=30).mean())
    hist["prev_close"] = g["close"].shift(1)
    hist["prev_sma30"] = g["sma30"].shift(1)
    today = hist[hist["date"] == mdate].copy()
    today["chg"] = (today["close"] / today["prev"] - 1) * 100
    today["ratio"] = today["vol"] / today["avg20"]
    tv = today.dropna(subset=["ratio"])
    tv = tv[tv["avg20"] > 0]
    pick = lambda df: [{"sym": r.sym, "vol": int(r.vol), "avg": int(round(r.avg20))} for r in df.itertuples()]
    data["volume"] = {
        "rising": pick(tv[tv.chg > 0].sort_values("ratio", ascending=False).head(3)),
        "falling": pick(tv[tv.chg < 0].sort_values("ratio", ascending=False).head(3)),
    }

    # ---- 30 DSMA crossovers
    t = today.dropna(subset=["sma30", "prev_sma30", "prev_close"])
    up = t[(t.close > t.sma30) & (t.prev_close <= t.prev_sma30)].assign(d=lambda x: x.close / x.sma30 - 1)
    dn = t[(t.close < t.sma30) & (t.prev_close >= t.prev_sma30)].assign(d=lambda x: x.sma30 / x.close - 1)
    data["dsma"] = {"above": list(up.sort_values("d", ascending=False).sym.head(3)),
                    "below": list(dn.sort_values("d", ascending=False).sym.head(3))}

    # ---- previous week high / low breach
    wk_start = mdate - dt.timedelta(days=mdate.weekday())
    pw = hist[(hist["date"] < wk_start) & (hist["date"] >= wk_start - dt.timedelta(days=7))]
    rng = pw.groupby("sym").agg(pwh=("high", "max"), pwl=("low", "min"))
    t = today.join(rng, on="sym").dropna(subset=["pwh", "pwl"])
    fresh_up = t.prev_close.isna() | (t.prev_close <= t.pwh) | (t.date == wk_start)
    fresh_dn = t.prev_close.isna() | (t.prev_close >= t.pwl) | (t.date == wk_start)
    a = t[(t.close > t.pwh)].assign(fr=fresh_up, d=lambda x: x.close / x.pwh - 1)
    b = t[(t.close < t.pwl)].assign(fr=fresh_dn, d=lambda x: x.pwl / x.close - 1)
    data["week"] = {"above": list(a.sort_values(["fr", "ratio"], ascending=False).sym.head(3)),
                    "below": list(b.sort_values(["fr", "ratio"], ascending=False).sym.head(3))}

    # ---- index levels (NSE index file first, Yahoo as fallback), VIX, sentiment
    ind = index_close(mdate)
    data["levels"] = {}
    nifty_close = None
    for key, name, yt in (("nifty", "NIFTY 50", "^NSEI"), ("banknifty", "NIFTY BANK", "^NSEBANK"), ("sensex", None, "^BSESN")):
        hlc = None
        if ind is not None and name in ind.index:
            row = ind.loc[name]
            hlc = (float(row["High Index Value"]), float(row["Low Index Value"]), float(row["Closing Index Value"]))
        else:
            h = yf_hist(yt, period="15d")
            if h is not None:
                h = h[[i.date() <= mdate for i in h.index]]
                if len(h):
                    hlc = (float(h["High"].iloc[-1]), float(h["Low"].iloc[-1]), float(h["Close"].iloc[-1]))
        if hlc:
            data["levels"][key] = pivots(*hlc)
            if key == "nifty":
                nifty_close = hlc[2]
        else:
            warn(f"{key} levels unavailable")
    data["nifty_remark"] = "Market may remain volatile."

    vix = vix_chg = None
    if ind is not None and "INDIA VIX" in ind.index:
        vix = float(ind.loc["INDIA VIX", "Closing Index Value"])
        vix_chg = float(ind.loc["INDIA VIX", "Points Change"])
    else:
        r = last_close_and_pct("^INDIAVIX", mdate)
        if r:
            vix, vix_chg = r["value"], round(r["value"] - r["value"] / (1 + r["pct"] / 100), 2)

    score = 0.5
    nh = yf_hist("^NSEI", period="3mo")
    parts = []
    if nh is not None:
        nh = nh[[i.date() <= mdate for i in nh.index]]["Close"]
        if len(nh) >= 21:
            parts.append((0.4, clamp(0.5 + (nh.iloc[-1] / nh.iloc[-20:].mean() - 1) * 12)))
            parts.append((0.3, clamp(0.5 + (nh.iloc[-1] / nh.iloc[-6] - 1) * 10)))
    if vix is not None:
        parts.append((0.3, clamp((20 - vix) / 10)))
    if parts:
        score = sum(w * v for w, v in parts) / sum(w for w, _ in parts)
    label = ["EXTREME FEAR", "FEAR", "CONSOLIDATION", "GREED", "EXTREME GREED"][min(4, int(score * 5))]
    data["sentiment"] = {"label": label, "score": round(score, 3), "vix": vix, "vix_chg": vix_chg}

    # ---- F&O ban for the poster day
    ban = fo_ban(poster)
    if ban is None:
        warn("F&O ban list for today not published yet")
        ban = []
    data["fo_ban"] = ban

    # ---- global: US/UK close, Asia live, crude
    stamp = f"{now:%H:%M} ({now:%d/%m})"
    close = []
    cdate = None
    for name, t_ in (("DJI", "^DJI"), ("NASDAQ", "^IXIC"), ("FTSE", "^FTSE")):
        r = last_close_and_pct(t_)
        if r:
            close.append({"name": name, "value": r["value"], "pct": r["pct"]})
            cdate = cdate or r["date"]
    live = []
    for name, t_ in (("NI225", "^N225"), ("HSI", "^HSI")):
        r = last_close_and_pct(t_)
        if r:
            live.append({"name": name, "value": r["value"], "pct": r["pct"]})
    if not close and not live:
        warn("world markets unavailable")
    data["world"] = {"close_label": f"Market Close on {cdate:%d/%m}" if cdate else "Market Close",
                     "close": close, "live_label": f"As on {stamp}", "live": live}
    br, wt = last_close_and_pct("BZ=F"), last_close_and_pct("CL=F")
    data["commodities"] = {"asof": stamp, "brent": br and br["value"], "wti": wt and wt["value"]}

    # ---- GIFT Nifty: typed value wins, else Moneycontrol's GIFT Nifty page
    gift, gtime = args.gift, args.gift_time
    if not gift:
        g = gift_nifty_moneycontrol()
        if g:
            gift = g["value"]
            if not gtime and g["when"]:
                gtime = g["when"].strftime("%I:%M %p")
    data["gift"] = {"value": round(gift) if gift else None,
                    "change": round(gift - nifty_close) if (gift and nifty_close) else None,
                    "time": gtime or f"{now:%I:%M %p}"}
    if not gift:
        warn("GIFT Nifty not available — use Edit text")

    # ---- events
    data["events"] = upcoming_events(poster)

    # ---- per-date manual overrides
    ov_path = ROOT / "overrides.json"
    if ov_path.exists():
        ov = json.loads(ov_path.read_text()).get(poster.isoformat())
        if ov:
            deep_merge(data, ov)
            if ov.get("gift", {}).get("value") and nifty_close:
                data["gift"]["change"] = round(data["gift"]["value"] - nifty_close)
                WARN[:] = [w for w in WARN if not w.startswith("GIFT")]

    data["warnings"] = WARN
    return data


def upcoming_events(poster: dt.date) -> list[dict]:
    p = ROOT / "events.json"
    if not p.exists():
        return []
    evs = []
    for e in json.loads(p.read_text()):
        try:
            d = dt.date.fromisoformat(e["date"])
        except Exception:  # noqa: BLE001
            continue
        if poster <= d <= poster + dt.timedelta(days=7):
            txt = e["text"] if d == poster else f"{e['text']} on {d.day} {d:%b}"
            evs.append((d, {"region": e.get("region", "INDIA").upper(), "text": txt}))
    evs.sort(key=lambda x: (x[0] != poster, x[0]))
    return [e for _, e in evs[:3]]


def deep_merge(a: dict, b: dict):
    for k, v in b.items():
        if isinstance(v, dict) and isinstance(a.get(k), dict):
            deep_merge(a[k], v)
        else:
            a[k] = v


# --------------------------------------------------------------------------- output
def encrypt(payload: dict, password: str) -> dict:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    salt, iv, it = os.urandom(16), os.urandom(12), 250_000
    key = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=it).derive(password.encode())
    ct = AESGCM(key).encrypt(iv, json.dumps(payload, default=str).encode(), None)
    e = lambda x: base64.b64encode(x).decode()
    return {"v": 1, "iter": it, "salt": e(salt), "iv": e(iv), "ct": e(ct)}


def encrypt_hybrid(payload: dict, pub_pem: bytes) -> dict:
    """Lock the data with the repo's public key (no password needed on GitHub)."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    pub = serialization.load_pem_public_key(pub_pem)
    k, iv = os.urandom(32), os.urandom(12)
    ct = AESGCM(k).encrypt(iv, json.dumps(payload, default=str).encode(), None)
    ek = pub.encrypt(k, padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None))
    e = lambda x: base64.b64encode(x).decode()
    return {"v": 2, "ek": e(ek), "iv": e(iv), "ct": e(ct)}


def main():
    global OFFLINE
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", help="poster date YYYY-MM-DD (default: today IST)")
    ap.add_argument("--gift", type=float, default=float(os.environ["GIFT_NIFTY"]) if os.environ.get("GIFT_NIFTY") else None)
    ap.add_argument("--gift-time", default=os.environ.get("GIFT_TIME") or None)
    ap.add_argument("--out", default=str(ROOT))
    ap.add_argument("--offline", action="store_true", help="use cached files only")
    args = ap.parse_args()
    OFFLINE = args.offline

    data = build(args)
    out = Path(args.out)
    pw = os.environ.get("POSTER_PASSWORD", "")
    pub = ROOT / "public_key.pem"
    if pub.exists():
        (out / "data.enc.json").write_text(json.dumps(encrypt_hybrid(data, pub.read_bytes())))
        (out / "data.json").unlink(missing_ok=True)
        print("wrote data.enc.json (locked with public_key.pem)", file=sys.stderr)
    elif pw:
        (out / "data.enc.json").write_text(json.dumps(encrypt(data, pw)))
        (out / "data.json").unlink(missing_ok=True)
        print("wrote data.enc.json", file=sys.stderr)
    else:
        (out / "data.json").write_text(json.dumps(data, indent=1, default=str))
        print("wrote data.json (no POSTER_PASSWORD set, so it is NOT encrypted)", file=sys.stderr)
    print(json.dumps({k: data[k] for k in ("market_date", "poster_date", "warnings")}, default=str))


if __name__ == "__main__":
    main()
