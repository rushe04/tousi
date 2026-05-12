from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import os
import re
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import requests

try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
OUTPUT_DIR = BASE_DIR / "outputs"
JST = timezone(timedelta(hours=9))
JQUANTS_BASE = "https://api.jquants.com/v2"
EDINETDB_BASE = "https://edinetdb.jp/v1"

METRICS = {
    "price": ("株価", "円"),
    "volume": ("出来高", "株"),
    "per": ("PER", "倍"),
    "pbr": ("PBR", "倍"),
    "roe": ("ROE", "%"),
    "eps": ("EPS", "円"),
    "bps": ("BPS", "円"),
    "dividend_yield": ("配当利回り", "%"),
    "revenue_profit_trend": ("売上・利益推移", ""),
}


def load_env() -> None:
    if load_dotenv:
        load_dotenv(BASE_DIR / ".env")
        return
    path = BASE_DIR / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def env_status() -> dict[str, bool]:
    return {key: bool(os.getenv(key)) for key in ["JQUANTS_API_KEY", "EDINETDB_API_KEY", "OPENAI_API_KEY"]}


def code4(symbol: str) -> str:
    return re.sub(r"\D", "", symbol)[:4]


def jquants_code(symbol: str) -> str:
    digits = re.sub(r"\D", "", symbol)
    return digits + "0" if len(digits) == 4 else digits


def number(value):
    if value in (None, ""):
        return None
    try:
        return float(str(value).replace(",", ""))
    except ValueError:
        return None


def fmt(value, digits=1):
    if value is None:
        return "取得不可"
    return f"{value:,.{digits}f}" if value % 1 else f"{int(value):,}"


def get_json(url: str, *, params=None, headers=None):
    res = requests.get(url, params=params, headers=headers, timeout=18)
    if res.status_code == 401:
        raise RuntimeError("APIキーが無効、または未設定です。")
    if res.status_code == 403:
        raise RuntimeError("契約プランまたはAPI制限により取得できません。")
    if res.status_code == 429:
        raise RuntimeError("APIの利用回数制限に達しました。少し時間を置いてください。")
    if res.status_code >= 400:
        raise RuntimeError(f"HTTP {res.status_code}: {res.text[:120]}")
    return res.json()


def rows(payload, *names):
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if not isinstance(payload, dict):
        return []
    for name in names:
        value = payload.get(name)
        if isinstance(value, list):
            return [x for x in value if isinstance(x, dict)]
    for value in payload.values():
        if isinstance(value, list):
            return [x for x in value if isinstance(x, dict)]
    return []


def pick(obj, *names):
    if not isinstance(obj, dict):
        return None
    lower = {k.lower(): v for k, v in obj.items()}
    for name in names:
        if name in obj:
            return obj[name]
        if name.lower() in lower:
            return lower[name.lower()]
    return None


def metric(key, value=None, *, display=None, as_of="", source="", note="", status="ok"):
    label, unit = METRICS[key]
    return {"key": key, "label": label, "value": value, "display_value": display or str(value), "unit": unit, "as_of": as_of, "source": source, "note": note, "status": status}


def unavailable(key, note, source=""):
    return metric(key, None, display="取得不可", source=source, note=note, status="unavailable")


def fetch_quote(symbol: str, problems: list[dict]) -> dict | None:
    api_key = os.getenv("JQUANTS_API_KEY")
    if not api_key:
        problems.append({"source": "J-Quants", "message": "JQUANTS_API_KEY が未設定のため、株価と出来高を取得していません。"})
        return None
    end = datetime.now(JST).date()
    start = end - timedelta(days=150)
    try:
        data = get_json(f"{JQUANTS_BASE}/equities/bars/daily", params={"code": jquants_code(symbol), "from": start.isoformat(), "to": end.isoformat()}, headers={"x-api-key": api_key})
        data_rows = rows(data, "daily_quotes", "bars", "data", "results")
        return sorted(data_rows, key=lambda row: str(pick(row, "Date", "date") or ""))[-1] if data_rows else None
    except Exception as exc:
        problems.append({"source": "J-Quants", "message": str(exc)})
        return None


