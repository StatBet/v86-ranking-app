import json, math, re
from pathlib import Path
import numpy as np
from scripts.ranking_engine_v3 import extract_odds_from_history_row, get_avg_odds_score, get_track_distance_group, split_history_parts

ROOT = Path(__file__).resolve().parent
CFG_PATH = ROOT / "config" / "v4_hybrid_weights.json"
V31_PATH = ROOT / "config" / "optimized_ranking_weights_v3.json"

def calc_new_form(history: list[dict], cfg: dict) -> tuple[float, float, float]:
    if not history:
        return 0.0, 0.0, 0.0
    p_base, t_mults, recency = cfg["place_base"], cfg["track_mult"], cfg["recency"]
    tot_form, known_purses = 0.0, []
    for idx, race in enumerate(history[:5]):
        parts = split_history_parts(race.get("raw", ""))
        if len(parts) < 3:
            continue
        trk_raw, plc_raw = parts[0].strip(), parts[2].strip().lower()
        raw_pk = -1.0
        if len(parts) >= 7:
            m = re.search(r"(\d+)", parts[6])
            if m:
                raw_pk = float(m.group(1))
        if raw_pk > 0.0:
            purse_k = max(5.0, raw_pk)
            known_purses.append(purse_k)
        elif raw_pk == 0.0:
            purse_k = 25.0
            known_purses.append(purse_k)
        else:
            purse_k = 30.0
            known_purses.append(purse_k)
        p_val = float(p_base.get(plc_raw, 0.0))
        p_mult = float(np.clip((purse_k / 40.0) ** 0.55, 0.55, 2.35))
        t_mult = next((float(tm) for tname, tm in t_mults.items() if trk_raw.startswith(tname)), 1.0)
        tot_form += p_val * p_mult * t_mult * float(recency[idx])
    if not known_purses:
        return tot_form, 25.0, 25.0
    return tot_form, float(np.mean(known_purses)), float(np.max(known_purses))

