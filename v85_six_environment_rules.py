"""Six sequential V85 environment transfers, 2026-11-23.
Frozen V85 classifier is run first. This module does not alter ranking, initial
legacy environment, Skrall fallback or B26 A/B pool environments.
"""
from __future__ import annotations
import json
from pathlib import Path

PROFILES = json.loads((Path(__file__).with_name('v85_six_environment_profiles.json')).read_text(encoding='utf-8'))

def _num(value, default=0.0):
    try:
        n=float(value)
        return n if n == n else default
    except (ValueError, TypeError):
        return default

def transfer(original, leaf, market3, gap12):
    env=original
    # Deliberately sequential: later rules can act on earlier transfers.
    if env == 'Solid' and market3 < 35: env='Neutral'
    if env == 'Öppet' and market3 < 45: env='Kaos'
    if env == 'Neutral' and market3 < 35: env='Öppet'
    if env == 'Öppet' and gap12 >= 20: env='Neutral'
    if env == 'Extrem kaos' and leaf == 8 and gap12 < 8: env='Öppet'
    if env == 'Kaos' and market3 >= 50: env='Öppet'
    return env

def apply_six_environment_rules(race_data):
    race=race_data['race']
    order=sorted(race_data.get('horses', []),key=lambda h:_num(h.get('base_model_rank',h.get('_base_model_rank',999)),999))
    if not order: return None
    original=race.get('final_environment_v2','UT')
    leaf=race.get('final_environment_leaf_v2')
    # The original historical replay uses market share of MODEL-RANKED top 3.
    market3=sum(_num(h.get('percent')) for h in order[:3])
    gap12=_num(order[0].get('total_score'))-_num(order[1].get('total_score')) if len(order)>1 else 0.0
    new=transfer(original,leaf,market3,gap12)
    race['original_final_environment_v2']=original
    race['original_final_environment_profile_v2']=race.get('final_environment_profile_v2')
    race['six_environment_market3']=market3
    race['six_environment_gap12']=gap12
    race['six_environment_changed']=new != original
    race['six_environment_version']='six_sequential_20261123'
    race['final_environment_v2']=new
    race['final_environment_profile_v2']=PROFILES.get(new,race.get('final_environment_profile_v2'))
    for h in race_data.get('horses',[]):
        h['original_final_environment_v2']=h.get('final_environment_v2',original)
        h['original_final_environment_profile_v2']=h.get('final_environment_profile_v2')
        h['final_environment_v2']=new
        h['final_environment_profile_v2']=race['final_environment_profile_v2']
    return {'original':original,'new':new,'market3':market3,'gap12':gap12,'leaf':leaf}
