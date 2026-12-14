import json
import os
import sys
from datetime import datetime, timedelta, timezone
from collections import defaultdict

import requests

OPENROUTER_KEY = os.environ["OPENROUTER_API_KEY"]
# 如需接入 Artificial Analysis 语音/视频榜，取消下面注释并配置 key
# AA_KEY = os.environ.get("ARTIFICIAL_ANALYSIS_API_KEY")

OUT = "data/rankings.json"
os.makedirs("data", exist_ok=True)

def last_completed_utc_day():
    """返回最近一个已结束的 UTC 日期（OpenRouter 默认口径）"""
    return (datetime.now(timezone.utc) - timedelta(days=1)).date()

def fetch_openrouter_daily(start, end):
    url = "https://openrouter.ai/api/v1/datasets/rankings-daily"
    headers = {"Authorization": f"Bearer {OPENROUTER_KEY}"}
    params = {"start_date": str(start), "end_date": str(end)}
    r = requests.get(url, headers=headers, params=params, timeout=60)
    if r.status_code != 200:
        raise RuntimeError(f"OpenRouter API {r.status_code}: {r.text[:300]}")
    return r.json()

def build_token_leaderboard(raw):
    """将 OpenRouter 的逐日排名数据聚合成当日榜 + 周变化"""
    days = defaultdict(dict)  # {date: {model_name: {rank, tokens, provider}}}
    meta_as_of = None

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
        return {"token_usage": {"today": [], "week_change": []}, "meta": {}}

    today = sorted_dates[-1]
    today_map = days[today]

    # 找 7 天前（或窗口内最早一天）的同模型排名
    week_ago_date = None
    cutoff = datetime.strptime(today, "%Y-%m-%d").date() - timedelta(days=7)
    for d in sorted_dates:
        if datetime.strptime(d, "%Y-%m-%d").date() <= cutoff:
            week_ago_date = d
    week_ago_map = days.get(week_ago_date, {})

    today_rows = []
    for model, info in today_map.items():
        prev = week_ago_map.get(model)
        prev_rank = prev["rank"] if prev else None
        rank_change = (prev_rank - info["rank"]) if prev_rank is not None else None  # 正数表示排名上升
        today_rows.append({
            "model": model,
            "provider": info["provider"],
            "rank": info["rank"],
            "tokens": info["tokens"],
            "rank_7d_ago": prev_rank,
            "rank_change_7d": rank_change,
            "is_new": prev_rank is None,
        })

    today_rows.sort(key=lambda x: x["rank"])
    top_today = today_rows[:20]  # 前端展示前 20 即可

    # “周变化”视图：按 |变化| 排序，突出上升/下降最明显的模型
    week_changes = [r for r in today_rows if r["rank_change_7d"] is not None]
    week_changes.sort(key=lambda x: abs(x["rank_change_7d"]), reverse=True)

    return {
        "token_usage": {
            "today": top_today,
            "week_change": week_changes[:20],
            "as_of_date": today,
            "compare_date": week_ago_date,
        },
        "meta": {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "source": "OpenRouter Data API (CC BY 4.0)",
            "attribution": f"Source: OpenRouter (openrouter.ai/rankings), as of {meta_as_of or today}",
        },
    }

def main():
    end = last_completed_utc_day()
    start = end - timedelta(days=7)

    payload = {"generated_at": datetime.now(timezone.utc).isoformat()}

    # --- Token 用量榜（OpenRouter）---
    try:
        raw = fetch_openrouter_daily(start, end)
        payload.update(build_token_leaderboard(raw))
    except Exception as e:
        payload["token_usage"] = {"error": str(e), "today": [], "week_change": []}
        print(f"[WARN] OpenRouter failed: {e}", file=sys.stderr)

    # --- 语音/视频榜（Artificial Analysis，可选）---
    # 免费档只返回 model identity + Elo，没有 samples/pricing；如需完整字段需 Pro 及以上
    # if AA_KEY:
    #     try:
    #         aa_tts = requests.get(
    #             "https://artificialanalysis.ai/api/v2/media/text-to-speech/models/free",
    #             headers={"x-api-key": AA_KEY}, timeout=60
    #         ).json()
    #         payload["speech"] = {"models": aa_tts.get("data", [])}
    #     except Exception as e:
    #         payload["speech"] = {"error": str(e), "models": []}

    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    print(f"✅ wrote {OUT}")

if __name__ == "__main__":
    main()