def apply_v4_hybrid_ranking(processed_races: list[dict]) -> list[dict]:
    """Add v4_score, v4_rank and v4_win_pct with Travankan class/purse/fresh-EPS/odds boost."""
    if not CFG_PATH.exists() or not V31_PATH.exists():
        return processed_races
    cfg = json.loads(CFG_PATH.read_text(encoding="utf-8"))
    w_v31 = json.loads(V31_PATH.read_text(encoding="utf-8"))
    feat_names = cfg["features"]
    chaos_feats = cfg.get("chaos_features", feat_names)
    w_sm = np.array(cfg["softmax_weights"], dtype=float)
    w_kaos = np.array(cfg["kaos_weights"], dtype=float) if "kaos_weights" in cfg else None
    w_ekaos = np.array(cfg["extrem_kaos_weights"], dtype=float) if "extrem_kaos_weights" in cfg else None
    fav_envs = set(cfg["fav_solid_envs"])

    for race_data in processed_races:
        horses = race_data.get("horses") or []
        if not horses:
            continue
        env_name = str(race_data.get("environment") or (race_data.get("race") or {}).get("environment") or "Neutral")
        n = len(horses)
        all_needed = (
            set(feat_names)
            | set(chaos_feats)
            | {"new_form_raw", "eps_raw", "max_recent_purse", "trav_fresh_eps", "trav_odds_inv", "dist_spec_raw"}
        )
        raw_cols = {c: np.zeros(n, dtype=float) for c in all_needed if not c.startswith("chaos_x_") and c != "spår_x_speed"}

        for i, h in enumerate(horses):
            st, pm = float(h.get("starts") or 0.0), float(h.get("prize_money") or 0.0)
            eps_raw = (pm / st) if st > 0 else 0.0
            fresh_eps = pm / (st + 5.0)
            trav_fresh_eps = pm / (st + 3.0)
            ao = h.get("avg_odds")
            try:
                ao_f = float(ao) if ao is not None and str(ao).strip() != "" else float("nan")
            except (TypeError, ValueError):
                ao_f = float("nan")
            valid_ao = (ao_f == ao_f and ao_f > 0)
            log_odds = -math.log(ao_f) if valid_ao else -5.0
            trav_odds_inv = (1.0 / math.sqrt(ao_f)) if valid_ao else 0.0
            ao_sc = get_avg_odds_score(ao_f if valid_ao else None)
            nf_raw, avg_purse, max_purse = calc_new_form(h.get("history") or [], cfg)
            _ro = race_data.get("race") or race_data
            _md_r = re.search(r"(\d{4})", str(_ro.get("distance") or race_data.get("distance") or ""))
            _dn_r = float(_md_r.group(1)) if _md_r else (min([float(x.get("distance")) for x in horses if str(x.get("distance", "")).isdigit()] or [2140.0]))
            _grp_now = get_track_distance_group(_dn_r)
            _d_raw_val = 0.0
            if _grp_now != "medium":
                _pm_t3 = {"1": 12.0, "2": 8.0, "3": 5.0, "4": 1.5, "5": 1.0}
                _dcnt, _dtop2, _dtop5, _dplc, _dodds = 0, 0, 0, 0.0, []
                for _hr in (h.get("history") or [])[:5]:
                    _rhr = _hr.get("raw", "") if isinstance(_hr, dict) else str(_hr)
                    _pts = split_history_parts(_rhr)
                    if len(_pts) >= 5:
                        _mhd = re.search(r"(\d{4})", _pts[3])
                        if _mhd and get_track_distance_group(float(_mhd.group(1))) == _grp_now:
                            _dcnt += 1
                            _pl = _pts[2].strip().lower()
                            if _pl in ("1", "2"):
                                _dtop2 += 1
                            if _pl in ("1", "2", "3", "4", "5"):
                                _dtop5 += 1
                            _dplc += _pm_t3.get(_pl, 0.0)
                            _ov = extract_odds_from_history_row(_rhr)
                            if _ov and _ov > 1.0:
                                _dodds.append(1.0 / math.sqrt(float(_ov)))
                if (_dcnt == 1 and _dtop2 >= 1) or (_dcnt >= 2 and _dtop5 >= 1):
                    _om = float(np.mean(_dodds)) if _dodds else 0.0
                    _mult_exp = 1.30 if _dcnt >= 3 else 1.0
                    _d_raw_val = (_dplc + 10.0 * _om) * _mult_exp
            if avg_purse <= 0.0 and "recent_prize_score" in h:
                avg_purse = float(h.get("recent_prize_score") or 0.0) + float(h.get("class_change_score") or 0.0)
                max_purse = float(h.get("recent_prize_score") or 0.0)
            v3_raw = sum(float(h.get(col) or 0.0) * float(w) for col, w in w_v31.items() if col in h)
            vals = {
                "v3_raw": v3_raw,
                "new_form_raw": nf_raw,
                "avg_recent_purse": avg_purse,
                "max_recent_purse": max_purse,
                "eps_raw": eps_raw,
                "fresh_eps": fresh_eps,
                "trav_fresh_eps": trav_fresh_eps,
                "avg_odds_score": ao_sc,
                "log_odds": log_odds,
                "trav_odds_inv": trav_odds_inv, "dist_spec_raw": _d_raw_val,
            }
            for c in raw_cols:
                if c in vals:
                    raw_cols[c][i] = vals[c]
                elif c not in ("new_form_score", "eps_score_ny"):
                    raw_cols[c][i] = float(h.get(c) or 0.0)

        if "new_form_score" in raw_cols:
            mx_f = float(np.max(raw_cols["new_form_raw"])) if n else 0.0
            raw_cols["new_form_score"] = (raw_cols["new_form_raw"] / mx_f) * 25.0 if mx_f > 0 else np.zeros(n)
        if "eps_score_ny" in raw_cols:
            mx_e = float(np.max(raw_cols["eps_raw"])) if n else 0.0
            raw_cols["eps_score_ny"] = (raw_cols["eps_raw"] / mx_e) * 25.0 if mx_e > 0 else np.zeros(n)

        z_cols = {}
        for c, arr in raw_cols.items():
            sd = float(np.std(arr, ddof=1)) if n > 1 else 0.0
            z_cols[c] = (arr - float(np.mean(arr))) / sd if sd > 0 else np.zeros(n)

        is_chaos = 1.0 if env_name in ("Kaos", "Extrem kaos") else 0.0
        z_cols["chaos_x_spår"] = is_chaos * z_cols.get("post_score", np.zeros(n))
        z_cols["chaos_x_nyform"] = is_chaos * z_cols.get("new_form_score", np.zeros(n))
        z_cols["chaos_x_speed"] = is_chaos * z_cols.get("speed_score", np.zeros(n))
        z_cols["chaos_x_v3"] = is_chaos * z_cols.get("v3_raw", np.zeros(n))
        z_cols["spår_x_speed"] = z_cols.get("post_score", np.zeros(n)) * z_cols.get("speed_score", np.zeros(n))

        if env_name == "Kaos" and w_kaos is not None:
            raw_sc = np.column_stack([z_cols[fn] for fn in chaos_feats]) @ w_kaos
            sd_s = float(np.std(raw_sc, ddof=1)) if n > 1 else 0.0
            hyb = (raw_sc - float(np.mean(raw_sc))) / sd_s if sd_s > 0 else np.zeros(n)
        elif env_name == "Extrem kaos" and w_ekaos is not None:
            raw_sc = np.column_stack([z_cols[fn] for fn in chaos_feats]) @ w_ekaos
            sd_s = float(np.std(raw_sc, ddof=1)) if n > 1 else 0.0
            hyb = (raw_sc - float(np.mean(raw_sc))) / sd_s if sd_s > 0 else np.zeros(n)
        else:
            sm_raw = np.column_stack([z_cols[fn] for fn in feat_names]) @ w_sm
            sd_sm = float(np.std(sm_raw, ddof=1)) if n > 1 else 0.0
            sm_z = (sm_raw - float(np.mean(sm_raw))) / sd_sm if sd_sm > 0 else np.zeros(n)
            w_v3 = float(cfg["fav_solid_v3_weight"]) if env_name in fav_envs else float(cfg["other_envs_v3_weight"])
            hyb = w_v3 * z_cols["v3_raw"] + (1.0 - w_v3) * sm_z

        # Travankan class/purse/fresh-EPS/market boost (+4.1% Rank 1 on out-of-sample control)
        hyb = (
            hyb
            + 0.10 * z_cols["max_recent_purse"]
            + 0.08 * z_cols["avg_recent_purse"]
            + 0.10 * z_cols["trav_fresh_eps"]
            + 0.10 * z_cols["trav_odds_inv"]
        )
        _ro2 = race_data.get("race") or race_data
        _md_r2 = re.search(r"(\d{4})", str(_ro2.get("distance") or race_data.get("distance") or ""))
        _dn_r2 = float(_md_r2.group(1)) if _md_r2 else (min([float(x.get("distance")) for x in horses if str(x.get("distance", "")).isdigit()] or [2140.0]))
        _dist_pts = float(race_data.get("dist_spec_points", 7.0))
        if get_track_distance_group(_dn_r2) != "medium" and _dist_pts > 0:
            _raw_arr = np.array([float(v["dist_spec_raw"]) for v in vals_list], dtype=float)
            _rmax = float(np.max(_raw_arr))
            if _rmax > 0.0:
                _norm_arr = np.where(_raw_arr > 0.0, _raw_arr / _rmax, 0.0)
                _dist_w = 0.35 * (_dist_pts / 7.0)
                hyb = hyb + _dist_w * _norm_arr
                for _i, _h in enumerate(horses):
                    _h["dist_spec_score"] = int(round(_dist_pts * float(_norm_arr[_i]))) if _raw_arr[_i] > 0.0 else 0
            else:
                for _h in horses:
                    _h["dist_spec_score"] = 0
        else:
            for _h in horses:
                _h["dist_spec_score"] = 0

        ex = np.exp(hyb - float(np.max(hyb)))
        probs = (ex / float(np.sum(ex))) * 100.0
        order = np.argsort(-hyb, kind="mergesort")
        ranks = np.empty(n, dtype=int); ranks[order] = np.arange(1, n + 1)
        for i, h in enumerate(horses):
            h["v4_score"] = round(float(hyb[i]), 4)
            h["v4_rank"] = int(ranks[i])
            h["v4_win_pct"] = round(float(probs[i]), 1)
    return processed_races



