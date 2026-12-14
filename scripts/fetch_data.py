import json
import os
import sys
from datetime import datetime, timedelta, timezone
from collections import defaultdict

import requests

OPENROUTER_KEY = os.environ.get("OPENROUTER_API_KEY")
AA_KEY = os.environ.get("ARTIFICIAL_ANALYSIS_API_KEY")  # 免费 Key 即可

OUT = "data/rankings.json"
os.makedirs("data", exist_ok=True)

AA_BASE = "https://artificialanalysis.ai/api/v2"
AA_HEADERS = {"x-api-key": AA_KEY} if AA_KEY else {}

def last_completed_utc_day():
    return (datetime.now(timezone.utc) - timedelta(days=1)).date()

# ---------- OpenRouter Token 榜（保持不变） ----------
def fetch_openrouter_daily(start, end):
    url = "https://openrouter.ai/api/v1/datasets/rankings-daily"
    headers = {"Authorization": f"Bearer {OPENROUTER_KEY}"}
    params = {"start_date": str(start), "end_date": str(end)}
    r = requests.get(url, headers=headers, params=params, timeout=60)
    if r.status_code != 200:
        raise RuntimeError(f"OpenRouter API {r.status_code}: {r.text[:300]}")
    return r.json()

def build_token_leaderboard(raw):
    days = defaultdict(dict)
    for row in raw.get("data", []):
        date = row.get("date")
        model = row.get("model_name") or row.get("model_permaslug") or "unknown"
        if model == "other":
            continue
        days[date][model] = {
            "rank": row.get("rank"),
            "tokens": row.get("total_tokens", 0),
            "provider": (row.get("model_creator") or {}).get("name") or row.get("provider") or "-",
        }

    sorted_dates = sorted(days.keys())
    if not sorted_dates:
        return {"token_usage": {"today": [], "week_change": []}}

    today = sorted_dates[-1]
    today_map = days[today]

    week_ago_date = None
    cutoff = datetime.strptime(today, "%Y-%m-%d").date() - timedelta(days=7)
    for d in sorted_dates:
        if datetime.strptime(d, "%Y-%m-%d").date() <= cutoff:
            week_ago_date = d
    week_ago_map = days.get(week_ago_date, {})

    rows = []
    for model, info in today_map.items():
        prev = week_ago_map.get(model)
        prev_rank = prev["rank"] if prev else None
        rows.append({
            "model": model,
            "provider": info["provider"],
            "rank": info["rank"],
            "tokens": info["tokens"],
            "rank_7d_ago": prev_rank,
            "rank_change_7d": (prev_rank - info["rank"]) if prev_rank is not None else None,
            "is_new": prev_rank is None,
        })

    rows.sort(key=lambda x: x["rank"])
    top_today = rows[:20]
    week_changes = [r for r in rows if r["rank_change_7d"] is not None]
    week_changes.sort(key=lambda x: abs(x["rank_change_7d"]), reverse=True)

    return {
        "token_usage": {
            "today": top_today,
            "week_change": week_changes[:20],
            "as_of_date": today,
            "compare_date": week_ago_date,
        }
    }

# ---------- Artificial Analysis 免费端点 ----------
def fetch_aa_arena(path_suffix):
    """通用抓取函数，path_suffix 如 'text-to-speech/models/free'"""
    url = f"{AA_BASE}/media/{path_suffix}"
    r = requests.get(url, headers=AA_HEADERS, timeout=60)
    if r.status_code == 401:
        raise RuntimeError("Artificial Analysis 401：API Key 无效或未配置")
    if r.status_code == 403:
        raise RuntimeError("Artificial Analysis 403：当前 Key 无权访问该端点（请确认使用的是 /free 端点）")
    if r.status_code != 200:
        raise RuntimeError(f"Artificial Analysis {r.status_code}: {r.text[:300]}")
    return r.json()

def normalize_aa_arena(raw, category_label):
    """将 AA 免费返回数据整理为统一格式"""
    models = raw.get("data", [])
    rows = []
    for m in models:
        creator = (m.get("model_creator") or {}).get("name") or "-"
        rows.append({
            "model": m.get("name") or m.get("slug") or "unknown",
            "provider": creator,
            "elo": m.get("elo"),
            "ci_95": m.get("ci_95"),
        })
    rows.sort(key=lambda x: (x["elo"] is None, -(x["elo"] or 0)))
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    return {"category": category_label, "models": rows}

def main():
    payload = {"generated_at": datetime.now(timezone.utc).isoformat()}

    # --- 1. Token 用量榜（OpenRouter）---
    if OPENROUTER_KEY:
        try:
            end = last_completed_utc_day()
            start = end - timedelta(days=7)
            raw = fetch_openrouter_daily(start, end)
            payload.update(build_token_leaderboard(raw))
        except Exception as e:
            payload["token_usage"] = {"error": str(e), "today": [], "week_change": []}
            print(f"[WARN] OpenRouter: {e}", file=sys.stderr)
    else:
        payload["token_usage"] = {"error": "未配置 OPENROUTER_API_KEY", "today": [], "week_change": []}

    # --- 2. Artificial Analysis 语音 & 视频榜（免费端点）---
    aa_sources = [
        ("text-to-speech/models/free", "speech"),
        ("text-to-video/models/free", "video"),
    ]
    payload["artificial_analysis"] = {}
    for suffix, key in aa_sources:
        if not AA_KEY:
            payload["artificial_analysis"][key] = {"error": "未配置 ARTIFICIAL_ANALYSIS_API_KEY", "models": []}
            continue
        try:
            raw = fetch_aa_arena(suffix)
            payload["artificial_analysis"][key] = normalize_aa_arena(raw, suffix.split("/")[0])
        except Exception as e:
            payload["artificial_analysis"][key] = {"error": str(e), "models": []}
            print(f"[WARN] AA {suffix}: {e}", file=sys.stderr)

    payload.setdefault("meta", {})
    payload["meta"].update({
        "source": "OpenRouter Data API (CC BY 4.0) + Artificial Analysis API (Free tier)",
        "attribution": "Source: OpenRouter (openrouter.ai/rankings); Artificial Analysis (artificialanalysis.ai/data-api)",
    })

    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    print(f"✅ wrote {OUT}")

if __name__ == "__main__":
    main()
