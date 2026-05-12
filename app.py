from __future__ import annotations

import base64
import argparse
import json
import mimetypes
import os
import re
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import requests

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - optional convenience dependency
    load_dotenv = None


BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
OUTPUT_DIR = BASE_DIR / "outputs"
JST = timezone(timedelta(hours=9))

JQUANTS_BASE = "https://api.jquants.com/v2"
EDINETDB_BASE = "https://edinetdb.jp/v1"

METRIC_DEFINITIONS = {
    "price": {"label": "株価", "unit": "円"},
    "volume": {"label": "出来高", "unit": "株"},
    "per": {"label": "PER", "unit": "倍"},
    "pbr": {"label": "PBR", "unit": "倍"},
    "roe": {"label": "ROE", "unit": "%"},
    "eps": {"label": "EPS", "unit": "円"},
    "bps": {"label": "BPS", "unit": "円"},
    "dividend_yield": {"label": "配当利回り", "unit": "%"},
    "revenue_profit_trend": {"label": "売上・利益推移", "unit": ""},
}

SOURCE_URLS = {
    "J-Quants": "https://jpx-jquants.com/",
    "EDINET DB": "https://edinetdb.jp/docs/api",
}


@dataclass
class ApiProblem:
    source: str
    message: str

    def as_dict(self) -> dict[str, str]:
        return {"source": self.source, "message": self.message}


def load_environment() -> None:
    if load_dotenv is not None:
        load_dotenv(BASE_DIR / ".env")
        return

    env_path = BASE_DIR / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def env_status() -> dict[str, bool]:
    return {
        "JQUANTS_API_KEY": bool(os.getenv("JQUANTS_API_KEY")),
        "EDINETDB_API_KEY": bool(os.getenv("EDINETDB_API_KEY")),
        "OPENAI_API_KEY": bool(os.getenv("OPENAI_API_KEY")),
    }


def security_code_for_jquants(symbol: str) -> str:
    normalized = re.sub(r"\D", "", symbol)
    if len(normalized) == 4:
        return f"{normalized}0"
    return normalized


def security_code4(symbol: str) -> str:
    normalized = re.sub(r"\D", "", symbol)
    if len(normalized) >= 4:
        return normalized[:4]
    return normalized


def now_iso() -> str:
    return datetime.now(JST).isoformat(timespec="seconds")


def today_stamp() -> str:
    return datetime.now(JST).strftime("%Y%m%d")


def get_json(
    url: str,
    *,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: int = 18,
) -> Any:
    response = requests.get(url, params=params, headers=headers, timeout=timeout)
    if response.status_code == 401:
        raise RuntimeError("APIキーが無効、または未設定です。")
    if response.status_code == 403:
        raise RuntimeError("契約プランまたはAPI制限により取得できません。")
    if response.status_code == 404:
        raise RuntimeError("対象データが見つかりません。")
    if response.status_code == 429:
        raise RuntimeError("APIの利用回数制限に達しました。少し時間を置いてください。")
    if response.status_code >= 400:
        raise RuntimeError(f"HTTP {response.status_code}: {response.text[:160]}")
    return response.json()


def list_from_payload(payload: Any, *keys: str) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if not isinstance(payload, dict):
        return []
    for key in keys:
        value = payload.get(key)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
    for value in payload.values():
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
    return []


def pick(obj: dict[str, Any] | None, *names: str) -> Any:
    if not obj:
        return None
    lowered = {key.lower(): value for key, value in obj.items()}
    for name in names:
        if name in obj:
            return obj[name]
        value = lowered.get(name.lower())
        if value is not None:
            return value
    return None


def as_number(value: Any) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).replace(",", "").replace("%", ""))
    except ValueError:
        return None


def format_number(value: float | int | None, decimals: int = 1) -> str:
    if value is None:
        return "取得不可"
    if isinstance(value, float) and not value.is_integer():
        return f"{value:,.{decimals}f}"
    return f"{int(value):,}"


def format_percent(value: float | None) -> str:
    if value is None:
        return "取得不可"
    display = value * 100 if abs(value) <= 1.5 else value
    return f"{display:,.1f}"