def fetch_edinet(symbol: str, problems: list[dict]):
    if not os.getenv("EDINETDB_API_KEY"):
        problems.append({"source": "EDINET DB", "message": "EDINETDB_API_KEY が未設定のため、財務指標を取得していません。"})
        return None, None, []
    headers = {"X-API-Key": os.getenv("EDINETDB_API_KEY", "")}
    try:
        search = get_json(f"{EDINETDB_BASE}/search", params={"q": code4(symbol)}, headers=headers)
        candidates = rows(search, "data", "results", "companies")
        chosen = candidates[0] if candidates else {}
        edinet_code = pick(chosen, "edinet_code", "edinetCode", "code")
        name = pick(chosen, "company_name", "filer_name", "name", "companyName")
        if not edinet_code:
            return name, None, []
        fin = get_json(f"{EDINETDB_BASE}/companies/{edinet_code}/financials", params={"years": 3}, headers=headers)
        return name, edinet_code, rows(fin, "data", "financials", "results")
    except Exception as exc:
        problems.append({"source": "EDINET DB", "message": str(exc)})
        return None, None, []


def analyze(payload: dict) -> dict:
    symbol = str(payload.get("symbol", "")).strip()
    if not re.fullmatch(r"\d{4,5}", symbol):
        raise ValueError("銘柄コードは4桁または5桁の数字で入力してください。")
    requested = [m for m in payload.get("metrics", []) if m in METRICS] or ["price", "per", "pbr", "roe"]
    problems: list[dict] = []
    quote = fetch_quote(symbol, problems) if set(requested) & {"price", "volume", "per", "pbr", "dividend_yield"} else None
    name, edinet_code, financials = fetch_edinet(symbol, problems) if set(requested) & {"per", "pbr", "roe", "eps", "bps", "dividend_yield", "revenue_profit_trend"} else (None, None, [])
    latest = sorted(financials, key=lambda row: str(pick(row, "fiscal_year", "fiscalYear", "year") or ""))[-1] if financials else {}
    close = number(pick(quote, "AdjustmentClose", "Close", "close"))
    volume = number(pick(quote, "AdjustmentVolume", "Volume", "volume"))
    eps = number(pick(latest, "eps", "EPS"))
    bps = number(pick(latest, "bps", "BPS"))
    roe = number(pick(latest, "roe", "ROE"))
    fiscal_year = str(pick(latest, "fiscal_year", "fiscalYear", "year") or "")
    quote_date = str(pick(quote, "Date", "date") or "")
    result = []
    for key in requested:
        if key == "price": result.append(metric(key, close, display=fmt(close), as_of=quote_date, source="J-Quants") if close is not None else unavailable(key, "J-Quantsの株価が取得できません。", "J-Quants"))
        elif key == "volume": result.append(metric(key, volume, display=fmt(volume, 0), as_of=quote_date, source="J-Quants") if volume is not None else unavailable(key, "J-Quantsの出来高が取得できません。", "J-Quants"))
        elif key == "eps": result.append(metric(key, eps, display=fmt(eps, 2), as_of=fiscal_year, source="EDINET DB") if eps is not None else unavailable(key, "EDINET DBのEPSが取得できません。", "EDINET DB"))
        elif key == "bps": result.append(metric(key, bps, display=fmt(bps, 2), as_of=fiscal_year, source="EDINET DB") if bps is not None else unavailable(key, "EDINET DBのBPSが取得できません。", "EDINET DB"))
        elif key == "roe": result.append(metric(key, roe, display=fmt(roe, 1), as_of=fiscal_year, source="EDINET DB") if roe is not None else unavailable(key, "EDINET DBのROEが取得できません。", "EDINET DB"))
        elif key == "per": result.append(metric(key, close / eps, display=fmt(close / eps, 1), as_of=quote_date or fiscal_year, source="J-Quants / EDINET DB", note="終値 ÷ EPS") if close and eps and eps > 0 else unavailable(key, "株価とEPSがそろわないため計算できません。", "J-Quants / EDINET DB"))
        elif key == "pbr": result.append(metric(key, close / bps, display=fmt(close / bps, 2), as_of=quote_date or fiscal_year, source="J-Quants / EDINET DB", note="終値 ÷ BPS") if close and bps and bps > 0 else unavailable(key, "株価とBPSがそろわないため計算できません。", "J-Quants / EDINET DB"))
        elif key == "dividend_yield": result.append(unavailable(key, "配当データがそろわないため計算できません。", "J-Quants / EDINET DB"))
        elif key == "revenue_profit_trend": result.append(unavailable(key, "直近の売上・利益データが取得できません。", "EDINET DB"))
    ok = [m for m in result if m["status"] == "ok"]
    company = str(name or f"{code4(symbol)} の企業")
    if ok:
        explanation = f"{company}の指標を初心者向けに整理したよ。" + " ".join(f"{m['label']}は{m['display_value']}{m['unit']}。" for m in ok[:4]) + "これは学習用で、売買推奨ではないよ。"
    else:
        explanation = "APIキーや対象データを確認してね。今は正確な指標がそろっていないから、投資判断に使える説明はまだ作れないよ。"
    return {"symbol": code4(symbol), "company_name": company, "edinet_code": edinet_code, "metrics": result, "explanation": explanation, "sources": [{"name": "J-Quants", "url": "https://jpx-jquants.com/"}, {"name": "EDINET DB", "url": "https://edinetdb.jp/docs/api"}], "problems": problems, "env": env_status(), "generated_at": datetime.now(JST).isoformat(timespec="seconds"), "disclaimer": "この画像は学習用の情報整理であり、投資助言・売買推奨ではありません。"}


