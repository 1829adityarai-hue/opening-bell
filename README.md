# Opening Bell — Tradeswift

A password-protected page that builds the daily **Opening Bell** poster from
the previous day's market data, with **Download PNG**, **Share**, **Edit text** and **Lock**.

```
 GitHub Action (08:05 IST, Mon–Fri)            GitHub Pages
 ┌─────────────────────────────┐   commits   ┌──────────────────────────┐
 │ generator/build_data.py     │ ──────────▶ │ index.html               │
 │  NSE bhavcopies, OI, ban,   │ data.enc.   │  asks for password,      │
 │  index levels, Yahoo world  │   json      │  decrypts, draws poster  │
 │  markets, crude, VIX        │ (encrypted) │  → PNG / Share / Edit    │
 └─────────────────────────────┘             └──────────────────────────┘
```

## Set it up once (about 10 minutes)

1. **Create a repo** on GitHub (e.g. `opening-bell`, Public is fine — the data is encrypted) and upload everything in this folder, including the hidden `.github` folder.
2. **Add your logo**: put the official Tradeswift logo in the repo root as `logo.png` (a wide PNG with a transparent or white background). Until then a text wordmark is shown.
3. **Password**: repo → *Settings → Secrets and variables → Actions* → secret `POSTER_PASSWORD`. To change it, edit that secret and run the workflow once.
4. **Turn on Pages**: *Settings → Pages* → Source: *Deploy from a branch* → `main` / `(root)` → Save.
5. **Run it the first time**: *Actions → Opening Bell data → Run workflow*. Takes 2–4 minutes.
6. Open `https://<your-github-name>.github.io/opening-bell/` and unlock with your password.

From then on it refreshes by itself every weekday at 08:05 IST.

## Daily use

| You want to… | Do this |
|---|---|
| Correct the GIFT Nifty number | It is fetched from Moneycontrol automatically. To override: **✎ Edit text**, or run the workflow with the `gift_nifty` box filled in |
| Change any number or line | **✎ Edit text**, then click the text |
| Get the image | **⬇ Download PNG** (1520 px wide) |
| Send it on mobile | **Share** opens WhatsApp / Instagram etc. (on desktop it copies the image) |
| Refresh the data now | **⟳ Generate today's poster**. Without a token it reloads the latest data; with a token (⚙) it runs the job and waits for fresh numbers |
| Hide it | **Lock** |

**Events** come from `events.json` — add upcoming dates there (shown up to 7 days ahead, 3 at a time).
**Fixed values for one day** can go in `overrides.json` under that date.

## How each block is worked out

Only official / primary sources are used: **NSE** (nsearchives.nseindia.com), **Yahoo Finance**, **Moneycontrol**.

| Block | Source | Rule |
|---|---|---|
| Support / resistance | NSE index closes (Sensex from Yahoo) | Classic pivots from the previous day's high, low and close: support S1–S2, resistance R1–R2, breakdown target S3, rounded to 5 |
| Unusual volume | NSE equity bhavcopy, F&O stocks only | Day's volume ÷ 20-day average; top 3 gainers (Rising) and losers (Falling) |
| 30 DSMA | NSE bhavcopy | Stocks whose close crossed the 30-day average that day |
| Previous week high / low | NSE bhavcopy | Close above last week's high / below last week's low, fresh breaks first |
| Derivative positions | NSE F&O bhavcopy, stock futures (all expiries) | Price ↑ OI ↑ long buildup · Price ↓ OI ↑ short buildup · Price ↑ OI ↓ short covering · Price ↓ OI ↓ long unwinding; % = change in OI |
| FO Ban | NSE `fo_secban` file for the poster day | as published |
| World markets, Brent, WTI | Yahoo Finance | last close / latest price at run time |
| Sentiment gauge | Nifty vs 20-day average, 5-day move, India VIX | 0–1 score → Extreme Fear … Extreme Greed |
| GIFT Nifty | Moneycontrol GIFT Nifty page (or the value you type when running the job) | change = GIFT − Nifty previous close; above +60 = gap up, below −60 = gap down |

## If the job fails

* Open the run in the **Actions** tab — the log says which download failed.
* NSE sometimes blocks cloud servers. If that keeps happening, run it from your laptop instead:
  `pip install -r generator/requirements.txt` then
  `python generator/build_data.py`,
  then upload the new `data.enc.json` to the repo.
* Anything missing shows as a ⚠ note above the poster, and the rest of the poster still builds.

## Auto-generate button (optional)

Create a fine-grained token at *GitHub → Settings → Developer settings → Fine-grained tokens*,
limited to this one repo with **Actions: Read and write**. Paste it under ⚙ on the page.
It is stored only in that browser.
