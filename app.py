import re
import streamlit as st
import pandas as pd
import docx
from datetime import datetime
from supabase import create_client
from skrall_badge_engine import apply_skrall_badges
from v4_hybrid_ranking import apply_v4_hybrid_ranking
from v8x_postprocess import (
    apply_v8x_postprocess,
    apply_final_skrall_fallback,
)
from environment_live_engine import environment_label, classify_environment
from v85_six_environment_rules import apply_six_environment_rules
from badge_engine import (
    assign_badges,
    calculate_spike_score,
    _rank_horses_by_total_score,
    apply_system_only_value_flags,
)
from live_hybrid_spike_engine_BEFORE_D_20260818 import (
    get_hybrid_round_spikes as get_legacy_hybrid_round_spikes,
)
from live_hybrid_spike_engine_D import (
    get_hybrid_v3_round_spikes as get_hybrid_d_round_spikes,
)

from loser_badge_helpers import apply_loser_badges_to_race
from debug_live_lopp_sums import get_live_lopp_sum_debug
#from loppbadge_sum_helpers import get_sum_loppbadge
from badge_rules import (
    get_race_metrics,
    get_loppbadge,
    apply_model_probabilities,
)

from live_rank_probability_engine_v2 import (
    assign_rank_probabilities,
)


from scripts.ranking_engine_v3 import (
    parse_input,
    add_dynamic_scores,
    calculate_total_score,
    apply_optimized_ranking,
    scoring_rules
)

from scripts.parser_atg_new import parse_new_atg_format


st.set_page_config(page_title="V86 Ranking App", layout="wide")
st.title("V86 Ranking App")

@st.cache_resource
def get_supabase_client():
    return create_client(
        st.secrets["SUPABASE_URL"],
        st.secrets["SUPABASE_KEY"],
    )

supabase = get_supabase_client()

@st.cache_data(ttl=600)
def get_supabase_status():
    try:
        supabase.storage.from_("startfiler").list("", {"limit": 1, "offset": 0})
        return True, ""
    except Exception as error:
        return False, str(error)

supabase_ok, supabase_err = get_supabase_status()
if not supabase_ok:
    st.info("Kör i lokalt läge (Supabase Storage svarar inte just nu). Ladda upp din startfil med Upload-knappen nedan.")




def read_docx(file):
    doc = docx.Document(file)
    text = []

    for para in doc.paragraphs:
        if para.text.strip():
            text.append(para.text.strip())

    for table in doc.tables:
        for row in table.rows:
            cells = []
            for cell in row.cells:
                if cell.text.strip():
                    cells.append(cell.text.strip())
            if cells:
                text.append(" | ".join(cells))

    return "\n".join(text)


def clean_atg_header(raw_data):
    if "Avdelning 1," in raw_data:
        raw_data = raw_data.split("Avdelning 1,", 1)[1]
        raw_data = "Avdelning 1," + raw_data
    elif "Avdelning 1" in raw_data:
        raw_data = raw_data.split("Avdelning 1", 1)[1]
        raw_data = "Avdelning 1" + raw_data

    return raw_data


def int_slider(label, value, min_value=-50, max_value=50, key=None):
    return st.slider(
        label,
        min_value=min_value,
        max_value=max_value,
        value=int(value),
        step=1,
        key=key
    )


def format_horse_display_name(name: str) -> str:
    if not name:
        return ""
    return re.sub(r"(?<!\s)([hvs]\d{1,2})$", r" \1", str(name).strip())


@st.fragment
def render_manual_adjustments(race_no, horses):
    """Render manual scratch/shoe/stable-form checkboxes without rerunning the full app."""
    with st.expander(f"Manuell strykning - Avdelning {race_no}"):
        cols = st.columns(3)
        for idx, horse in enumerate(horses):
            number = horse.get("number", 0)
            name = horse.get("horse", "")
            cols[idx % 3].checkbox(
                f"{number} {format_horse_display_name(name)}",
                value=False,
                key=f"scratch_checkbox_{race_no}_{idx}_{name}",
            )

    with st.expander(f"Manuell skorjustering - Avdelning {race_no}"):
        cols = st.columns(3)
        for idx, horse in enumerate(horses):
            number = horse.get("number", 0)
            name = horse.get("horse", "")
            cols[idx % 3].checkbox(
                f"{number} {format_horse_display_name(name)}",
                value=False,
                key=f"shoe_checkbox_{race_no}_{idx}_{name}",
            )

    with st.expander(f"Manuell stallform - Avdelning {race_no}"):
        cols = st.columns(3)
        for idx, horse in enumerate(horses):
            number = horse.get("number", 0)
            name = horse.get("horse", "")
            cols[idx % 3].checkbox(
                f"{number} {format_horse_display_name(name)}",
                value=False,
                key=f"stall_checkbox_{race_no}_{idx}_{name}",
            )


st.sidebar.title("Poängpanel")
st.sidebar.caption("Ändra poäng här. Resultatet uppdateras automatiskt.")


with st.sidebar.expander("Spel%", expanded=True):
    use_spel_percent = st.toggle(
        "Använd spel% i totalpoäng",
        value=False,
        key="sidebar_use_spel_percent"
    )

    for i, value in enumerate(scoring_rules["spel_percent_points"]):
        scoring_rules["spel_percent_points"][i] = int_slider(
            f"Spel% grupp {i + 1}",
            value,
            0,
            40,
            f"sidebar_spel_{i}"
        )

    scoring_rules["spel_percent_group_threshold"] = int_slider(
        "Gruppgräns %-enheter",
        scoring_rules["spel_percent_group_threshold"],
        0,
        10,
        "sidebar_spel_threshold"
    )