def metric_record(
    key: str,
    value: Any = None,
    *,
    display_value: str | None = None,
    unit: str | None = None,
    as_of: str | None = None,
    source: str = "",
    source_url: str = "",
    note: str = "",
    status: str = "ok",
) -> dict[str, Any]:
    definition = METRIC_DEFINITIONS[key]
    return {
        "key": key,
        "label": definition["label"],
        "value": value,
        "display_value": display_value if display_value is not None else str(value),
        "unit": definition["unit"] if unit is None else unit,
        "as_of": as_of or "",
        "source": source,
        "source_url": source_url,
        "note": note,
        "status": status,
    }


def unavailable_metric(key: str, reason: str, source: str = "") -> dict[str, Any]:
    return metric_record(
        key,
        None,
        display_value="取得不可",
        source=source,
        note=reason,
        status="unavailable",
    )


def get_latest_jquants_quote(symbol: str, problems: list[ApiProblem]) -> dict[str, Any] | None:
    api_key = os.getenv("JQUANTS_API_KEY")
    if not api_key:
        problems.append(ApiProblem("J-Quants", "JQUANTS_API_KEY が未設定のため、株価と出来高を取得していません。"))
        return None

    code = security_code_for_jquants(symbol)
    end = datetime.now(JST).date()
    start = end - timedelta(days=150)
    params = {"code": code, "from": start.strftime("%Y-%m-%d"), "to": end.strftime("%Y-%m-%d")}
    headers = {"x-api-key": api_key}
    try:
        payload = get_json(f"{JQUANTS_BASE}/equities/bars/daily", params=params, headers=headers)
    except Exception as exc:  # noqa: BLE001 - convert API failure into UI feedback
        problems.append(ApiProblem("J-Quants", str(exc)))
        return None

    rows = list_from_payload(payload, "daily_quotes", "bars", "data", "results")
    if not rows:
        problems.append(ApiProblem("J-Quants", "株価データが空でした。無料プランでは遅延データのみ取得できる場合があります。"))
        return None

    return sorted(rows, key=lambda row: str(pick(row, "Date", "date") or ""))[-1]


def get_edinet_code(symbol: str, problems: list[ApiProblem]) -> tuple[str | None, dict[str, Any] | None]:
    code4 = security_code4(symbol)
    try:
        payload = get_json(f"{EDINETDB_BASE}/search", params={"q": code4})
    except Exception as exc:  # noqa: BLE001
        problems.append(ApiProblem("EDINET DB", f"企業検索に失敗しました: {exc}"))
        return None, None

    candidates = list_from_payload(payload, "data", "results", "companies")
    exact = None
    for candidate in candidates:
        sec = str(pick(candidate, "sec_code", "security_code", "securities_code", "ticker", "code") or "")
        if sec.startswith(code4):
            exact = candidate
            break
    chosen = exact or (candidates[0] if candidates else None)
    if not chosen:
        problems.append(ApiProblem("EDINET DB", "証券コードからEDINETコードを見つけられませんでした。"))
        return None, None

    edinet_code = pick(chosen, "edinet_code", "edinetCode", "edinet", "code")
    if isinstance(edinet_code, str) and re.match(r"^E\d{5}$", edinet_code):
        return edinet_code, chosen

    for value in chosen.values():
        if isinstance(value, str) and re.match(r"^E\d{5}$", value):
            return value, chosen

    problems.append(ApiProblem("EDINET DB", "検索結果にEDINETコードが含まれていませんでした。"))
    return None, chosen


def edinet_headers() -> dict[str, str]:
    api_key = os.getenv("EDINETDB_API_KEY")
    return {"X-API-Key": api_key} if api_key else {}


