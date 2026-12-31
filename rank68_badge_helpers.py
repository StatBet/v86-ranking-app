def remove_old_top5_badges(badges):
    if not badges:
        return []
    blocked = ["Top5", "Topp 5", "Topp5", "TOP5", "Rank 6-8+", "\U0001f535"]
    return [b for b in badges if not any(x in str(b) for x in blocked)]

def _num(val, default=0.0):
    try:
        return float(val)
    except Exception:
        return default

def is_rank68_v1(h):
    rank = int(_num(h.get("model_rank", 0)))
    return (
        6 <= rank <= 8
        and _num(h.get("spike_score", 0)) >= 170
        and _num(h.get("spread", 0)) <= 51
        and 99 <= _num(h.get("total_score", 0)) <= 139
    )

def is_rank68_v2_strong_b(h):
    rank = int(_num(h.get("model_rank", 0)))
    return (
        6 <= rank <= 8
        and _num(h.get("spike_score", 0)) >= 120
        and _num(h.get("spread", 0)) <= 50
        and _num(h.get("total_score", 0)) >= 105
        and _num(h.get("avg_odds", 999)) <= 15
        and (
            _num(h.get("post", 99)) <= 5
            or _num(h.get("latest_start_score", 0)) >= 7
            or _num(h.get("form_score", 0)) >= 35
        )
    )

def passes_rank68_cleaner(h):
    return (
        _num(h.get("win_score", 0)) >= 25
        or _num(h.get("post", 99)) <= 5
        or _num(h.get("latest_start_score", 0)) >= 7
    )

def get_rank68_badge(h):
    if _num(h.get("percent", 0)) <= 15.0:
        return None
    if not (is_rank68_v1(h) or is_rank68_v2_strong_b(h)):
        return None
    if not passes_rank68_cleaner(h):
        return None
    return "\U0001f539 Rank 6-8"

def apply_rank68_badges(h):
    badges = remove_old_top5_badges(h.get("badges", []))
    badges = [b for b in badges if "Rank 6-8" not in str(b) and "\U0001f539" not in str(b)]
    badge = get_rank68_badge(h)
    if badge:
        badges.append(badge)
    h["badges"] = badges
    return h