with st.sidebar.expander("Snittodds"):
    for i, row in enumerate(scoring_rules["avg_odds_ranges"]):
        row["points"] = int_slider(
            f"Odds {row['min']}–{row['max']}",
            row["points"],
            0,
            40,
            f"sidebar_odds_{i}"
        )


with st.sidebar.expander("Seger%"):
    for i, value in enumerate(scoring_rules["win_percent_points"]):
        scoring_rules["win_percent_points"][i] = int_slider(
            f"Seger% grupp {i + 1}",
            value,
            0,
            40,
            f"sidebar_win_{i}"
        )

    scoring_rules["win_percent_group_threshold"] = int_slider(
        "Gruppgräns %-enheter",
        scoring_rules["win_percent_group_threshold"],
        0,
        10,
        "sidebar_win_threshold"
    )


with st.sidebar.expander("Plats%"):
    for i, value in enumerate(scoring_rules["place_percent_points"]):
        scoring_rules["place_percent_points"][i] = int_slider(
            f"Plats% grupp {i + 1}",
            value,
            0,
            40,
            f"sidebar_place_{i}"
        )

    scoring_rules["place_percent_group_threshold"] = int_slider(
        "Gruppgräns %-enheter",
        scoring_rules["place_percent_group_threshold"],
        0,
        10,
        "sidebar_place_threshold"
    )


with st.sidebar.expander("Prissumma"):
    for i, value in enumerate(scoring_rules["prize_money_points"]):
        scoring_rules["prize_money_points"][i] = int_slider(
            f"Prissumma grupp {i + 1}",
            value,
            0,
            40,
            f"sidebar_prize_{i}"
        )

    scoring_rules["prize_money_group_threshold_percent"] = int_slider(
        "Gruppgräns %",
        scoring_rules["prize_money_group_threshold_percent"],
        0,
        20,
        "sidebar_prize_threshold"
    )


with st.sidebar.expander("Senaste 5 prispengar"):
    for i, row in enumerate(scoring_rules.get("recent_prize_ranges", [])):
        row["points"] = int_slider(
            f"Min {row['min']} kr",
            row["points"],
            0,
            30,
            f"sidebar_recent_prize_{i}"
        )


with st.sidebar.expander("Kuskmodell"):
    if False: st.caption("Automatisk kuskpoäng hämtas från config/driver_stats.json.")

    scoring_rules["driver_min_starts"] = int_slider(
        "Minsta antal lopp för kuskpoäng",
        scoring_rules.get("driver_min_starts", 70),
        0,
        500,
        "sidebar_driver_min_starts"
    )

    scoring_rules["driver_mid_starts"] = int_slider(
        "Gräns nivå 2",
        scoring_rules.get("driver_mid_starts", 150),
        0,
        1000,
        "sidebar_driver_mid_starts"
    )

    scoring_rules["driver_high_starts"] = int_slider(
        "Gräns nivå 3",
        scoring_rules.get("driver_high_starts", 300),
        0,
        1500,
        "sidebar_driver_high_starts"
    )

    scoring_rules["driver_low_multiplier"] = st.slider(
        "Multiplier låg nivå",
        min_value=0.0,
        max_value=2.0,
        value=float(scoring_rules.get("driver_low_multiplier", 0.75)),
        step=0.05,
        key="sidebar_driver_low_multiplier"
    )

    scoring_rules["driver_mid_multiplier"] = st.slider(
        "Multiplier mellan nivå",
        min_value=0.0,
        max_value=2.0,
        value=float(scoring_rules.get("driver_mid_multiplier", 1.0)),
        step=0.05,
        key="sidebar_driver_mid_multiplier"
    )

    scoring_rules["driver_high_multiplier"] = st.slider(
        "Multiplier hög nivå",
        min_value=0.0,
        max_value=2.0,
        value=float(scoring_rules.get("driver_high_multiplier", 1.25)),
        step=0.05,
        key="sidebar_driver_high_multiplier"
    )


with st.sidebar.expander("Form"):
    for placement in list(scoring_rules["form_points"].keys()):
        scoring_rules["form_points"][placement] = int_slider(
            f"Placering {placement}",
            scoring_rules["form_points"][placement],
            0,
            25,
            f"sidebar_form_{placement}"
        )


with st.sidebar.expander("Senaste start"):
    for placement in list(scoring_rules["latest_start_points"].keys()):
        scoring_rules["latest_start_points"][placement] = int_slider(
            f"Senaste start {placement}",
            scoring_rules["latest_start_points"][placement],
            0,
            25,
            f"sidebar_latest_{placement}"
        )


with st.sidebar.expander("Starter"):
    for i, row in enumerate(scoring_rules["starts_points"]):
        row["points"] = int_slider(
            f"{row['min']}–{row['max']} starter",
            row["points"],
            -30,
            30,
            f"sidebar_starts_{i}"
        )


with st.sidebar.expander("Rekord"):
    if False: st.caption("Rekordpoängen beräknas nu relativt inom loppet.")


    