def get_edinet_series(edinet_code: str, problems: list[ApiProblem]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    headers = edinet_headers()
    financials: list[dict[str, Any]] = []
    ratios: list[dict[str, Any]] = []

    try:
        payload = get_json(
            f"{EDINETDB_BASE}/companies/{edinet_code}/financials",
            params={"years": 3, "include_nulls": "true"},
            headers=headers,
        )
        financials = list_from_payload(payload, "data", "financials", "results")
    except Exception as exc:  # noqa: BLE001
        problems.append(ApiProblem("EDINET DB", f"財務データを取得できませんでした: {exc}"))

    try:
        payload = get_json(
            f"{EDINETDB_BASE}/companies/{edinet_code}/ratios",
            params={"include_nulls": "true"},
            headers=headers,
        )
        ratios = list_from_payload(payload, "data", "ratios", "results")
    except Exception as exc:  # noqa: BLE001
        problems.append(ApiProblem("EDINET DB", f"財務比率を取得できませんでした: {exc}"))

    return financials, ratios


def latest_by_year(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not rows:
        return None
    return sorted(rows, key=lambda row: str(pick(row, "fiscal_year", "fiscalYear", "year") or ""))[-1]


def company_name_from_search(search_result: dict[str, Any] | None, fallback: str) -> str:
    name = pick(
        search_result,
        "filer_name",
        "company_name",
        "name",
        "name_ja",
        "companyName",
        "filerName",
    )
    return str(name) if name else f"{fallback} の企業"


def build_metrics(symbol: str, requested: list[str], problems: list[ApiProblem]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    needs_quote = bool({"price", "volume", "per", "pbr", "dividend_yield"} & set(requested))
    needs_edinet = bool({"per", "pbr", "roe", "eps", "bps", "dividend_yield", "revenue_profit_trend"} & set(requested))

    quote = get_latest_jquants_quote(symbol, problems) if needs_quote else None
    edinet_code: str | None = None
    search_result: dict[str, Any] | None = None
    financials: list[dict[str, Any]] = []
    ratios: list[dict[str, Any]] = []

    if needs_edinet and not os.getenv("EDINETDB_API_KEY"):
        problems.append(ApiProblem("EDINET DB", "EDINETDB_API_KEY が未設定のため、財務指標を取得していません。"))
    elif needs_edinet:
        edinet_code, search_result = get_edinet_code(symbol, problems)

    if edinet_code and needs_edinet:
        financials, ratios = get_edinet_series(edinet_code, problems)

    latest_fin = latest_by_year(financials)
    prev_fin = financials[-2] if len(financials) >= 2 else None
    latest_ratio = latest_by_year(ratios)
    as_of_quote = str(pick(quote, "Date", "date") or "")
    close = as_number(pick(quote, "AdjustmentClose", "AdjC", "Close", "close"))
    volume = as_number(pick(quote, "AdjustmentVolume", "AdjVo", "Volume", "volume"))
    eps = as_number(pick(latest_fin, "eps", "EPS"))
    bps = as_number(pick(latest_fin, "bps", "BPS"))
    dps = as_number(
        pick(
            latest_fin,
            "adjusted_dividend_per_share",
            "dividend_per_share",
            "dividendPerShare",
            "forecast_dividend_per_share",
        )
    )

    fiscal_year = str(pick(latest_fin, "fiscal_year", "fiscalYear", "year") or "")
    edinet_source = "EDINET DB"
    jq_source = "J-Quants"
    result: list[dict[str, Any]] = []

    for key in requested:
        if key == "price":
            if close is None:
                result.append(unavailable_metric(key, "J-Quantsの株価が取得できません。", jq_source))
            else:
                result.append(
                    metric_record(
                        key,
                        close,
                        display_value=format_number(close, 1),
                        as_of=as_of_quote,
                        source=jq_source,
                        source_url="https://jpx-jquants.com/",
                        note="調整後終値を優先して表示しています。",
                    )
                )
        elif key == "volume":
            if volume is None:
                result.append(unavailable_metric(key, "J-Quantsの出来高が取得できません。", jq_source))
            else:
                result.append(
                    metric_record(
                        key,
                        volume,
                        display_value=format_number(volume, 0),
                        as_of=as_of_quote,
                        source=jq_source,
                        source_url="https://jpx-jquants.com/",
                    )
                )
        elif key == "eps":
            if eps is None:
                result.append(unavailable_metric(key, "EDINET DBのEPSが取得できません。", edinet_source))
            else:
                result.append(
                    metric_record(
                        key,
                        eps,
                        display_value=format_number(eps, 2),
                        as_of=fiscal_year,
                        source=edinet_source,
                        source_url="https://edinetdb.jp/docs/api",
                    )
                )
        elif key == "bps":
            if bps is None:
                result.append(unavailable_metric(key, "EDINET DBのBPSが取得できません。", edinet_source))
            else:
                result.append(
                    metric_record(
                        key,
                        bps,
                        display_value=format_number(bps, 2),
                        as_of=fiscal_year,
                        source=edinet_source,
                        source_url="https://edinetdb.jp/docs/api",
                    )
                )
        elif key == "per":
            per_value = as_number(pick(latest_fin, "per", "PER"))
            if per_value is None and close is not None and eps is not None and eps > 0:
                per_value = close / eps
            if per_value is None:
                result.append(unavailable_metric(key, "株価とEPSがそろわないため計算できません。", "J-Quants / EDINET DB"))
            else:
                result.append(
                    metric_record(
                        key,
                        per_value,
                        display_value=f"{per_value:,.1f}",
                        as_of=as_of_quote or fiscal_year,
                        source="J-Quants / EDINET DB",
                        source_url="https://edinetdb.jp/docs/api",
                        note="終値 ÷ EPS。EPSが赤字または欠損のときは表示しません。",
                    )
                )
        elif key == "pbr":
            pbr_value = as_number(pick(latest_fin, "pbr", "PBR"))
            if pbr_value is None and close is not None and bps is not None and bps > 0:
                pbr_value = close / bps
            if pbr_value is None:
                result.append(unavailable_metric(key, "株価とBPSがそろわないため計算できません。", "J-Quants / EDINET DB"))
            else:
                result.append(
                    metric_record(
                        key,
                        pbr_value,
                        display_value=f"{pbr_value:,.2f}",
                        as_of=as_of_quote or fiscal_year,
                        source="J-Quants / EDINET DB",
                        source_url="https://edinetdb.jp/docs/api",
                        note="終値 ÷ BPS。純資産が薄い企業では解釈に注意します。",
                    )
                )
        elif key == "roe":
            roe_value = as_number(pick(latest_ratio, "roe", "roe_official", "ROE"))
            if roe_value is None:
                roe_value = as_number(pick(latest_fin, "roe", "roe_official", "ROE"))
            if roe_value is None:
                result.append(unavailable_metric(key, "EDINET DBのROEが取得できません。", edinet_source))
            else:
                result.append(
                    metric_record(
                        key,
                        roe_value,
                        display_value=format_percent(roe_value),
                        as_of=fiscal_year,
                        source=edinet_source,
                        source_url="https://edinetdb.jp/docs/api",
                        note="自己資本に対する利益効率の目安です。",
                    )
                )
        elif key == "dividend_yield":
            dy_value = as_number(pick(latest_ratio, "dividend_yield", "dividendYield"))
            if dy_value is None and close is not None and dps is not None and close > 0:
                dy_value = dps / close * 100
            if dy_value is None:
                result.append(unavailable_metric(key, "株価と配当データがそろわないため計算できません。", "J-Quants / EDINET DB"))
            else:
                if abs(dy_value) <= 1.5:
                    dy_value *= 100
                result.append(
                    metric_record(
                        key,
                        dy_value,
                        display_value=f"{dy_value:,.2f}",
                        as_of=as_of_quote or fiscal_year,
                        source="J-Quants / EDINET DB",
                        source_url="https://edinetdb.jp/docs/api",
                        note="1株配当 ÷ 株価。予想配当ではなく実績値の場合があります。",
                    )
                )
        elif key == "revenue_profit_trend":
            revenue = as_number(pick(latest_fin, "revenue", "sales", "net_sales"))
            prev_revenue = as_number(pick(prev_fin, "revenue", "sales", "net_sales"))
            profit = as_number(
                pick(latest_fin, "operating_income", "ordinary_income", "net_income", "profit_ifrs")
            )
            prev_profit = as_number(
                pick(prev_fin, "operating_income", "ordinary_income", "net_income", "profit_ifrs")
            )
            if revenue is None and profit is None:
                result.append(unavailable_metric(key, "直近の売上・利益データが取得できません。", edinet_source))
            else:
                rev_change = change_percent(revenue, prev_revenue)
                profit_change = change_percent(profit, prev_profit)
                parts = []
                if revenue is not None:
                    parts.append(f"売上 {format_large_yen(revenue)}")
                    if rev_change is not None:
                        parts.append(f"前年比 {rev_change:+.1f}%")
                if profit is not None:
                    parts.append(f"利益 {format_large_yen(profit)}")
                    if profit_change is not None:
                        parts.append(f"前年比 {profit_change:+.1f}%")
                result.append(
                    metric_record(
                        key,
                        {"revenue": revenue, "profit": profit},
                        display_value=" / ".join(parts),
                        as_of=fiscal_year,
                        source=edinet_source,
                        source_url="https://edinetdb.jp/docs/api",
                        note="利益は取得できる営業利益・経常利益・純利益を優先順に使います。",
                    )
                )

    context = {
        "edinet_code": edinet_code,
        "company_name": company_name_from_search(search_result, symbol),
        "quote_date": as_of_quote,
        "fiscal_year": fiscal_year,
    }
    return result, context


def change_percent(current: float | None, previous: float | None) -> float | None:
    if current is None or previous in (None, 0):
        return None
    return (current - previous) / abs(previous) * 100


def format_large_yen(value: float) -> str:
    abs_value = abs(value)
    if abs_value >= 1_000_000_000_000:
        return f"{value / 1_000_000_000_000:,.1f}兆円"
    if abs_value >= 100_000_000:
        return f"{value / 100_000_000:,.1f}億円"
    return f"{value:,.0f}円"


def build_explanation(company_name: str, metrics: list[dict[str, Any]], tone: str, length: str) -> str:
    available = [metric for metric in metrics if metric["status"] == "ok"]
    missing = [metric["label"] for metric in metrics if metric["status"] != "ok"]

    if not available:
        return "APIキーや対象データを確認してね。今は正確な指標がそろっていないから、投資判断に使える説明はまだ作れないよ。"

    lead_by_tone = {
        "gentle": "まずは数字の意味を落ち着いて見よう。",
        "firm": "感覚ではなく、指標を分けて確認しよう。",
        "spicy": "雰囲気買いは危ないから、数字で冷静に見よう。",
    }
    sentences = [f"{company_name}は、{lead_by_tone.get(tone, lead_by_tone['gentle'])}"]

    for metric in available:
        label = metric["label"]
        value = metric["display_value"]
        unit = metric["unit"]
        note = ""
        if metric["key"] == "per":
            note = "PERは利益に対して株価が何倍かを見る指標。低いほど割安に見えるけど、成長性や一時的な利益も確認したいところ。"
        elif metric["key"] == "pbr":
            note = "PBRは純資産に対する株価の倍率。1倍付近でも、資産の質や収益力まで見るのが大事。"
        elif metric["key"] == "roe":
            note = "ROEは自己資本を使ってどれだけ利益を出しているかの目安。高いほど効率は良いけど、借入の影響もあるよ。"
        elif metric["key"] == "dividend_yield":
            note = "配当利回りはインカムの目安。ただし高すぎる場合は減配リスクも一緒に確認しよう。"
        elif metric["key"] == "price":
            note = "株価は他の指標を計算する土台。単独では割安・割高を判断しにくいよ。"
        elif metric["key"] == "volume":
            note = "出来高は売買の活発さを見る数字。少ない銘柄は売買時の価格ぶれに注意。"
        elif metric["key"] == "revenue_profit_trend":
            note = "売上と利益の向きがそろって伸びているかを見ると、業績の勢いをつかみやすい。"
        elif metric["key"] in {"eps", "bps"}:
            note = f"{label}はPERやPBRを読むための土台になる1株あたり指標。"

        sentences.append(f"{label}は{value}{unit}。{note}")

    if missing:
        sentences.append(f"{'、'.join(missing)}は今回のAPI応答では取得できなかったよ。")

    if length == "short":
        return " ".join(sentences[:3])
    if length == "detailed":
        sentences.append("この画像は学習用の要約で、売買推奨ではないよ。決算資料、業績予想、事業リスクも合わせて見てね。")
    return " ".join(sentences)


def analyze(payload: dict[str, Any]) -> dict[str, Any]:
    symbol = str(payload.get("symbol", "")).strip()
    if not re.match(r"^\d{4,5}$", symbol):
        raise ValueError("銘柄コードは4桁または5桁の数字で入力してください。")

    requested = payload.get("metrics") or ["price", "per", "pbr", "roe"]
    requested = [metric for metric in requested if metric in METRIC_DEFINITIONS]
    if not requested:
        raise ValueError("少なくとも1つの指標を選んでください。")

    tone = str(payload.get("tone", "gentle"))
    length = str(payload.get("length", "normal"))
    problems: list[ApiProblem] = []
    metrics, context = build_metrics(symbol, requested, problems)
    explanation = build_explanation(context["company_name"], metrics, tone, length)

    source_map: dict[str, dict[str, str]] = {}
    for metric in metrics:
        if metric.get("source"):
            for source_name in str(metric["source"]).split("/"):
                key = source_name.strip()
                if key:
                    source_map[key] = {"name": key, "url": SOURCE_URLS.get(key, metric.get("source_url", ""))}
    source_map.setdefault("J-Quants", {"name": "J-Quants", "url": SOURCE_URLS["J-Quants"]})
    source_map.setdefault("EDINET DB", {"name": "EDINET DB", "url": SOURCE_URLS["EDINET DB"]})

    return {
        "symbol": security_code4(symbol),
        "jquants_code": security_code_for_jquants(symbol),
        "company_name": context["company_name"],
        "edinet_code": context.get("edinet_code"),
        "metrics": metrics,
        "explanation": explanation,
        "sources": list(source_map.values()),
        "problems": [problem.as_dict() for problem in problems],
        "env": env_status(),
        "generated_at": now_iso(),
        "disclaimer": "この画像は学習用の情報整理であり、投資助言・売買推奨ではありません。",
    }


def sanitize_filename(value: str) -> str:
    value = re.sub(r"[^0-9A-Za-z_.-]+", "_", value)
    value = value.strip("._")
    return value or "stock"


def save_image(payload: dict[str, Any]) -> dict[str, str]:
    analysis = payload.get("analysis")
    if not isinstance(analysis, dict):
        raise ValueError("保存する分析データがありません。")

    image_data = str(payload.get("imageData", ""))
    match = re.match(r"^data:image/png;base64,(.+)$", image_data)
    if not match:
        raise ValueError("PNG画像データが見つかりません。")

    symbol = sanitize_filename(str(analysis.get("symbol", "stock")))
    metric_keys = [
        sanitize_filename(str(metric.get("key", "")))
        for metric in analysis.get("metrics", [])
        if isinstance(metric, dict) and metric.get("key")
    ]
    metric_part = sanitize_filename("-".join(metric_keys[:4]) or "metrics")
    base_name = f"{symbol}_{metric_part}_{today_stamp()}"
    png_path = unique_path(OUTPUT_DIR / f"{base_name}.png")
    json_path = png_path.with_suffix(".json")

    OUTPUT_DIR.mkdir(exist_ok=True)
    png_path.write_bytes(base64.b64decode(match.group(1)))
    json_path.write_text(json.dumps(analysis, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "png": str(png_path.relative_to(BASE_DIR)).replace("\\", "/"),
        "json": str(json_path.relative_to(BASE_DIR)).replace("\\", "/"),
    }


def unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    stem = path.stem
    suffix = path.suffix
    for index in range(2, 1000):
        candidate = path.with_name(f"{stem}_{index}{suffix}")
        if not candidate.exists():
            return candidate
    raise RuntimeError("保存先ファイル名を作れませんでした。")


class StockTeacherHandler(BaseHTTPRequestHandler):
    server_version = "StockTeacher/0.1"

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path == "/api/config":
            self.write_json({"env": env_status(), "generated_at": now_iso()})
            return
        self.serve_static(parsed.path)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        try:
            payload = self.read_json()
            if parsed.path == "/api/analyze":
                self.write_json(analyze(payload))
                return
            if parsed.path == "/api/save-image":
                self.write_json(save_image(payload))
                return
            self.write_error_json(404, "Not found")
        except ValueError as exc:
            self.write_error_json(400, str(exc))
        except Exception as exc:  # noqa: BLE001
            self.write_error_json(500, f"処理に失敗しました: {exc}")

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        sys.stdout.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), format % args))

    def read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        if not raw:
            return {}
        return json.loads(raw.decode("utf-8"))

    def write_json(self, payload: dict[str, Any], status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def write_error_json(self, status: int, message: str) -> None:
        self.write_json({"error": message}, status=status)

    def serve_static(self, request_path: str) -> None:
        if request_path in {"", "/"}:
            target = STATIC_DIR / "index.html"
        else:
            relative = Path(*[part for part in request_path.split("/") if part])
            target = (STATIC_DIR / relative).resolve()
            if not str(target).startswith(str(STATIC_DIR.resolve())):
                self.write_error_json(403, "Forbidden")
                return

        if not target.exists() or not target.is_file():
            self.write_error_json(404, "Not found")
            return

        content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        body = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def run(port: int) -> None:
    load_environment()
    OUTPUT_DIR.mkdir(exist_ok=True)
    address = ("127.0.0.1", port)
    server = ThreadingHTTPServer(address, StockTeacherHandler)
    print(f"Stock Teacher is running: http://127.0.0.1:{port}")
    print("Press Ctrl+C to stop.")
    server.serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run the local stock metric image app.")
    parser.add_argument("--port", type=int, default=int(os.getenv("PORT", "8765")))
    args = parser.parse_args()
    run(args.port)