def save_image(payload: dict) -> dict:
    analysis = payload.get("analysis") or {}
    raw = str(payload.get("imageData", ""))
    if not raw.startswith("data:image/png;base64,"):
        raise ValueError("PNG画像データが見つかりません。")
    OUTPUT_DIR.mkdir(exist_ok=True)
    keys = "-".join(m.get("key", "") for m in analysis.get("metrics", [])[:4]) or "metrics"
    base = f"{analysis.get('symbol', 'stock')}_{keys}_{datetime.now(JST):%Y%m%d}"
    png = OUTPUT_DIR / f"{base}.png"
    idx = 2
    while png.exists():
        png = OUTPUT_DIR / f"{base}_{idx}.png"; idx += 1
    png.write_bytes(base64.b64decode(raw.split(",", 1)[1]))
    js = png.with_suffix(".json")
    js.write_text(json.dumps(analysis, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"png": str(png.relative_to(BASE_DIR)).replace("\\", "/"), "json": str(js.relative_to(BASE_DIR)).replace("\\", "/")}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/api/config": return self.json({"env": env_status(), "generated_at": datetime.now(JST).isoformat(timespec="seconds")})
        if path == "/": path = "/index.html"
        target = (STATIC_DIR / path.lstrip("/")).resolve()
        if not str(target).startswith(str(STATIC_DIR.resolve())) or not target.is_file(): return self.json({"error": "not found"}, 404)
        body = target.read_bytes(); self.send_response(200); self.send_header("Content-Type", mimetypes.guess_type(target.name)[0] or "application/octet-stream"); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def do_POST(self):
        try:
            data = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))) or b"{}")
            if self.path == "/api/analyze": return self.json(analyze(data))
            if self.path == "/api/save-image": return self.json(save_image(data))
            return self.json({"error": "not found"}, 404)
        except ValueError as exc:
            return self.json({"error": str(exc)}, 400)
        except Exception as exc:
            return self.json({"error": f"処理に失敗しました: {exc}"}, 500)
    def json(self, payload, status=200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8"); self.send_response(status); self.send_header("Content-Type", "application/json; charset=utf-8"); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=int(os.getenv("PORT", "8765")))
    args = parser.parse_args()
    load_env(); OUTPUT_DIR.mkdir(exist_ok=True)
    print(f"Stock Teacher is running: http://127.0.0.1:{args.port}")
    ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()