with st.sidebar.expander("Vagn / Skor / Manuell"):
    scoring_rules["american_wagon_bonus"] = int_slider(
        "Amerikansk vagn bonus",
        scoring_rules["american_wagon_bonus"],
        0,
        30,
        "sidebar_wagon_bonus"
    )

    scoring_rules["american_wagon_max_recent_count"] = int_slider(
        "Max amerikansk senaste 5",
        scoring_rules["american_wagon_max_recent_count"],
        0,
        5,
        "sidebar_wagon_recent"
    )

    manual_shoe_bonus = int_slider(
        "Skorpoäng per ikryssad häst",
        10,
        -20,
        30,
        "sidebar_manual_shoe_bonus"
    )

    manual_stallform_bonus = int_slider(
        "Stallformpoäng per ikryssad häst",
        8,
        0,
        30,
        "sidebar_manual_stallform_bonus"
    )


with st.sidebar.expander("Inaktivitet"):
    inactivity_days_limit = int_slider(
        "Dagar utan start",
        90,
        0,
        365,
        "sidebar_inactivity_days"
    )

    inactivity_penalty = int_slider(
        "Poängavdrag",
        -5,
        -50,
        0,
        "sidebar_inactivity_penalty"
    )


with st.sidebar.expander("Galopp / Kön"):
    scoring_rules["gallop_penalty"] = int_slider(
        "Galoppavdrag",
        scoring_rules["gallop_penalty"],
        -30,
        0,
        "sidebar_gallop_penalty"
    )

    scoring_rules["gallop_penalty_min_count"] = int_slider(
        "Min antal galopper",
        scoring_rules["gallop_penalty_min_count"],
        1,
        5,
        "sidebar_gallop_min"
    )

    scoring_rules["gender_penalty_sto_mixed"] = int_slider(
        "Sto mot hingst/vallack",
        scoring_rules["gender_penalty_sto_mixed"],
        -30,
        0,
        "sidebar_gender_penalty"
    )


with st.sidebar.expander("Tillägg distans"):
    scoring_rules["distance_addition_penalty"]["1640"] = int_slider(
        "1640m per 20m",
        scoring_rules["distance_addition_penalty"]["1640"],
        -40,
        0,
        "sidebar_dist_1640"
    )

    scoring_rules["distance_addition_penalty"]["2140"] = int_slider(
        "2140m per 20m",
        scoring_rules["distance_addition_penalty"]["2140"],
        -40,
        0,
        "sidebar_dist_2140"
    )

    scoring_rules["distance_addition_penalty"]["2640"] = int_slider(
        "2640m+ per 20m",
        scoring_rules["distance_addition_penalty"]["2640"],
        -40,
        0,
        "sidebar_dist_2640"
    )

    scoring_rules["dist_spec_points"] = int_slider(
        "Distansgynnad (kort/lång)",
        int(scoring_rules.get("dist_spec_points", 10)),
        0,
        25,
        "sidebar_dist_spec_points"
    )

st.subheader("📚 Startfiler")

try:
    files = supabase.storage.from_("startfiler").list(
        "",
        {
            "limit": 1000,
            "offset": 0,
        },
    )

    file_names = sorted(
        [
            file["name"]
            for file in files
            if file.get("name", "").lower().endswith(".txt")
        ],
        reverse=True,
    )

except Exception as error:
    st.error(f"Kunde inte läsa startfiler:\n\n{error}")
    file_names = []


selected_library_file = st.selectbox(
    "Välj en sparad startfil",
    options=["— Välj fil —"] + file_names,
    key="supabase_startfile_select",
)


uploaded_file = st.file_uploader(
    "Ladda upp startlista (.txt eller .docx)",
    type=["txt", "docx"],
    key="main_file_uploader",
)


raw_data = None
source_name = None


# En lokalt uppladdad fil har företräde.
if uploaded_file is not None:

    source_name = uploaded_file.name

    if uploaded_file.name.lower().endswith(".txt"):
        file_bytes = uploaded_file.getvalue()

        try:
            raw_data = file_bytes.decode("utf-8")
        except UnicodeDecodeError:
            raw_data = file_bytes.decode("latin-1")

        raw_data = clean_atg_header(raw_data)

    else:
        raw_data = read_docx(uploaded_file)
        raw_data = clean_atg_header(raw_data)


# Om ingen lokal fil är uppladdad kan en fil från biblioteket användas.
elif selected_library_file != "— Välj fil —":

    source_name = selected_library_file

    try:
        file_bytes = supabase.storage.from_("startfiler").download(
            selected_library_file
        )

        try:
            raw_data = file_bytes.decode("utf-8")
        except UnicodeDecodeError:
            raw_data = file_bytes.decode("latin-1")

        raw_data = clean_atg_header(raw_data)

    except Exception as error:
        st.error(f"Kunde inte hämta startfilen:\n\n{error}")


if raw_data is not None:

    races = parse_input(raw_data)

    races = [
        r for r in races
        if r["race"].get("track") != "UNKNOWN"
        and r["race"].get("distance", 0) > 0
        and r["race"].get("start") != "unknown"
    ]

    if not races or any(len(r["horses"]) <= 1 for r in races):
        races = parse_new_atg_format(raw_data)

    races = [
        r for r in races
        if r["race"].get("track") != "UNKNOWN"
        and r["race"].get("distance", 0) > 0
        and r["race"].get("start") != "unknown"
    ]


    # Spara automatiskt en giltig lokalt uppladdad TXT-fil i Supabase.
    if (
        uploaded_file is not None
        and uploaded_file.name.lower().endswith(".txt")
        and races
        and uploaded_file.name not in file_names
    ):
        try:
            supabase.storage.from_("startfiler").upload(
                path=uploaded_file.name,
                file=uploaded_file.getvalue(),
                file_options={
                    "content-type": "text/plain",
                },
            )

            st.success(
                f"☁️ {uploaded_file.name} sparades automatiskt "
                "i det gemensamma biblioteket."
            )

        except Exception as error:
            st.warning(
                "Rankingen kan fortsätta, men filen kunde inte sparas "
                f"i biblioteket:\n\n{error}"
            )


    all_spike_candidates = []

    st.write("Antal tecken inläst:", len(raw_data))
    st.write("Antal avdelningar hittade:", len(races))

    st.button(
        "🔄 Omräkning",
        key="global_manual_recalculation",
        type="primary",
        help=(
            "Kryssa först i alla önskade Struken/Skor/Stallform. "
            "Tryck sedan här för att räkna om hela omgången, inklusive miljö och skrällar."
        ),
    )

    processed_races = []
    summary_placeholder = st.empty()

    live_debug_rows = []

    for race_data in races:
        race = race_data["race"]
        all_horses = race_data["horses"]

        st.subheader(
            f"{race['track']} - Avdelning {race['race_no']} - "
            f"{race['distance']}m ({race['start']})"
        )

        # Render controls against the original field so a scratched horse remains
        # visible and can be restored by unchecking it on a later recalculation.
        render_manual_adjustments(race["race_no"], all_horses)

        # Preserve the original index because the existing shoe/stallform checkbox
        # keys are index-based. This keeps their behaviour exactly as before.
        original_idx = {
            (horse.get("number", 0), horse.get("horse", "")): idx
            for idx, horse in enumerate(all_horses)
        }

        horses = [
            horse
            for idx, horse in enumerate(all_horses)
            if not st.session_state.get(
                f"scratch_checkbox_{race['race_no']}_{idx}_{horse.get('horse', '')}",
                False,
            )
        ]

        scratched_count = len(all_horses) - len(horses)
        if scratched_count:
            if False: st.caption(f"Strukna hästar: {scratched_count}")

        if not horses:
            st.error("Alla hästar i avdelningen är markerade som strukna.")
            continue

        # Critical: remove scratched horses BEFORE every within-race dynamic score,
        # ranking, badge, environment, Hybrid and V8X calculation.
        horses = add_dynamic_scores(horses, race)

        for _h in horses: _h["environment"] = race.get("final_environment_v2", race.get("environment", ""))
        horses = apply_loser_badges_to_race(horses)

       

        #if horses:
            #st.write("DEBUG första häst keys:", list(horses[0].keys()))
            #st.write("DEBUG första häst:", horses[0])

        #sum_badge = get_sum_loppbadge(horses)

        #if sum_badge and sum_badge.get("badge"):
            #st.info(
                #f"{sum_badge['badge']} | TotalSum: {sum_badge['total_sum']} | SpikeSum: {sum_badge['spike_sum']}"
            #)

        #sum_badge = get_sum_loppbadge(horses)

        #if sum_badge and sum_badge.get("badge"):
            #st.info(
                #f"{sum_badge['badge']} | TotalSum: {sum_badge['total_sum']} | SpikeSum: {sum_badge['spike_sum']}"
            #)

        for idx, horse in enumerate(horses):
            name = horse.get("horse", "")
            source_idx = original_idx.get((horse.get("number", 0), name), idx)
            shoe_key = f"shoe_checkbox_{race['race_no']}_{source_idx}_{name}"
            stall_key = f"stall_checkbox_{race['race_no']}_{source_idx}_{name}"

            horse["shoe_score"] = (
                manual_shoe_bonus
                if st.session_state.get(shoe_key, False)
                else 0
            )
            horse["stallform_score"] = (
                manual_stallform_bonus
                if st.session_state.get(stall_key, False)
                else 0
            )

        for horse in horses:
            history = horse.get("history", [])

            if history:
                latest_date = history[0].get("date", "")

                try:
                    latest_date_obj = datetime.strptime(latest_date, "%Y-%m-%d")
                    days_since = (datetime.today() - latest_date_obj).days

                    if days_since > inactivity_days_limit:
                        horse["inactivity_score"] = inactivity_penalty
                    else:
                        horse["inactivity_score"] = 0

                except Exception:
                    horse["inactivity_score"] = 0
            else:
                horse["inactivity_score"] = 0

        if not use_spel_percent:
            for horse in horses:
                horse["spel_score"] = 0

        for horse in horses:
            horse["total_score"] = calculate_total_score(horse)
        horses = apply_optimized_ranking(horses)

        # Loser-logiken skyddar model_rank 1-5. Sätt därför den faktiska
        # totalrankingen innan badges/spike/loser beräknas, i samma ordning
        # som den historiska rankingbyggaren.
        ranked_for_model_rank = sorted(
            horses,
            key=lambda h: h.get("total_score", 0),
            reverse=True
        )
        for model_rank, horse in enumerate(ranked_for_model_rank, start=1):
            horse["model_rank"] = model_rank

        race_for_badges = dict(race)
        race_for_badges["horses"] = horses

        horses = assign_badges(horses, race_for_badges)

        for h in horses:
            h["race_no"] = race.get("race_no", "")
            h["race_track"] = race.get("track", "")
            h["spike_score"] = calculate_spike_score(h, race_for_badges)

        for _h in horses: _h["environment"] = race.get("final_environment_v2", race.get("environment", ""))
        horses = apply_loser_badges_to_race(horses)

        debug_sums = get_live_lopp_sum_debug(horses)

        is_compact = (
            debug_sums["total_sum"] <= 1165
            or debug_sums["spike_sum"] <= 1097
        )

        race["is_compact"] = is_compact
        race["debug_sums"] = debug_sums  

        #if False: st.caption(
            #f"DEBUG lopp-summor | "        
            #f"TotalSum: {debug_sums['total_sum']} | "
            #f"SpikeSum: {debug_sums['spike_sum']} | "
            #f"CompactTotal: {debug_sums['compact_total']} | "
            #f"CompactSpike: {debug_sums['compact_spike']} | "
            #f"ChaosTotal: {debug_sums['chaos_total']} | "
            #f"ChaosSpike: {debug_sums['chaos_spike']}"
        #)

        live_debug_rows.append({
            "race_no": race["race_no"],
            "track": race["track"],
            "total_sum": debug_sums["total_sum"],
            "spike_sum": debug_sums["spike_sum"],
        })

        pd.DataFrame(live_debug_rows).to_csv("live_lopp_sums_debug.csv", index=False)

        race_output_placeholder = st.empty()

        processed_races.append({
            "race": race,
            "horses": horses,
            "placeholder": race_output_placeholder
        })

    # ============================================================
    # ENVIRONMENT V2 + HYBRID D — KORREKT LIVE-ORDNING
    # ============================================================

    # 1) Initial Environment V2 på den ursprungliga TotalScore-rankingen.
    #    Detta sparas endast för migration/audit.
    for race_data in processed_races:
        initial_order = sorted(
            race_data.get("horses", []),
            key=lambda h: h.get("total_score", 0),
            reverse=True,
        )
        classify_environment(
            race_data,
            initial_order,
            stage="initial",
        )

    # 2) LEGACY Hybrid körs fortfarande internt FÖRE Skräll.
    #    Orsak: den frysta Skräll/V8X-logiken använder gamla leaf/environment-
    #    fält. Dessa får inte ändras när D införs.
    legacy_top_spikes = get_legacy_hybrid_round_spikes(
        all_races=processed_races,
        calculate_spike_score=calculate_spike_score,
        rank_horses=_rank_horses_by_total_score,
        apply_value_flags=apply_system_only_value_flags,
    )
    for _rd in processed_races:
        for _h in _rd.get('horses', []):
            _h['badges'] = [_b for _b in _h.get('badges', []) if not any(_k in str(_b) for _k in ('Toppspik', 'Topp', '🟦 Spik', '🟩'))]

    # 3) Fryst Skrällmotor får exakt samma legacy leaf-data som tidigare.
    processed_races = apply_skrall_badges(processed_races)

    # 4) V8X:s frysta rankingkorrigeringar körs.
    #    Här uppstår den SLUTLIGA rankingordningen.
    processed_races = apply_v8x_postprocess(processed_races)

    # 5) Miljö V3 räknas om på den nya optimerade rankingen (inkl. ev. manuella strykningar/skor/stallform)
    for race_data in processed_races:
        final_order = sorted(
            race_data.get("horses", []),
            key=lambda h: h.get("opt_rank", 999),
        )
        classify_environment(
            race_data,
            final_order,
            stage="final",
        )

    processed_races = apply_final_skrall_fallback(
        processed_races
    )
    for _rd in processed_races:
        _rd["dist_spec_points"] = scoring_rules.get("dist_spec_points", 10)
    processed_races = apply_v4_hybrid_ranking(processed_races)
    for race_data in processed_races:
        for h in race_data.get('horses', []):
            if 'v4_rank' in h:
                h['opt_rank'] = h['v4_rank']
                h['opt_win_pct'] = h['v4_win_pct']
                h['opt_score'] = round(50.0 + float(h['v4_score']) * 10.0, 1)


    # 6) Först NU körs den låsta Hybrid D:
    #    Final Environment V2 -> Spike V2 -> Hybrid-val -> Rescue V1.
    #    D:s övriga rank/score-features behåller sin frysta basdefinition.
    top_spikes = get_hybrid_d_round_spikes(
        all_races=processed_races,
        calculate_spike_score=calculate_spike_score,
        rank_horses=_rank_horses_by_total_score,
        apply_value_flags=apply_system_only_value_flags,
    )

    # Gamla Skräll Premium är avvecklad.
    # Rensa både flaggan och eventuell kvarvarande badge efter slutmotorn,
    # så att endast den frysta 06/79/BRED-ENV A/DIRECT-B-SKRÄLLEN kan visas.
    for race_data in processed_races:
        for horse in race_data.get("horses", []):
            horse["skrall_premium"] = False
            horse["badges"] = [
                badge
                for badge in horse.get("badges", [])
                if "PREMIUM" not in str(badge).upper()
            ]

    # Endast visning – påverkar inte hybridmotorn eller spikvalen.
    hybrid_audit_rows = []

    for race_data in processed_races:
        race = race_data["race"]

        ranked_horses = sorted(
            race_data["horses"],
            key=lambda horse: horse.get("total_score", 0),
            reverse=True,
        )

        if not ranked_horses:
            continue

        rank1 = ranked_horses[0]

        metrics = get_race_metrics(ranked_horses)
        loppbadge = get_loppbadge(metrics)

        spike_percent = rank1.get(
            "hybrid_spike_percent"
        )

        environment_percent = rank1.get(
            "hybrid_environment_percent"
        )

        available_percentages = [
            float(value)
            for value in [
                spike_percent,
                environment_percent,
            ]
            if value is not None
        ]

        best_percent = (
            max(available_percentages)
            if available_percentages
            else None
        )

        selected_position = rank1.get(
            "hybrid_spike_position"
        )

        hybrid_audit_rows.append({
            "Avd": race.get("race_no", ""),
            "Rank 1": rank1.get(
                "horse",
                rank1.get("name", ""),
            ),
            "Lopptyp": loppbadge.get(
                "label",
                "Okänd",
            ),
            "Spread 1–8": round(
                float(metrics.get("spread_1_8", 0)),
                1,
            ),
            "Score gap 1–2": round(
                float(metrics.get("gap_1_2", 0)),
                1,
            ),
            "Spike %": (
                round(float(spike_percent), 2)
                if spike_percent is not None
                else None
            ),
            "Miljö %": (
                round(float(environment_percent), 2)
                if environment_percent is not None
                else None
            ),
            "Bästa motor": (
                "ENVIRONMENT"
                if (
                    environment_percent is not None
                    and (
                        spike_percent is None
                        or float(environment_percent)
                        > float(spike_percent)
                    )
                )
                else "SPIKE"
            ),
            "Bästa %": (
                round(best_percent, 2)
                if best_percent is not None
                else None
            ),

            "Spike match": (
                "JA"
                if rank1.get(
                    "hybrid_spike_profile_matched",
                    False,
                )
                else "NEJ"
            ),
            "Spikeprofil": rank1.get(
                "hybrid_spike_profile",
                "",
            ),
            
            "Vald": (
                "JA"
                if selected_position is not None
                else "NEJ"
            ),
            "Spikplats": selected_position or "",
        })

    SHOW_HYBRID_DEBUG = False

    if SHOW_HYBRID_DEBUG:
        with st.expander(
            "🔍 Hybridkontroll – alla lopp",
            expanded=True,
        ):
            hybrid_audit_df = pd.DataFrame(
                hybrid_audit_rows
            )

            if not hybrid_audit_df.empty:
                hybrid_audit_df = (
                    hybrid_audit_df
                    .sort_values(
                        ["Bästa %", "Avd"],
                        ascending=[False, True],
                    )
                    .reset_index(drop=True)
                )

                st.dataframe(
                    hybrid_audit_df,
                    width="stretch",
                    hide_index=True,
                )


    with summary_placeholder.container():
        st.subheader("🎯 Omgångens spikförslag")

        for _rd in processed_races:
            _hs_v4 = sorted(_rd.get("horses", []), key=lambda _x: int(_x.get("v4_rank", 99)))
            _hs_sp = sorted(_rd.get("horses", []), key=lambda _x: -float(_x.get("spike_score", 0)))
            _sp_rk = {id(_x): _i + 1 for _i, _x in enumerate(_hs_sp)}
            _gap12 = (float(_hs_v4[0].get("v4_win_pct", 0)) - float(_hs_v4[1].get("v4_win_pct", 0))) if len(_hs_v4) > 1 else 0.0
            for _h in _rd.get("horses", []):
                _h["_v4_gap12"] = _gap12
                _h["_spike_rk_race"] = _sp_rk.get(id(_h), 99)

        def _kombo4_sc(_h):
            return (
                0.5 * float(_h.get("hybrid_selected_percent") or 0.0)
                + 0.5 * float(_h.get("v4_win_pct") or 0.0)
                + 0.5 * float(_h.get("_v4_gap12") or 0.0)
                + (4.0 if int(_h.get("_spike_rk_race", 99)) == 1 else 0.0)
            )

        if top_spikes:
            _sp1 = sorted(top_spikes, key=lambda _h: (0 if int(_h.get("v4_rank", 99)) == 1 else 1, -_kombo4_sc(_h)))[0]
            _rest = sorted([_h for _h in top_spikes if id(_h) != id(_sp1)], key=lambda _h: -_kombo4_sc(_h))
            top_spikes = ([_sp1] + _rest)[:3]
            _top3_ids = {id(_h) for _h in top_spikes}
            for _rd in processed_races:
                for _h in _rd.get("horses", []):
                    _bs = [str(_b) for _b in _h.get("badges", []) if "Toppspik" not in str(_b) and not str(_b).endswith("Spik")]
                    if id(_h) in _top3_ids:
                        _idx_sp = [id(_x) for _x in top_spikes].index(id(_h))
                        _bs.insert(0, "🟩 Toppspik" if _idx_sp < 2 else "🟦 Spik")
                    _h["badges"] = _bs

        for i, horse in enumerate(top_spikes, start=1):
            if i > 3:
                continue

            badge = "🟩 Toppspik" if i <= 2 else "🟦 Spik"

            selected_engine = horse.get(
                "hybrid_selected_engine",
                "UNKNOWN"
            )

            selected_percent = horse.get(
                "hybrid_selected_percent"
            )
            v4_wp = horse.get('v4_win_pct', horse.get('opt_win_pct'))

            if selected_percent is not None:
                chance_text = (
                    f"**V4-vinst%: {float(v4_wp):.1f}%** " if v4_wp is not None else f"**Hybridchans: {float(selected_percent):.1f}%** "
                    f"({selected_engine})"
                )
            else:
                chance_text = "**Hybridchans: saknas**"

            if False: st.caption(
                f"Hybridmotor: {selected_engine} | "
                f"Spikeprofil: "
                f"{horse.get('hybrid_spike_percent', 'saknas')} | "
                f"Rank1-miljö: "
                f"{horse.get('hybrid_environment_percent', 'saknas')}"
            )

            value_names = horse.get("value_candidate_names", [])
            value_text = ""

            if False and value_names:
                value_text = (
                    "\n\nSystem-only valuekandidat(er): "
                    + ", ".join(value_names)
                )

            st.markdown(
                f"""
    {badge} **{format_horse_display_name(horse.get("horse", horse.get("name", "")))}**
    — Avd {horse.get("race_no", "")}
    — Rank: {horse.get("_model_rank_live", horse.get("model_rank", ""))}
    — Score: {round(horse.get("total_score", 0), 1)}
    — SpikeScore: {round(horse.get("spike_score", 0), 1)}
    — Spel%: {horse.get("percent", 0)}%
    {chance_text}
    {value_text}
    """
            )

    for race_data in processed_races:
        # Legacy badges, race environment and probability engine keep using the
        # original total_score order they were trained/validated on.
        horses = sorted(
            race_data["horses"],
            key=lambda x: x.get("total_score", 0),
            reverse=True
        )

        from rank68_badge_helpers import apply_rank68_badges

        for h in horses:
            h = apply_rank68_badges(h)

        # Rank 6-8-signaler och loser-signalen är ömsesidigt uteslutande.
        # Om en häst har fått 🔵/🔹 Rank 6-8 rensas en eventuell gammal 🔴
        # innan loser-logiken körs igen.
        for h in horses:
            badge_text = " ".join(map(str, h.get("badges", [])))
            if (
                "Rank 6-8" in badge_text
                or "🔵" in badge_text
                or "🔹" in badge_text
            ):
                h["badges"] = [
                    badge
                    for badge in h.get("badges", [])
                    if badge != "🔴"
                ]

        for _h in horses: _h["environment"] = race.get("final_environment_v2", race.get("environment", ""))
        horses = apply_loser_badges_to_race(horses)

        metrics = get_race_metrics(horses)
        loppbadge = get_loppbadge(metrics)

        rank1_horse = horses[0] if horses else {}

        leaf_id = rank1_horse.get(
            "hybrid_environment_leaf_id"
        )

        try:
            leaf_id = int(leaf_id)
        except (TypeError, ValueError):
            leaf_id = None

        environment_badges = {
            20: {
                "type": "success",
                "text": "🟢 Favoritmiljö | Rank 1–3: 76%",
            },
            19: {
                "type": "success",
                "text": "🟢 Favoritmiljö | Rank 1–3: 73%",
            },
            8: {
                "type": "info",
                "text": "🔵 Kompakt miljö | Rank 1–5: 80%",
            },
            4: {
                "type": "warning",
                "text": "🟠 Jämnt lopp | Rank 6+: 33%",
            },
            10: {
                "type": "warning",
                "text": "🟠 Skrällmiljö | Rank 6+: 31%",
            },
            5: {
                "type": "error",
                "text": "🔴 Kaosmiljö | Rank 6+: 43%",
            },
        }

        environment_badge = environment_badges.get(
            leaf_id
        )

        is_compact = race_data["race"].get("is_compact", False)
        debug_sums = race_data["race"].get("debug_sums", {})

        is_open = loppbadge.get("label") == "Öppet lopp"
        is_3horse = loppbadge.get("label") == "3-hästarslopp"

        if is_open:
            primary_race_type = "OPEN"
        elif is_compact:
            primary_race_type = "COMPACT"
        elif is_3horse:
            primary_race_type = "3HORSE"
        else:
            primary_race_type = "STANDARD"

        if primary_race_type == "OPEN":
            probability_badge = {
                "label": "Öppet lopp"
            }

        elif primary_race_type == "COMPACT":
            probability_badge = {
                "label": "Kompakt lopp"
            }

        elif primary_race_type == "3HORSE":
            probability_badge = {
                "label": "3-hästarslopp"
            }

        else:
            probability_badge = {
                "label": "Öppet lopp"
            }    

        rank1_horse = horses[0] if horses else {}

        leaf_id = rank1_horse.get(
            "hybrid_environment_leaf_id",
            rank1_horse.get(
                "rank1_environment_leaf_id"
            ),
        )

        spike_percent = rank1_horse.get(
            "hybrid_spike_percent"
        )

        environment_percent = rank1_horse.get(
            "hybrid_environment_percent"
        )

        available_percentages = [
            float(value)
            for value in [
                spike_percent,
                environment_percent,
            ]
            if value is not None
        ]

        hybrid_rank1_percent = (
            max(available_percentages)
            if available_percentages
            else None
        )

        probability_result = assign_rank_probabilities(
            horses=horses,
            leaf_id=leaf_id,
            hybrid_rank1_percent=hybrid_rank1_percent,
        )

        horses = probability_result["horses"]

        # Sortera tabellen efter nya optimerade rankingen (Vinst% / opt_rank)
        horses = sorted(
            horses,
            key=lambda h: (h.get("opt_rank", 999), -h.get("opt_win_pct", 0)),
        )

        race_data["horses"] = horses

        for idx, h in enumerate(horses, start=1):
            h["display_rank"] = idx

        rows = []

        for idx, h in enumerate(horses, start=1):
            rows.append({
                "Rank": idx,
                "Nr": h.get("number", 0),
                "Häst": format_horse_display_name(h.get("horse", "")),
                "Kusk namn": h.get("driver", ""),

                "Badges": "  ".join(
                    b for b in h.get("badges", [])
                    if "Top5" not in b
                    and "Topp 5" not in b
                    and "Topp5" not in b
                    and "TOP5" not in b
                    and "PREMIUM" not in str(b).upper()
                ),

                "Vinst%": f"{h.get('opt_win_pct', 0):.1f}%",
                "Tot": h.get("total_score", 0),
                "Ny Poäng": h.get("opt_score", 0),
                "AvgTid": h.get("avg_time", ""),
                "Form": h.get("form_score", 0),
                "SpikeScore": round(
                    h.get("spike_score", 0),
                    1
                ),

                "SP-rank": h.get(
                    "start_points_rank",
                    ""
                ),

                "EPS-rank": h.get(
                    "eps_rank",
                    ""
                ),

                "Speed": h.get("speed_score", 0),
                "Stallform": h.get("stallform_score", 0),
                "Senaste": h.get("latest_start_score", 0),
                "Spårpoäng": h.get("post_score", 0),
                "Kusk": h.get("driver_score", 0),
                "Kuskbyte": h.get("driver_change_score", 0),
                "Rek": h.get("record_score", 0),
                "Starter": h.get("starts_score", 0),
                "Seger%": h.get("win_score", 0),
                "Plats%": h.get("place_score", 0),
                "Spel%": h.get("spel_score", 0),
                "Pris": h.get("prize_money_score", 0),
                "Senaste pris": h.get("recent_prize_score", 0),
                "Klass": h.get("class_change_score", 0),
                "Odds": h.get("avg_odds_score", 0),
                "SnittOdds": h.get("avg_odds", ""),
                "Vagn": h.get("wagon_score", 0),
                "Skor": h.get("shoe_score", 0),
                "Inaktiv": h.get("inactivity_score", 0),
                "Manuell": h.get("custom_score", 0),
                "Tillägg": h.get("distance_addition_score", 0),
                "Dist+": h.get("dist_spec_score", 0),
                "Kön": h.get("gender_score", 0),
                "Galopp": h.get("gallop_score", 0),
                "Prissumma": h.get("prize_money", 0),
                "St": h.get("starts", 0),
                "V%": h.get("win_percent", 0),
                "P%": h.get("place_percent", 0),
                "Spelad %": h.get("percent", 0),
                "Vagn idag": h.get("equipment", "")
            })

        df = pd.DataFrame(rows)

        with race_data["placeholder"].container():

            # =================================================
            # ENVIRONMENT V2 - SLUTLIG LIVE-MILJÖ
            #
            # VIKTIGT:
            # Detta är ENDAST Environment V2-visningen.
            # Visningen hämtar samma FINAL Environment V2 som Hybrid D använder.
            # =================================================

            env_race = race_data.get(
                "race",
                {},
            )

            environment_v2 = env_race.get(
                "final_environment_v2",
                "UT",
            )

            environment_profile_v2 = env_race.get(
                "final_environment_profile_v2",
            )

            initial_environment_v2 = env_race.get(
                "initial_environment_v2",
                environment_v2,
            )

            initial_leaf_v2 = env_race.get(
                "initial_environment_leaf_v2",
            )

            final_leaf_v2 = env_race.get(
                "final_environment_leaf_v2",
            )

            _V4_ENV_STATS = {"Favoritrank": {"rank1_pct": 46.0, "top3_pct": 78.7, "top5_pct": 93.1, "rank6plus_pct": 6.9}, "Solid": {"rank1_pct": 33.3, "top3_pct": 70.7, "top5_pct": 86.4, "rank6plus_pct": 13.6}, "Neutral": {"rank1_pct": 30.2, "top3_pct": 59.0, "top5_pct": 74.4, "rank6plus_pct": 25.6}, "Öppet": {"rank1_pct": 27.5, "top3_pct": 60.1, "top5_pct": 76.1, "rank6plus_pct": 23.9}, "Kaos": {"rank1_pct": 15.9, "top3_pct": 50.4, "top5_pct": 68.1, "rank6plus_pct": 31.9}, "Extrem kaos": {"rank1_pct": 15.7, "top3_pct": 41.3, "top5_pct": 60.3, "rank6plus_pct": 39.7}}
            _disp_prof = dict(environment_profile_v2) if isinstance(environment_profile_v2, dict) else None
            if _disp_prof is not None and environment_v2 in _V4_ENV_STATS:
                _disp_prof.update(_V4_ENV_STATS[environment_v2])
            environment_text_v2 = environment_label(environment_v2, _disp_prof)

            # Detta är FINAL Environment V2 och är även input till Hybrid D.
            if environment_v2 == "Favoritrank":
                st.success(
                    environment_text_v2
                )

            elif environment_v2 == "Solid":
                st.success(
                    environment_text_v2
                )

            elif environment_v2 == "Neutral":
                st.info(
                    environment_text_v2
                )

            elif environment_v2 == "Öppet":
                st.warning(
                    environment_text_v2
                )

            elif environment_v2 == "Kaos":
                st.warning(
                    environment_text_v2
                )

            elif environment_v2 == "Extrem kaos":
                st.error(
                    environment_text_v2
                )

            else:
                if False: st.caption(
                    environment_text_v2
                )

            # Visa migration endast när själva miljön ändrats.
            if (
                initial_environment_v2
                != environment_v2
            ):
                if False: st.caption(
                    "Environment V2: "
                    f"{initial_environment_v2} "
                    f"→ {environment_v2} "
                    f"| leaf "
                    f"{initial_leaf_v2} "
                    f"→ {final_leaf_v2}"
                )


            
            st.dataframe(
                df,
                width="stretch",
                height=(len(df) + 1) * 35 + 3,
                hide_index=True,
                column_config={
                    "Rank": st.column_config.NumberColumn(
                        "Rank",
                        pinned=True
                    ),
                    "Nr": st.column_config.NumberColumn(
                        "Nr",
                        pinned=True
                    ),
                    "Häst": st.column_config.TextColumn(
                        "Häst",
                        pinned=True
                    ),
                    "Kusk namn": st.column_config.TextColumn(
                        "Kusk namn",
                        pinned=True
                    ),
                }
            )













