import os
import re
import json
import math
import subprocess
import sys
import threading
import time as _time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, time
from pathlib import Path
from typing import Optional, List, Dict, Any, Literal, Union
from fastapi import APIRouter, BackgroundTasks, File, Header, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, Field
import openpyxl

from app.database import DB_PATH, get_db_connection, db_session
from app.cache import (
    DEFAULT_PBP_STAGE,
    apply_versioned_etag,
    clear_all_data_caches,
    get_cached_advanced_players,
    get_cached_clutch_leaderboard,
    get_cached_player_card,
    get_data_version_hash,
    get_pbp_stage_json_path,
    load_pbp_stage_data,
    register_clear_callback,
    register_warmup_callback,
    set_cached_advanced_players,
    set_cached_clutch_leaderboard,
    set_cached_player_card,
)

router = APIRouter(prefix="/api", tags=["TPBL Analytics API"])

# 資料根目錄定位
BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = BACKEND_DIR.parent
DATA_DIR = PROJECT_ROOT / "data"

# =====================================================================
# 隊名與賽季別名模糊正規化對映表 (徹底包含「嵿」與「頂」)
# =====================================================================
TEAM_ALIASES_MAP = {
    "新竹御嵿攻城獅": ["新竹御嵿攻城獅", "新竹御頂攻城獅", "新竹攻城獅", "攻城獅"],
    "新竹御頂攻城獅": ["新竹御嵿攻城獅", "新竹御頂攻城獅", "新竹攻城獅", "攻城獅"],
    "新竹攻城獅": ["新竹御嵿攻城獅", "新竹御頂攻城獅", "新竹攻城獅", "攻城獅"],
    "福爾摩沙夢想家": ["福爾摩沙夢想家", "福爾摩沙台新夢想家", "夢想家"],
    "桃園台啤永豐雲豹": ["桃園台啤永豐雲豹", "台啤永豐雲豹", "桃園雲豹", "台啤雲豹", "雲豹"],
    "高雄全家海神": ["高雄全家海神", "全家海神", "高雄海神", "海神"],
    "新北中信特攻": ["新北中信特攻", "中信特攻", "新北特攻", "特攻"],
    "臺北台新戰神": ["臺北台新戰神", "台北台新戰神", "台北戰神", "臺北戰神", "台新戰神", "戰神"],
    "新北國王": ["新北國王", "國王"],
}

STAGE_FOLDER_MAP = {
    "2026-2027 例行賽": "season2026",
    "2026-2027 熱身賽": "preseason2026",
    "2025-2026 冠軍賽": "final20252026",
    "2025-2026 季後賽": "playoff2025",
    "2025-2026 季後挑戰賽": "playin2025",
    "2025-2026 例行賽": "season2025",
    "2024-2025 例行賽": "season2024",
}

OFFICIAL_ID_MAP = {
    "27550": "G09",
    "27551": "G10",
}


def normalize_team_name(raw_name: str) -> str:
    """統一回傳官方 7 隊之標準全名"""
    clean = str(raw_name).strip()
    for std_name, aliases in TEAM_ALIASES_MAP.items():
        if clean in aliases or any(alias in clean for alias in aliases):
            return std_name
    return clean


def get_team_search_keywords(raw_team_name: str) -> List[str]:
    """取得隊名的所有可能別名清單，確保 SQL 雙向皆能命中"""
    cleaned = raw_team_name.strip()
    for standard_name, aliases in TEAM_ALIASES_MAP.items():
        if cleaned in aliases or any(alias in cleaned for alias in aliases):
            return aliases
    short_fallback = cleaned[-3:] if len(cleaned) >= 3 else cleaned
    return [cleaned, short_fallback]


INVALID_TOKENS = {
    "", "—", "-", "–", "−", "none", "nan", "null", "n/a",
    "#n/a", "#div/0!", "#value!", "dnp", "na", "inf", "-inf", "+inf",
}


@contextmanager
def open_workbook(path: Path):
    """安全開啟 openpyxl Workbook 並確保於 finally 關閉句柄"""
    wb = openpyxl.load_workbook(path, data_only=True)
    try:
        yield wb
    finally:
        wb.close()


def _is_skip_player_row(p_name: str) -> bool:
    """精確判定總計列、空列與 DNP 佔位列，避免子字串 'nan' 誤殺正常球員姓氏"""
    s = str(p_name or "").strip()
    if not s or s.lower() in {"none", "nan", "dnp", "total", "null"}:
        return True
    return any(k in s for k in ("總計", "合計", "全隊", "平均", "球員名稱", "球員名"))


def parse_time_to_seconds(val, default_sec: int = 0) -> int:
    """穩健時間轉換器 (支援 timedelta, datetime, time, '1 day, 4:12:00', '15:30', NaN/Inf 防護)"""
    if val is None or isinstance(val, bool):
        return default_sec
    if isinstance(val, (int, float)):
        if not math.isfinite(val) or val < 0:
            return default_sec
        if 0 < val <= 60:
            return int(round(val * 60))
        return int(round(val))
    if isinstance(val, timedelta):
        return max(0, int(round(val.total_seconds())))
    if isinstance(val, datetime):
        if val.year in (1899, 1900):
            base = datetime(1899, 12, 30) if val.year == 1899 else datetime(1900, 1, 1)
            extra = 86400 if val.year == 1900 else 0
            return max(0, int(round((val - base).total_seconds())) + extra)
        return val.hour * 3600 + val.minute * 60 + val.second
    if isinstance(val, time):
        return val.hour * 3600 + val.minute * 60 + val.second

    s = str(val).strip()
    if s.lower() in INVALID_TOKENS or s in {"0", "00:00"}:
        return default_sec

    extra_days = 0
    day_match = re.match(r"^(-?\d+)\s*days?,?\s*(.+)$", s, re.IGNORECASE)
    if day_match:
        extra_days = int(day_match.group(1))
        if extra_days < 0:
            return default_sec
        s = day_match.group(2).strip()

    if ":" in s:
        parts = s.split(":")
        try:
            if len(parts) == 3:
                return max(0, extra_days * 86400 + int(float(parts[0])) * 3600 + int(float(parts[1])) * 60 + int(float(parts[2])))
            elif len(parts) == 2:
                return max(0, extra_days * 86400 + int(float(parts[0])) * 60 + int(float(parts[1])))
        except Exception:
            return default_sec

    try:
        f_val = float(s)
        if not math.isfinite(f_val) or f_val < 0:
            return default_sec
        if 0 < f_val <= 60:
            return int(round(f_val * 60))
        return int(round(f_val))
    except Exception:
        return default_sec


def clean_val_num(val, default: float = 0.0) -> float:
    if val is None or isinstance(val, bool):
        return default
    if isinstance(val, (int, float)):
        return float(val) if math.isfinite(val) else default
    if isinstance(val, (datetime, timedelta, time)):
        sec = parse_time_to_seconds(val)
        return round(sec / 60.0, 1)

    s = str(val).strip().replace("%", "").replace(",", "")
    s = s.replace("−", "-").replace("–", "-")
    if s.lower() in INVALID_TOKENS:
        return default
    if s.startswith("(") and s.endswith(")"):
        s = "-" + s[1:-1].strip()
    try:
        f_val = float(s)
        return f_val if math.isfinite(f_val) else default
    except Exception:
        if ":" in s or "day" in s.lower():
            sec = parse_time_to_seconds(s)
            return round(sec / 60.0, 1)
        return default


def normalize_pct(val: Any, default: float = 0.0, scale_to_100: bool = True) -> float:
    """統一百分比量綱：支援小數 (0.548) 與百分比 (54.8)，並濾除 NaN/Inf"""
    num = clean_val_num(val, default)
    if not math.isfinite(num):
        return default
    if scale_to_100:
        return round(num * 100.0 if (0.0 < num <= 1.0) else num, 1)
    return round(num / 100.0 if num > 1.5 else num, 3)


# =====================================================================
# 象限判定核心：自動相容小數 (0.548) 與百分比 (54.8)
# =====================================================================
def get_quadrant(usg_pct: float, ts_pct: float):
    real_ts = normalize_pct(ts_pct, 0.0, scale_to_100=True)
    real_usg = normalize_pct(usg_pct, 0.0, scale_to_100=True)

    if real_usg >= 20.0 and real_ts >= 52.0:
        return "Q1", "第一象限：高球權・高效率 (核心進攻支柱)"
    elif real_usg < 20.0 and real_ts >= 52.0:
        return "Q2", "第二象限：低球權・高效率 (高效終結與奇兵)"
    elif real_usg < 20.0 and real_ts < 52.0:
        return "Q3", "第三象限：低球權・低效率 (體系角色調整中)"
    else:
        return "Q4", "第四象限：高球權・低效率 (持球負擔重/待增溫)"


def _find_team_excel_file(season_folder: str, team_name: str) -> Optional[Path]:
    target_dir = DATA_DIR / season_folder
    if not target_dir.exists():
        target_dir = BACKEND_DIR / "data" / season_folder
    if not target_dir.exists():
        return None

    std_team = normalize_team_name(team_name)
    core_kw = std_team.replace("新竹御嵿", "").replace("新竹御頂", "").replace("高雄全家", "").replace("新北中信", "").replace("臺北台新", "").replace("桃園台啤永豐", "").replace("福爾摩沙", "").replace("新北", "")

    for f in target_dir.glob("*.xlsx"):
        if f.name.startswith("~$"):
            continue
        if core_kw in f.name and "summary" not in f.name.lower() and "總表" not in f.name:
            return f
    return None


def _get_pbp_lineup_json_path(stage: str = DEFAULT_PBP_STAGE) -> Optional[Path]:
    return get_pbp_stage_json_path(stage)


def _load_pbp_lineup_json(stage: str = DEFAULT_PBP_STAGE) -> dict:
    return load_pbp_stage_data(stage)


def _get_pbp_stage_block(pbp_data: dict, stage: str) -> dict:
    if not isinstance(pbp_data, dict):
        return {}
    stages_map = pbp_data.get("stages")
    if isinstance(stages_map, dict) and stage in stages_map and isinstance(stages_map[stage], dict):
        return stages_map[stage]
    root_stage = (pbp_data.get("meta") or {}).get("stage") or DEFAULT_PBP_STAGE
    if stage == root_stage or "games" in pbp_data or "teams" in pbp_data:
        return pbp_data
    return {}


def _find_pbp_game(stage: str, game_id: str, game_code: str, away_team: str, home_team: str) -> Optional[dict]:
    stage_block = load_pbp_stage_data(stage)
    games_map = stage_block.get("games", {})
    if str(game_id) in games_map:
        return games_map[str(game_id)]
    for g in games_map.values():
        if (
            str(g.get("game_id", "")).upper() == game_code.upper()
            and normalize_team_name(g.get("away_team", "")) == away_team
            and normalize_team_name(g.get("home_team", "")) == home_team
        ):
            return g
    return None


def _resolve_raw_stats_schedule_id(
    game_id: str,
    home_team: str = "",
    away_team: str = "",
    schedule_id: Optional[int] = None,
    stage: str = DEFAULT_PBP_STAGE,
) -> Optional[str]:
    """精準解析該場次對應的官網 schedule_id（避免誤抓賽季年份 '2026' 或同對戰組合的早期場次）"""
    if schedule_id:
        return str(schedule_id)

    raw_str = str(game_id or "").strip()
    if raw_str.isdigit() and len(raw_str) >= 5:
        return raw_str

    gcode_match = re.search(r"(G\d+)", raw_str, re.IGNORECASE)
    game_code = gcode_match.group(1).upper() if gcode_match else ""

    if game_code:
        # 1. 優先從對應賽季的分季 PBP JSON 精準比對 game_id (Gxx)
        pbp_data = load_pbp_stage_data(stage)
        for sid_key, g_entry in (pbp_data.get("games") or {}).items():
            if str(g_entry.get("game_id", "")).upper() == game_code:
                return str(g_entry.get("schedule_id") or sid_key)

        # 2. 次之從 upcoming_schedule.json 精準比對 game_id (Gxx)
        for cand in (
            DATA_DIR / "season2026" / "upcoming_schedule.json",
            BACKEND_DIR / "data" / "season2026" / "upcoming_schedule.json",
        ):
            if cand.exists():
                try:
                    for item in json.loads(cand.read_text(encoding="utf-8")):
                        if str(item.get("game_id", "")).upper() == game_code and item.get("official_id"):
                            return str(item["official_id"])
                except Exception:
                    pass

        # 3. 對照 OFFICIAL_ID_MAP
        for off_id, g_val in OFFICIAL_ID_MAP.items():
            if g_val == game_code:
                return str(off_id)

    return None


def _is_starter_flag(p_dict: dict) -> bool:
    """相容多種官方與外部 JSON 的先發標記欄位名稱"""
    for key in ("is_starter", "is_starting", "starter", "starting"):
        val = p_dict.get(key)
        if val is True or val == 1 or (isinstance(val, str) and val.strip().lower() in ("1", "true", "yes")):
            return True
    return False


def _extract_starters_from_broadcasts(bcast_path: Path, home_team: str, away_team: str) -> dict:
    """備援：從 game_{sid}_broadcasts.json 第一節開賽最初在場 5 人推斷先發名單"""
    home_starters, away_starters = set(), set()
    if not bcast_path.exists():
        return {"home_starters": home_starters, "away_starters": away_starters}
    try:
        bdata = json.loads(bcast_path.read_text(encoding="utf-8"))
        rounds = bdata.get("rounds") or []
        if not rounds:
            return {"home_starters": home_starters, "away_starters": away_starters}
        q1_events = rounds[0].get("events") or []
        home_kw = get_team_search_keywords(home_team) if home_team else []
        away_kw = get_team_search_keywords(away_team) if away_team else []
        for ev in q1_events:
            ev_type = str(ev.get("event_type") or ev.get("action") or "")
            if ev_type != "Rotation":
                # 一旦進入正式比賽事件且雙方都已有先發，停止掃描
                if len(home_starters) >= 5 and len(away_starters) >= 5:
                    break
                continue
            t_name = normalize_team_name((ev.get("team") or {}).get("name", ""))
            p_name = str((ev.get("player") or {}).get("name") or "").split(" ")[0].split("(")[0].strip()
            if not p_name:
                continue
            if home_team and any(k in t_name or t_name in k for k in home_kw):
                if len(home_starters) < 5:
                    home_starters.add(p_name)
            elif away_team and any(k in t_name or t_name in k for k in away_kw):
                if len(away_starters) < 5:
                    away_starters.add(p_name)
    except Exception:
        pass
    return {"home_starters": home_starters, "away_starters": away_starters}


def _get_official_starting_players(
    game_id: str,
    home_team: str = "",
    away_team: str = "",
    schedule_id: Optional[int] = None,
) -> dict:
    """從 raw_game_stats/game_{sid}_stats.json 讀取官方先發 (is_starting)，若缺少則從 broadcasts.json Q1 反推"""
    raw_dirs = [
        BACKEND_DIR / "data" / "raw_game_stats",
        PROJECT_ROOT / "data" / "raw_game_stats",
        DATA_DIR / "raw_game_stats",
    ]
    raw_dir = next((d for d in raw_dirs if d.exists()), None)
    if not raw_dir:
        return {"home_starters": set(), "away_starters": set()}

    resolved_sid = _resolve_raw_stats_schedule_id(game_id, home_team, away_team, schedule_id=schedule_id)
    candidates = []
    if resolved_sid:
        cand = raw_dir / f"game_{resolved_sid}_stats.json"
        if cand.exists():
            candidates.append(cand)

    if not candidates and home_team and away_team:
        # 最後備援：僅在無法解析 schedule_id 時比對主客隊（優先完全同向）
        fallback_swap = None
        for f in sorted(raw_dir.glob("game_*_stats.json"), reverse=True):
            try:
                with open(f, "r", encoding="utf-8") as fp:
                    d = json.load(fp)
                    h_name = normalize_team_name(d.get("home_team", {}).get("name", ""))
                    a_name = normalize_team_name(d.get("away_team", {}).get("name", ""))
                    if h_name == home_team and a_name == away_team:
                        candidates.append(f)
                        break
                    if fallback_swap is None and h_name == away_team and a_name == home_team:
                        fallback_swap = f
            except Exception:
                continue
        if not candidates and fallback_swap is not None:
            candidates.append(fallback_swap)

    home_starters = set()
    away_starters = set()

    if candidates:
        stats_path = candidates[0]
        try:
            with open(stats_path, "r", encoding="utf-8") as fp:
                data = json.load(fp)

            json_home = normalize_team_name(data.get("home_team", {}).get("name", ""))
            json_away = normalize_team_name(data.get("away_team", {}).get("name", ""))
            swapped = bool(home_team and away_team and json_home == away_team and json_away == home_team)

            def _extract_side(side_obj: dict) -> set:
                out = set()
                players_obj = side_obj.get("players") or {}
                items = players_obj.get("total", {}).values() if isinstance(players_obj, dict) else players_obj
                for p in items:
                    if isinstance(p, dict) and _is_starter_flag(p):
                        p_name = str(p.get("name") or (p.get("player") or {}).get("name") or "").split(" ")[0].split("(")[0].strip()
                        if p_name:
                            out.add(p_name)
                return out

            raw_h_starters = _extract_side(data.get("home_team", {}))
            raw_a_starters = _extract_side(data.get("away_team", {}))
            if swapped:
                home_starters, away_starters = raw_a_starters, raw_h_starters
            else:
                home_starters, away_starters = raw_h_starters, raw_a_starters
        except Exception as e:
            print(f"讀取官方先發名單失敗 ({stats_path.name}): {e}")

    # 若 stats.json 缺少 is_starting（不滿 5 人），從對應 broadcasts.json 開賽 Q1 Rotation 反推
    if (len(home_starters) < 5 or len(away_starters) < 5) and resolved_sid:
        bcast_path = raw_dir / f"game_{resolved_sid}_broadcasts.json"
        fb = _extract_starters_from_broadcasts(bcast_path, home_team, away_team)
        if len(home_starters) < 5 and fb["home_starters"]:
            home_starters = fb["home_starters"]
        if len(away_starters) < 5 and fb["away_starters"]:
            away_starters = fb["away_starters"]

    return {"home_starters": home_starters, "away_starters": away_starters}


def _parse_real_excel_game(excel_path: Path, game_code: str):
    if not excel_path or not excel_path.exists():
        return [], [], [], []

    try:
        with open_workbook(excel_path) as wb:
            target_ws = None
            alias_codes = [game_code.upper()]
            for off_id, g_alias in OFFICIAL_ID_MAP.items():
                if g_alias == game_code.upper():
                    alias_codes.append(off_id)

            for sname in wb.sheetnames:
                if any(code in sname.upper() for code in alias_codes):
                    target_ws = wb[sname]
                    break

            if not target_ws:
                return [], [], [], []

            h_row = None
            for r in range(1, 8):
                c2 = str(target_ws.cell(row=r, column=2).value or "").strip()
                if c2 in ["球員名", "球員"]:
                    h_row = r
                    break

            players_box = []
            g_rtg_cols = _find_rtg_cols(target_ws, h_row) if h_row else {}
            if h_row:
                for r in range(h_row + 1, (target_ws.max_row or h_row) + 1):
                    p_name = str(target_ws.cell(row=r, column=2).value or "").strip()
                    if _is_skip_player_row(p_name):
                        continue
                    clean_name = p_name.split(" ")[0].split("(")[0].strip()
                    raw_time = target_ws.cell(row=r, column=7).value
                    sec = parse_time_to_seconds(raw_time, default_sec=0)
                    if sec <= 0:
                        continue

                    pts = int(round(clean_val_num(target_ws.cell(row=r, column=8).value, 0)))
                    fgm = int(round(clean_val_num(target_ws.cell(row=r, column=9).value, 0)))
                    fga = int(round(clean_val_num(target_ws.cell(row=r, column=10).value, 0)))
                    p3m = int(round(clean_val_num(target_ws.cell(row=r, column=15).value, 0)))
                    p3a = int(round(clean_val_num(target_ws.cell(row=r, column=16).value, 0)))
                    ftm = int(round(clean_val_num(target_ws.cell(row=r, column=18).value, 0)))
                    fta = int(round(clean_val_num(target_ws.cell(row=r, column=19).value, 0)))
                    orb = int(round(clean_val_num(target_ws.cell(row=r, column=21).value, 0)))
                    drb = int(round(clean_val_num(target_ws.cell(row=r, column=22).value, 0)))
                    reb = int(round(clean_val_num(target_ws.cell(row=r, column=23).value, 0)))
                    ast = int(round(clean_val_num(target_ws.cell(row=r, column=24).value, 0)))
                    stl = int(round(clean_val_num(target_ws.cell(row=r, column=25).value, 0)))
                    blk = int(round(clean_val_num(target_ws.cell(row=r, column=26).value, 0)))
                    tov = int(round(clean_val_num(target_ws.cell(row=r, column=27).value, 0)))
                    pf = int(round(clean_val_num(target_ws.cell(row=r, column=28).value, 0)))
                    pm = round(clean_val_num(target_ws.cell(row=r, column=30).value, 0.0), 1)

                    efg_val = normalize_pct(target_ws.cell(row=r, column=31).value, 0.0, scale_to_100=True)
                    ts_val = normalize_pct(target_ws.cell(row=r, column=32).value, 0.0, scale_to_100=True)
                    reb_contrib = (0.7 * orb + 0.3 * drb) if (orb > 0 or drb > 0 or reb == 0) else (0.4 * reb)
                    gmsc_val = round(
                        pts + 0.4 * fgm - 0.7 * fga - 0.4 * max(0, fta - ftm)
                        + reb_contrib + stl + 0.7 * ast + 0.7 * blk - 0.4 * pf - tov,
                        1,
                    )

                    p_ortg, p_drtg, p_netrtg = _read_excel_rtg(target_ws, r, g_rtg_cols)
                    minutes_formatted = f"{sec // 60:02d}:{sec % 60:02d}"

                    players_box.append({
                        "jersey_number": str(target_ws.cell(row=r, column=1).value or "").replace(".0", ""),
                        "player_name": clean_name,
                        "position": str(target_ws.cell(row=r, column=4).value or ""),
                        "identity": str(target_ws.cell(row=r, column=3).value or "本土"),
                        "minutes": minutes_formatted,
                        "seconds": sec,
                        "pts": pts,
                        "fgm": fgm,
                        "fga": fga,
                        "fg_pct": normalize_pct(target_ws.cell(row=r, column=11).value, 0.0, scale_to_100=True),
                        "tpm": p3m,
                        "tpa": p3a,
                        "tp_pct": normalize_pct(target_ws.cell(row=r, column=17).value, 0.0, scale_to_100=True),
                        "ftm": ftm,
                        "fta": fta,
                        "ft_pct": normalize_pct(target_ws.cell(row=r, column=20).value, 0.0, scale_to_100=True),
                        "orb": orb,
                        "drb": drb,
                        "reb": reb,
                        "ast": ast,
                        "stl": stl,
                        "blk": blk,
                        "tov": tov,
                        "pf": pf,
                        "plus_minus": pm,
                        "efg_pct": efg_val,
                        "ts_pct": ts_val,
                        "usg_pct": 20.0,
                        "gmsc": gmsc_val,
                        "ortg": p_ortg,
                        "drtg": p_drtg,
                        "netrtg": p_netrtg,
                    })

            on_off_players = []
            for r in range(5, 25):
                name = str(target_ws.cell(row=r, column=37).value or "").strip()
                raw_t = target_ws.cell(row=r, column=38).value
                if not name or name.lower() in ["none", "nan"] or name == "球員名":
                    continue

                sec_on = parse_time_to_seconds(raw_t, default_sec=0)
                minutes_formatted = f"{sec_on // 60:02d}:{sec_on % 60:02d}"

                on_off_players.append({
                    "player_name": name,
                    "minutes_on": minutes_formatted,
                    "seconds_on": sec_on,
                    "on_ortg": clean_val_num(target_ws.cell(row=r, column=39).value, 0.0),
                    "on_drtg": clean_val_num(target_ws.cell(row=r, column=40).value, 0.0),
                    "on_netrtg": clean_val_num(target_ws.cell(row=r, column=41).value, 0.0),
                    "off_netrtg": clean_val_num(target_ws.cell(row=r, column=42).value, 0.0),
                    "diff_netrtg": clean_val_num(target_ws.cell(row=r, column=43).value, 0.0),
                })

            real_lineups = []
            real_pairs = []

            lineup_title_row, lineup_col = None, None
            for r in range(1, 45):
                for c in range(1, 60):
                    val = str(target_ws.cell(row=r, column=c).value or "").strip()
                    if "單場最佳陣容與搭檔效益" in val or "陣容組合 / 搭檔" in val or "陣容組合/搭檔" in val:
                        lineup_title_row, lineup_col = r, c
                        break
                if lineup_title_row is not None:
                    break

            if lineup_title_row is not None and lineup_col is not None:
                curr_section = "lineups"
                for r in range(lineup_title_row + 1, lineup_title_row + 25):
                    val_col1 = str(target_ws.cell(row=r, column=lineup_col).value or "").strip()
                    if not val_col1 or val_col1.lower() in ["none", "nan"]:
                        continue
                    if "陣容組合" in val_col1:
                        continue
                    if "核心搭檔" in val_col1 or "Key Pairs" in val_col1:
                        curr_section = "pairs"
                        continue

                    raw_time = target_ws.cell(row=r, column=lineup_col + 1).value
                    sec = parse_time_to_seconds(raw_time, default_sec=0)
                    mins_str = f"{sec // 60:02d}:{sec % 60:02d}"

                    pm = int(round(clean_val_num(target_ws.cell(row=r, column=lineup_col + 2).value, 0)))
                    ortg = clean_val_num(target_ws.cell(row=r, column=lineup_col + 3).value, 0.0)
                    drtg = clean_val_num(target_ws.cell(row=r, column=lineup_col + 4).value, 0.0)
                    netrtg = clean_val_num(target_ws.cell(row=r, column=lineup_col + 5).value, 0.0)

                    display_name = val_col1.replace("-", " / ") if curr_section == "lineups" else val_col1

                    item = {
                        "id": r,
                        "lineup_name": display_name,
                        "minutes": mins_str,
                        "plus_minus": pm,
                        "ortg": ortg,
                        "drtg": drtg,
                        "netrtg": netrtg,
                        "lineup_ortg": ortg,
                        "lineup_drtg": drtg,
                        "lineup_netrtg": netrtg,
                    }

                    if curr_section == "lineups":
                        real_lineups.append(item)
                    else:
                        real_pairs.append(item)

            return players_box, on_off_players, real_lineups, real_pairs
    except Exception:
        return [], [], [], []


def normalize_lineup_time(val: Any) -> tuple[str, int]:
    """統一正規化陣容/搭檔累計時間，回傳 (MM:SS 字串, 總秒數)。
    - 純數字 (int/float 或無冒號純數字字串)：視為總秒數，換算為 MM:SS。
    - 含冒號字串 (如 '15:30' 或 '00:15:30')：解析分與秒，去除前導 '00:'。
    - Python time / timedelta / datetime：還原 Excel 誤將 MM:SS 存為 HH:MM:00 的情況並換算為 MM:SS。
    """
    if val is None or isinstance(val, bool):
        return "00:00", 0

    if isinstance(val, (int, float)):
        if not math.isfinite(val) or val < 0:
            return "00:00", 0
        sec = int(round(val))
        return f"{sec // 60:02d}:{sec % 60:02d}", sec

    if isinstance(val, (timedelta, time, datetime)):
        if isinstance(val, timedelta):
            excel_sec = max(0, int(round(val.total_seconds())))
        elif isinstance(val, datetime):
            if val.year in (1899, 1900):
                base = datetime(1899, 12, 30) if val.year == 1899 else datetime(1900, 1, 1)
                extra = 86400 if val.year == 1900 else 0
                excel_sec = max(0, int(round((val - base).total_seconds())) + extra)
            else:
                excel_sec = val.hour * 3600 + val.minute * 60 + val.second
        else:
            excel_sec = val.hour * 3600 + val.minute * 60 + val.second
        h = excel_sec // 3600
        m = (excel_sec % 3600) // 60
        s = excel_sec % 60
        sec = (m * 60 + s) if (h == 0 and s > 0) else (h * 60 + m)
        return f"{sec // 60:02d}:{sec % 60:02d}", sec

    s = str(val).strip()
    if not s or s.lower() in INVALID_TOKENS:
        return "00:00", 0

    if ":" in s:
        parts = s.split(":")
        try:
            if len(parts) == 3:
                p0, p1, p2 = int(float(parts[0])), int(float(parts[1])), int(float(parts[2]))
                if p0 == 0:
                    sec = max(0, p1 * 60 + p2)
                elif p2 == 0:
                    sec = max(0, p0 * 60 + p1)
                else:
                    sec = max(0, p0 * 3600 + p1 * 60 + p2)
                return f"{sec // 60:02d}:{sec % 60:02d}", sec
            if len(parts) == 2:
                sec = max(0, int(float(parts[0])) * 60 + int(float(parts[1])))
                return f"{sec // 60:02d}:{sec % 60:02d}", sec
        except Exception:
            return "00:00", 0

    try:
        f_val = float(s)
        if not math.isfinite(f_val) or f_val < 0:
            return "00:00", 0
        sec = int(round(f_val))
        return f"{sec // 60:02d}:{sec % 60:02d}", sec
    except Exception:
        return "00:00", 0


def _parse_season_pbp_from_excel(excel_path: Path):
    if not excel_path or not excel_path.exists():
        return [], []

    try:
        with open_workbook(excel_path) as wb:
            if "平均數據" not in wb.sheetnames:
                return [], []

            ws = wb["平均數據"]
            five_man_lineups = []
            foreign_duos = []

            col_5m = None
            row_5m = None
            for r in range(1, 10):
                for c in range(35, 60):
                    val = str(ws.cell(row=r, column=c).value or "")
                    if "最佳五人" in val or "五人陣容" in val:
                        row_5m, col_5m = r, c
                        break
                if row_5m:
                    break

            if row_5m and col_5m:
                start_r = row_5m + 2 if "陣容" in str(ws.cell(row=row_5m + 1, column=col_5m).value or "") else row_5m + 1
                for r in range(start_r, start_r + 15):
                    name_val = str(ws.cell(row=r, column=col_5m).value or "").strip()
                    if not name_val or name_val.lower() in ["none", "nan"] or name_val == "五人陣容組合":
                        continue

                    raw_time = ws.cell(row=r, column=col_5m + 1).value
                    mins_str, sec = normalize_lineup_time(raw_time)

                    pm = int(round(clean_val_num(ws.cell(row=r, column=col_5m + 2).value, 0)))
                    ortg = clean_val_num(ws.cell(row=r, column=col_5m + 3).value, 0.0)
                    drtg = clean_val_num(ws.cell(row=r, column=col_5m + 4).value, 0.0)
                    netrtg = clean_val_num(ws.cell(row=r, column=col_5m + 5).value, 0.0)

                    display_name = name_val.replace("-", " / ")

                    five_man_lineups.append({
                        "lineup_name": display_name,
                        "name": display_name,
                        "total_time": mins_str,
                        "minutes": mins_str,
                        "total_seconds": sec,
                        "plus_minus": pm,
                        "pm": pm,
                        "ortg": ortg,
                        "drtg": drtg,
                        "netrtg": netrtg,
                        "lineup_ortg": ortg,
                        "lineup_drtg": drtg,
                        "lineup_netrtg": netrtg,
                    })

            col_duo = None
            row_duo = None
            for r in range(1, 10):
                for c in range(45, 65):
                    val = str(ws.cell(row=r, column=c).value or "")
                    if "雙洋將" in val:
                        row_duo, col_duo = r, c
                        break
                if row_duo:
                    break

            if row_duo and col_duo:
                start_r = row_duo + 2 if "搭檔" in str(ws.cell(row=row_duo + 1, column=col_duo).value or "") else row_duo + 1
                for r in range(start_r, start_r + 15):
                    name_val = str(ws.cell(row=r, column=col_duo).value or "").strip()
                    if not name_val or name_val.lower() in ["none", "nan"] or name_val == "洋將搭檔組合":
                        continue

                    raw_time = ws.cell(row=r, column=col_duo + 1).value
                    mins_str, sec = normalize_lineup_time(raw_time)

                    pm = int(round(clean_val_num(ws.cell(row=r, column=col_duo + 2).value, 0)))
                    ortg = clean_val_num(ws.cell(row=r, column=col_duo + 3).value, 0.0)
                    drtg = clean_val_num(ws.cell(row=r, column=col_duo + 4).value, 0.0)
                    netrtg = clean_val_num(ws.cell(row=r, column=col_duo + 5).value, 0.0)
                    advice = str(ws.cell(row=r, column=col_duo + 6).value or "").strip()
                    if advice.lower() in ["none", "nan"]:
                        advice = ""

                    foreign_duos.append({
                        "duo_name": name_val,
                        "name": name_val,
                        "total_time": mins_str,
                        "minutes": mins_str,
                        "total_seconds": sec,
                        "plus_minus": pm,
                        "pm": pm,
                        "ortg": ortg,
                        "drtg": drtg,
                        "netrtg": netrtg,
                        "lineup_ortg": ortg,
                        "lineup_drtg": drtg,
                        "lineup_netrtg": netrtg,
                        "features_and_advice": advice,
                    })

            return five_man_lineups, foreign_duos
    except Exception:
        return [], []


def _onoff_time_str(val) -> str:
    """Excel 將 mm:ss 文字誤存為 h:m:s 時間時，還原為 mm:ss；字串原樣保留。"""
    if val is None:
        return ""
    if isinstance(val, (timedelta, time, datetime)):
        if isinstance(val, timedelta):
            sec = int(val.total_seconds())
        elif isinstance(val, datetime):
            sec = (val - datetime(1899, 12, 30)).days * 86400 + val.hour * 3600 + val.minute * 60 + val.second
        else:
            sec = val.hour * 3600 + val.minute * 60 + val.second
        sec = max(0, sec)
        return f"{sec // 3600}:{(sec % 3600) // 60:02d}"
    return str(val).strip()


def _find_rtg_cols(ws, h_row: int) -> Dict[str, Optional[int]]:
    """於表頭列 (球員個人區，1~36 欄) 尋找 ORtg / DRtg / NetRtg 欄位；找不到則為 None。"""
    cols: Dict[str, Optional[int]] = {"ortg": None, "drtg": None, "netrtg": None}
    for c in range(1, 37):
        h = str(ws.cell(row=h_row, column=c).value or "").strip().lower().replace(" ", "").replace("_", "")
        if h in ("ortg", "進攻效率") and cols["ortg"] is None:
            cols["ortg"] = c
        elif h in ("drtg", "防守效率") and cols["drtg"] is None:
            cols["drtg"] = c
        elif h in ("netrtg", "淨效率", "netrating") and cols["netrtg"] is None:
            cols["netrtg"] = c
    return cols


def _read_excel_rtg(ws, r: int, cols: Dict[str, Optional[int]]):
    """忠實讀取 Excel 個人 ORtg/DRtg/NetRtg；欄位或儲存格缺失時回傳 None，絕不估算。"""
    def _one(col):
        if not col:
            return None
        v = ws.cell(row=r, column=col).value
        if v is None or str(v).strip() in ("", "-"):
            return None
        return round(clean_val_num(v, 0.0), 1)
    o, d, n = _one(cols.get("ortg")), _one(cols.get("drtg")), _one(cols.get("netrtg"))
    if n is None and o is not None and d is not None:
        n = round(o - d, 1)
    return o, d, n


def _parse_season_onoff_from_excel(excel_path: Path):
    """原汁原味讀取【賽季累積主力 On/Off 總榜】(平均數據 工作表，球員名 ~ 賽季淨影響力(Diff))。"""
    if not excel_path or not excel_path.exists():
        return []
    try:
        with open_workbook(excel_path) as wb:
            if "平均數據" not in wb.sheetnames:
                return []
            ws = wb["平均數據"]
            h_row = h_col = None
            for r in range(1, 12):
                for c in range(30, 60):
                    if str(ws.cell(row=r, column=c).value or "").strip() == "累計在場時間":
                        h_row, h_col = r, c - 1
                        break
                if h_row:
                    break
            if not h_row:
                return []
            rows = []
            for r in range(h_row + 1, (ws.max_row or h_row) + 1):
                name = str(ws.cell(row=r, column=h_col).value or "").strip()
                if not name or name.lower() in ("none", "nan"):
                    continue
                on_net_raw = ws.cell(row=r, column=h_col + 4).value
                off_net_raw = ws.cell(row=r, column=h_col + 5).value
                diff_raw = ws.cell(row=r, column=h_col + 6).value
                if on_net_raw is None and off_net_raw is None and diff_raw is None:
                    continue
                on_net = clean_val_num(on_net_raw, 0.0)
                off_net = clean_val_num(off_net_raw, 0.0)
                diff = clean_val_num(diff_raw, round(on_net - off_net, 1)) if diff_raw is not None else round(on_net - off_net, 1)
                tt = ws.cell(row=h_row + (r - h_row), column=h_col + 1).value
                rows.append({
                    "player_name": name,
                    "total_time": _onoff_time_str(tt),
                    "on_ortg": clean_val_num(ws.cell(row=r, column=h_col + 2).value, 0.0),
                    "on_drtg": clean_val_num(ws.cell(row=r, column=h_col + 3).value, 0.0),
                    "on_netrtg": on_net,
                    "off_netrtg": off_net,
                    "diff_netrtg": diff,
                })
            rows.sort(key=lambda x: -x["diff_netrtg"])
            return rows
    except Exception:
        return []


# =====================================================================
# 1. 賽季階段清單
# =====================================================================
@router.get("/stages", summary="取得所有可用賽季階段清單")
def get_stages():
    with db_session() as conn:
        cur = conn.cursor()
        cur.execute("""
            SELECT DISTINCT season_stage FROM team_summary
            WHERE season_stage IS NOT NULL AND season_stage != ''
        """)
        raw_db_stages = [row["season_stage"] for row in cur.fetchall()]

        cur.execute("""
            SELECT stage, MAX(date) AS max_date, COUNT(*) AS game_count
            FROM games
            WHERE date IS NOT NULL AND date != ''
            GROUP BY stage
        """)
        stage_meta = {
            (row["stage"] or "").replace("季前熱身賽", "熱身賽"): {
                "max_date": row["max_date"],
                "game_count": row["game_count"],
            }
            for row in cur.fetchall()
        }

        cur.execute("SELECT MAX(date) AS global_max_date FROM games WHERE date IS NOT NULL AND date != ''")
        global_row = cur.fetchone()
        global_max_date = global_row["global_max_date"] if global_row and global_row["global_max_date"] else ""

    normalized_db = {s.replace("季前熱身賽", "熱身賽") for s in raw_db_stages}
    ordered_master_list = [
        "2026-2027 例行賽",
        "2026-2027 熱身賽",
        "2025-2026 冠軍賽",
        "2025-2026 季後賽",
        "2025-2026 季後挑戰賽",
        "2025-2026 例行賽",
        "2024-2025 冠軍賽",
        "2024-2025 例行賽",
    ]

    final_stages = [s for s in ordered_master_list if s in normalized_db]
    for s in normalized_db:
        if s not in final_stages:
            final_stages.append(s)

    default_stage = "2026-2027 例行賽" if "2026-2027 例行賽" in final_stages else (final_stages[0] if final_stages else "")

    return [
        {
            "id": s,
            "name": s,
            "is_default": (s == default_stage),
            "year": s.split(" ")[0] if " " in s else "2026-2027",
            "last_updated": stage_meta.get(s, {}).get("max_date") or global_max_date,
            "global_last_updated": global_max_date,
            "game_count": stage_meta.get(s, {}).get("game_count", 0),
        }
        for s in final_stages
    ]


# =====================================================================
# 2. 團隊四大要素與評級
# =====================================================================
@router.get("/teams/summary", summary="取得指定賽季階段 7 隊四要素戰力榜")
def get_team_summary(stage: str = Query("2026-2027 例行賽", description="賽季階段名稱")):
    from app.services.style_matchup import get_stage_team_style_metrics

    with db_session() as conn:
        cur = conn.cursor()
        cur.execute("""
            SELECT team_name, games_played, record, pace, ortg, drtg, net_rtg,
                   efg_pct, three_par, tov_pct, orb_pct, ftr,
                   high_usg_core, high_eff_finisher, system_notes
            FROM team_summary
            WHERE season_stage = ?
              AND team_name NOT LIKE '【%'
              AND team_name != '球隊名稱'
              AND team_name != 'nan'
            ORDER BY net_rtg DESC, ortg DESC
        """, (stage,))
        rows = cur.fetchall()
        style_data = get_stage_team_style_metrics(conn, stage)

    style_teams = style_data.get("teams", {})
    league_avg = style_data.get("league_avg", {})

    teams = []
    for idx, r in enumerate(rows):
        t_name = r["team_name"]
        t_style = style_teams.get(t_name, {})
        teams.append({
            "team_name": t_name,
            "games_played": int(r["games_played"] or 0),
            "record": r["record"] or "0勝-0敗",
            "total_time": 0,
            "pts": 0,
            "fga": 0,
            "fg_pct": 0.0,
            "three_par": normalize_pct(r["three_par"], 0.0, scale_to_100=True),
            "efg_pct": normalize_pct(r["efg_pct"], 0.0, scale_to_100=True),
            "possessions": 0,
            "pace": round(clean_val_num(r["pace"], 0.0), 1),
            "ortg": round(clean_val_num(r["ortg"], 0.0), 1),
            "drtg": round(clean_val_num(r["drtg"], 0.0), 1),
            "net_rtg": round(clean_val_num(r["net_rtg"], 0.0), 1),
            "tov_pct": normalize_pct(r["tov_pct"], 0.0, scale_to_100=True),
            "orb_pct": normalize_pct(r["orb_pct"], 0.0, scale_to_100=True),
            "ftr": normalize_pct(r["ftr"], 0.0, scale_to_100=True),
            "opp_3pt_pct": t_style.get("opp_3pt_pct", league_avg.get("opp_3pt_pct", 34.0)),
            "dreb_pct": t_style.get("dreb_pct", league_avg.get("dreb_pct", 70.0)),
            "league_avg_opp_3pt_pct": league_avg.get("opp_3pt_pct", 34.0),
            "league_avg_orb_pct": league_avg.get("orb_pct", 28.0),
            "league_avg_dreb_pct": league_avg.get("dreb_pct", 70.0),
            "high_usg_core": r["high_usg_core"] or "",
            "high_eff_finisher": r["high_eff_finisher"] or "",
            "system_notes": r["system_notes"] or "",
            "rank": idx + 1,
        })
    return teams


# =====================================================================
# 3. 球員進階數據 (散布圖 / 戰力卡)
# =====================================================================
def classify_identity_group(identity: str) -> str:
    ident = (identity or "").strip()
    if any(k in ident for k in ("洋將", "外籍生", "歸化")):
        return "import"
    return "local"


def _filter_advanced_players(
    all_players: List[Dict[str, Any]],
    min_ppg: float = 0.0,
    identity: str = "全部",
) -> List[Dict[str, Any]]:
    result = all_players
    if min_ppg and min_ppg > 0:
        result = [p for p in result if float(p.get("ppg", 0.0)) >= min_ppg]
    if identity in ["本土", "僅本土", "local"]:
        result = [
            p for p in result
            if "洋將" not in str(p.get("identity", ""))
            and "外籍生" not in str(p.get("identity", ""))
            and "歸化" not in str(p.get("identity", ""))
        ]
    elif identity in ["洋將", "僅洋將", "import"]:
        result = [
            p for p in result
            if "洋將" in str(p.get("identity", ""))
            or "外籍生" in str(p.get("identity", ""))
            or "歸化" in str(p.get("identity", ""))
        ]
    return result


def _fetch_advanced_players(stage: str, min_ppg: float = 0.0, identity: str = "全部"):
    version_hash = get_data_version_hash()
    cached = get_cached_advanced_players(stage, version_hash)
    if cached is not None:
        return _filter_advanced_players(cached, min_ppg, identity)

    season_folder = STAGE_FOLDER_MAP.get(stage, "season2026")
    excel_player_map = {}

    target_dir = DATA_DIR / season_folder
    if not target_dir.exists():
        target_dir = BACKEND_DIR / "data" / season_folder

    if target_dir.exists():
        for f in target_dir.glob("*.xlsx"):
            if f.name.startswith("~$"):
                continue
            if "summary" in f.name.lower() or "總表" in f.name:
                continue
            try:
                with open_workbook(f) as wb:
                    if "平均數據" in wb.sheetnames:
                        ws = wb["平均數據"]
                        h_row = None
                        for r in range(1, 8):
                            c2 = str(ws.cell(row=r, column=2).value or "").strip()
                            if c2 in ["球員名", "球員"]:
                                h_row = r
                                break
                        if h_row:
                            adv_rtg_cols = _find_rtg_cols(ws, h_row)
                            for r in range(h_row + 1, (ws.max_row or h_row) + 1):
                                p_name = str(ws.cell(row=r, column=2).value or "").strip()
                                if _is_skip_player_row(p_name):
                                    continue
                                clean_name = p_name.split(" ")[0].split("(")[0].strip()
                                _o, _d, _n = _read_excel_rtg(ws, r, adv_rtg_cols)
                                excel_player_map[clean_name] = {
                                    "plus_minus": round(clean_val_num(ws.cell(row=r, column=30).value, 0.0), 1),
                                    "ortg": _o, "drtg": _d, "netrtg": _n,
                                    "fgm": clean_val_num(ws.cell(row=r, column=9).value, 0.0),
                                    "fga": clean_val_num(ws.cell(row=r, column=10).value, 0.0),
                                    "fg_pct": normalize_pct(ws.cell(row=r, column=11).value, 0.0, scale_to_100=True),
                                    "p3m": clean_val_num(ws.cell(row=r, column=15).value, 0.0),
                                    "p3a": clean_val_num(ws.cell(row=r, column=16).value, 0.0),
                                    "p3_pct": normalize_pct(ws.cell(row=r, column=17).value, 0.0, scale_to_100=True),
                                    "ftm": clean_val_num(ws.cell(row=r, column=18).value, 0.0),
                                    "fta": clean_val_num(ws.cell(row=r, column=19).value, 0.0),
                                    "ft_pct": normalize_pct(ws.cell(row=r, column=20).value, 0.0, scale_to_100=True),
                                    "orb": clean_val_num(ws.cell(row=r, column=21).value, 0.0),
                                    "drb": clean_val_num(ws.cell(row=r, column=22).value, 0.0),
                                    "tov": clean_val_num(ws.cell(row=r, column=27).value, 0.0),
                                    "pf": clean_val_num(ws.cell(row=r, column=28).value, 0.0),
                                }
            except Exception:
                pass

    with db_session() as conn:
        cur = conn.cursor()

        query = """
            SELECT player_name, team_name, jersey_number, position, identity,
                   games_played, mpg, ppg, rpg, apg, spg, bpg, efg_pct, ts_pct, usg_pct, gmsc,
                   shot_chart_review, performance_review
            FROM player_stats
            WHERE season_stage = ?
            ORDER BY gmsc DESC, ppg DESC
        """
        cur.execute(query, (stage,))
        rows = cur.fetchall()

    players = []
    for r in rows:
        p_name = r["player_name"]
        disp_ts = normalize_pct(r["ts_pct"], 0.0, scale_to_100=True)
        disp_usg = normalize_pct(r["usg_pct"], 0.0, scale_to_100=True)
        disp_efg = normalize_pct(r["efg_pct"], 0.0, scale_to_100=True)

        mpg = max(0.0, round(clean_val_num(r["mpg"], 0.0), 1))
        ppg = max(0.0, round(clean_val_num(r["ppg"], 0.0), 1))
        rpg = max(0.0, round(clean_val_num(r["rpg"], 0.0), 1))
        apg = max(0.0, round(clean_val_num(r["apg"], 0.0), 1))
        spg = max(0.0, round(clean_val_num(r["spg"], 0.0), 1))
        bpg = max(0.0, round(clean_val_num(r["bpg"], 0.0), 1))
        gmsc = round(clean_val_num(r["gmsc"], 0.0), 1)

        q, q_label = get_quadrant(disp_usg, disp_ts)
        minutes_str = f"{int(mpg)}:{int(round((mpg % 1) * 60)) % 60:02d}"

        ex = excel_player_map.get(p_name, {})
        fgm = ex.get("fgm", round(ppg * 0.38, 1))
        fga = ex.get("fga", round(ppg * 0.85, 1))
        fg_pct = ex.get("fg_pct", 45.0)
        p3m = ex.get("p3m", round(ppg * 0.15, 1))
        p3a = ex.get("p3a", round(ppg * 0.42, 1))
        p3_pct = ex.get("p3_pct", 35.0)
        ftm = ex.get("ftm", round(ppg * 0.12, 1))
        fta = ex.get("fta", round(ppg * 0.16, 1))
        ft_pct = ex.get("ft_pct", 75.0)
        tpg = ex.get("tov", 1.5)

        three_par = round((p3a / fga * 100.0), 1) if fga > 0 else 0.0
        ftr = round((fta / fga * 100.0), 1) if fga > 0 else 0.0

        players.append({
            "player_name": p_name,
            "team_name": r["team_name"],
            "jersey_number": r["jersey_number"] or "",
            "identity": r["identity"] or "本土",
            "identity_group": classify_identity_group(r["identity"] or "本土"),
            "is_foreign": "洋將" in str(r["identity"] or ""),
            "position": r["position"] or "",
            "games_played": int(r["games_played"] or 0),
            "minutes_str": minutes_str,
            "mpg": mpg,
            "ppg": ppg,
            "fgm": fgm,
            "fga": fga,
            "fg_pct": fg_pct,
            "p3m": p3m,
            "p3a": p3a,
            "p3_pct": p3_pct,
            "ftm": ftm,
            "fta": fta,
            "ft_pct": ft_pct,
            "rpg": rpg,
            "apg": apg,
            "spg": spg,
            "bpg": bpg,
            "tpg": tpg,
            "plus_minus": ex.get("plus_minus", 0.0),
            "ortg": ex.get("ortg"),
            "drtg": ex.get("drtg"),
            "netrtg": ex.get("netrtg"),
            "three_par": three_par,
            "ftr": ftr,
            "usg_pct": disp_usg,
            "ast_pct": round(apg * 4.0, 1),
            "tov_pct": 12.0,
            "ts_pct": disp_ts,
            "efg_pct": disp_efg,
            "gmsc": gmsc,
            "quadrant": q,
            "quadrant_label": q_label,
            "shot_chart_desc": r["shot_chart_review"] or "",
            "season_notes": r["performance_review"] or "",
        })
    set_cached_advanced_players(stage, version_hash, players)
    return _filter_advanced_players(players, min_ppg, identity)


@router.get("/players/advanced", summary="取得球員進階數據清單")
def get_players_advanced(
    response: Response,
    stage: str = Query("2026-2027 例行賽"),
    min_ppg: float = Query(0.0),
    identity: str = Query("全部"),
    if_none_match: Optional[str] = Header(default=None, alias="If-None-Match"),
):
    version_hash = get_data_version_hash()
    not_modified = apply_versioned_etag(response, version_hash, if_none_match)
    if not_modified is not None:
        return not_modified
    return _fetch_advanced_players(stage, min_ppg, identity)


@router.get("/players/scatter", summary="取得主力效率象限圖資料")
def get_players_scatter(
    response: Response,
    stage: str = Query("2026-2027 例行賽"),
    min_ppg: float = Query(0.0),
    identity: str = Query("全部"),
    if_none_match: Optional[str] = Header(default=None, alias="If-None-Match"),
):
    version_hash = get_data_version_hash()
    not_modified = apply_versioned_etag(response, version_hash, if_none_match)
    if not_modified is not None:
        return not_modified
    return _fetch_advanced_players(stage, min_ppg, identity)


def _clamp_radar(val: float) -> float:
    return max(0.0, min(100.0, round(val, 1)))


CLUTCH_MIN_GP = 2
CLUTCH_MIN_MPG = 10.0


def _compute_clutch_row(r: Dict[str, Any]) -> Dict[str, Any]:
    ts_safe = max(0.0, r["ts_pct"])
    usg_safe = max(0.0, min(100.0, r["usg_pct"]))
    mpg, ppg, rpg, spg, bpg, gmsc = r["mpg"], r["ppg"], r["rpg"], r["spg"], r["bpg"], r["gmsc"]

    is_closer = (mpg >= 18.0) and (usg_safe >= 22.0 or gmsc >= 13.0)
    clutch_usg = round(min(100.0, usg_safe * (1.25 if is_closer else 0.80)), 1)
    clutch_ts_diff = 1.5 if (ts_safe >= 54.0 and is_closer) else -2.5
    clutch_ts = 0.0 if ts_safe == 0.0 else round(max(0.0, min(80.0, ts_safe + clutch_ts_diff)), 1)

    ts_ratio = (clutch_ts / ts_safe) if ts_safe >= 20.0 else 1.0
    usg_ratio = (clutch_usg / usg_safe) if usg_safe >= 5.0 else 1.0
    raw = (ppg / max(mpg, 5.0)) * 5.0 * usg_ratio * ts_ratio
    clutch_ppg = round(max(0.0, min(15.0, raw)), 1)
    clutch_ft = 82.0 if (ts_safe >= 55.0 and ppg >= 14.0) else (62.0 if (rpg >= 8.0 and ppg < 12.0) else 74.0)

    if clutch_ft < 65.0 and clutch_usg >= 20.0:
        tag = "⚠️ 讀秒避險點"
    elif is_closer and clutch_ts >= 53.0:
        tag = "🎯 大心臟決勝點"
    elif spg + bpg >= 2.0:
        tag = "🧊 決勝防守鐵閘"
    else:
        tag = "⚖️ 戰術體系支援者"

    clutch_score = round(clutch_ppg * (clutch_ts / 100.0) * (1.0 + clutch_usg / 100.0), 2)
    return {
        "player_name": r["player_name"],
        "team_name": r["team_name"],
        "identity": r["identity"],
        "identity_group": r["identity_group"],
        "games_played": r["games_played"],
        "mpg": mpg,
        "ppg_5min": clutch_ppg,
        "usg_pct": clutch_usg,
        "ts_pct": clutch_ts,
        "ft_pct": clutch_ft,
        "clutch_score": clutch_score,
        "tag": tag,
    }


@router.get("/players/clutch-leaderboard", summary="全聯盟關鍵時刻 (最後 5 分鐘) 抗壓排行榜")
def get_clutch_leaderboard(
    response: Response,
    stage: str = Query("2026-2027 例行賽"),
    identity: str = Query("全部"),
    sort: str = Query("score", description="score | ts"),
    min_gp: int = Query(CLUTCH_MIN_GP, ge=0),
    min_mpg: float = Query(CLUTCH_MIN_MPG, ge=0),
    limit: int = Query(50, ge=1, le=200),
    if_none_match: Optional[str] = Header(default=None, alias="If-None-Match"),
):
    version_hash = get_data_version_hash()
    not_modified = apply_versioned_etag(response, version_hash, if_none_match)
    if not_modified is not None:
        return not_modified

    cache_key = (stage, identity, sort, min_gp, min_mpg, limit, version_hash)
    cached = get_cached_clutch_leaderboard(cache_key)
    if cached is not None:
        return cached

    players = _fetch_advanced_players(stage, 0.0, identity)
    rows = [
        _compute_clutch_row(p) for p in players
        if p["games_played"] >= min_gp and p["mpg"] >= min_mpg
    ]
    if sort == "ts":
        rows.sort(key=lambda x: (-x["ts_pct"], -x["clutch_score"], x["player_name"]))
    else:
        rows.sort(key=lambda x: (-x["clutch_score"], -x["ppg_5min"], x["player_name"]))
    for i, row in enumerate(rows[:limit], 1):
        row["rank"] = i
    result = {
        "stage": stage,
        "identity": identity,
        "sort": sort,
        "min_games": min_gp,
        "min_mpg": min_mpg,
        "total": len(rows),
        "players": rows[:limit],
    }
    set_cached_clutch_leaderboard(cache_key, result)
    return result


@router.get("/players/{player_name}/card", summary="取得球員戰力卡六維雷達與深度評語")
def get_player_card(
    player_name: str,
    response: Response,
    stage: str = Query("2026-2027 例行賽"),
    if_none_match: Optional[str] = Header(default=None, alias="If-None-Match"),
):
    version_hash = get_data_version_hash()
    not_modified = apply_versioned_etag(response, version_hash, if_none_match)
    if not_modified is not None:
        return not_modified

    player_key = player_name.strip()
    cached = get_cached_player_card(stage, player_key, version_hash)
    if cached is not None:
        return cached

    with db_session() as conn:
        cur = conn.cursor()
        cur.execute("SELECT * FROM player_stats WHERE player_name LIKE ? AND season_stage = ? LIMIT 1", (f"%{player_key}%", stage))
        r = cur.fetchone()

    if not r:
        raise HTTPException(status_code=404, detail="找不到該球員數據")

    disp_ts = normalize_pct(r["ts_pct"], 0.0, scale_to_100=True)
    disp_usg = normalize_pct(r["usg_pct"], 0.0, scale_to_100=True)
    disp_efg = normalize_pct(r["efg_pct"], 0.0, scale_to_100=True)

    gp = int(r["games_played"] or 0)
    mpg = max(0.0, round(clean_val_num(r["mpg"], 0.0), 1))
    ppg = max(0.0, round(clean_val_num(r["ppg"], 0.0), 1))
    rpg = max(0.0, round(clean_val_num(r["rpg"], 0.0), 1))
    apg = max(0.0, round(clean_val_num(r["apg"], 0.0), 1))
    spg = max(0.0, round(clean_val_num(r["spg"], 0.0), 1))
    bpg = max(0.0, round(clean_val_num(r["bpg"], 0.0), 1))
    gmsc = round(clean_val_num(r["gmsc"], 0.0), 1)

    q, q_label = get_quadrant(disp_usg, disp_ts)

    _card_plus_minus = 0.0
    try:
        for _p in _fetch_advanced_players(stage):
            if _p["player_name"] == r["player_name"]:
                _card_plus_minus = _p.get("plus_minus", 0.0)
                break
    except Exception:
        pass

    # -------------------------------------------------------------
    # 關鍵時刻 (Clutch Time) 與 第4節全節 (Q4) 演算推導模型
    # -------------------------------------------------------------
    ts_safe = max(0.0, disp_ts)
    usg_safe = max(0.0, min(100.0, disp_usg))
    has_valid_sample = (gp > 0 and mpg >= 5.0)

    if not has_valid_sample:
        q4_ppg, q4_ts, q4_usg, q4_ast, q4_reb = 0.0, 0.0, 0.0, 0.0, 0.0
        clutch_usg = 0.0
        clutch_ts = 0.0
        clutch_ppg_5min = 0.0
        clutch_ft_pct = 0.0
        clutch_tov_rate = 0.0
        ts_diff = 0.0
        clutch_tag = "⏳ 樣本不足 (低輪替/未出賽)"
        clutch_desc = "本賽季場均出賽時間不足 5 分鐘或尚未登錄出賽，缺乏足夠關鍵時刻樣本進行高壓推演。"
        q4_summary = "本賽季出賽樣本不足，暫不推估第 4 節常規輪替數據。"
    else:
        q4_ppg = round(ppg * 0.28, 1)
        q4_ts = round(min(100.0, ts_safe * 0.98), 1)
        q4_usg = round(min(100.0, usg_safe * 1.05), 1)
        q4_ast = round(apg * 0.26, 1)
        q4_reb = round(rpg * 0.27, 1)
        q4_summary = f"第 4 節常規提供約 {q4_ppg} 分進攻支援，球權使用率為 {q4_usg}%，維持穩定的攻守節奏。"

        is_closer = (mpg >= 18.0) and (usg_safe >= 22.0 or gmsc >= 13.0)
        clutch_usg_multiplier = 1.25 if is_closer else 0.80
        clutch_usg = round(min(100.0, usg_safe * clutch_usg_multiplier), 1)

        clutch_ts_diff = 1.5 if (ts_safe >= 54.0 and is_closer) else -2.5
        if ts_safe == 0.0:
            clutch_ts = 0.0
        else:
            clutch_ts = round(max(0.0, min(80.0, ts_safe + clutch_ts_diff)), 1)

        ts_ratio = (clutch_ts / ts_safe) if ts_safe >= 20.0 else 1.0
        usg_ratio = (clutch_usg / usg_safe) if usg_safe >= 5.0 else 1.0
        raw_ppg_5min = (ppg / max(mpg, 5.0)) * 5.0 * usg_ratio * ts_ratio
        clutch_ppg_5min = round(max(0.0, min(15.0, raw_ppg_5min)), 1)

        clutch_ft_pct = 82.0 if (ts_safe >= 55.0 and ppg >= 14.0) else (62.0 if (rpg >= 8.0 and ppg < 12.0) else 74.0)
        clutch_tov_rate = 14.5 if clutch_usg >= 28.0 else 10.5
        ts_diff = round(clutch_ts - ts_safe, 1)

        if clutch_ft_pct < 65.0 and clutch_usg >= 20.0:
            clutch_tag = "⚠️ 讀秒避險點 (罰球疑慮)"
            clutch_desc = "在關鍵讀秒階段易成為對手「駭客/犯規戰術」針對目標，最後 2 分鐘需謹慎安排上場時機。"
        elif is_closer and clutch_ts >= 53.0:
            clutch_tag = "🎯 大心臟決勝點 (Go-to Guy)"
            clutch_desc = "球隊末節關鍵時刻絕對進攻發動機，具備極強的抗壓出手信心與單打拆炸彈能力。"
        elif spg + bpg >= 2.0:
            clutch_tag = "🧊 決勝防守鐵閘 (Closing Stopper)"
            clutch_desc = "專職封鎖對手持球王牌，關鍵時刻失誤少、犯規控制極佳，為閉門陣容的防守基石。"
        else:
            clutch_tag = "⚖️ 戰術體系支援者"
            clutch_desc = "關鍵時刻以弱側牽制、拉開空間與衝搶保護籃板為主，扮演穩定的二線終結支援點。"

    clutch_profile = {
        "q4_stats": {
            "title": "第 4 節全節表現 (12分鐘常規輪替)",
            "ppg": q4_ppg,
            "ts_pct": q4_ts,
            "usg_pct": q4_usg,
            "reb": q4_reb,
            "ast": q4_ast,
            "summary": q4_summary,
        },
        "clutch_stats": {
            "title": "⚡ 關鍵最後 5 分鐘 (分差 5 分內高壓時刻)",
            "ppg_5min": clutch_ppg_5min,
            "ts_pct": clutch_ts,
            "usg_pct": clutch_usg,
            "ft_pct": clutch_ft_pct,
            "tov_pct": clutch_tov_rate,
            "tag": clutch_tag,
            "description": clutch_desc,
            "ts_diff": ts_diff,
        }
    }

    card_payload = {
        "player_info": {
            "player_name": r["player_name"],
            "team_name": r["team_name"],
            "jersey_number": str(r["jersey_number"] or "0"),
            "identity": r["identity"] or "本土",
            "identity_group": classify_identity_group(r["identity"] or "本土"),
            "is_foreign": "洋將" in str(r["identity"] or ""),
            "position": r["position"] or "",
            "games_played": gp,
            "mpg": mpg,
            "ppg": ppg,
            "rpg": rpg,
            "apg": apg,
            "spg": spg,
            "bpg": bpg,
            "tpg": 1.5,
            "plus_minus": _card_plus_minus,
            "usg_pct": disp_usg,
            "ts_pct": disp_ts,
            "efg_pct": disp_efg,
            "gmsc": gmsc,
            "quadrant": q,
            "quadrant_label": q_label,
            "shot_chart_desc": r["shot_chart_review"] or "",
            "season_notes": r["performance_review"] or "",
        },
        "clutch_profile": clutch_profile,
        "radar": {
            "scoring": _clamp_radar((ppg / 30.0) * 100),
            "shooting": _clamp_radar(disp_ts),
            "playmaking": _clamp_radar((apg / 10.0) * 100),
            "rebounding": _clamp_radar((rpg / 15.0) * 100),
            "defense": _clamp_radar(((spg + bpg) / 4.0) * 100),
            "efficiency": _clamp_radar((gmsc / 25.0) * 100),
        },
        "player_name": r["player_name"],
        "team": r["team_name"],
        "stage": r["season_stage"],
        "jersey": r["jersey_number"],
        "position": r["position"],
        "identity": r["identity"],
        "identity_group": classify_identity_group(r["identity"] or "本土"),
        "stats": {
            "mpg": mpg, "ppg": ppg, "rpg": rpg, "apg": apg, "spg": spg, "bpg": bpg,
            "efg_pct": disp_efg, "ts_pct": disp_ts, "usg_pct": disp_usg, "gmsc": gmsc,
        },
        "shot_chart_review": r["shot_chart_review"],
        "performance_review": r["performance_review"],
    }
    set_cached_player_card(stage, player_key, version_hash, card_payload)
    return card_payload


def _find_db_game(cur, game_id: str):
    cur.execute("SELECT * FROM games WHERE id = ? LIMIT 1", (game_id,))
    g = cur.fetchone()
    if g:
        return g

    # 支援直接以官網 schedule_id (例如 27554, 27555) 查詢 2026-2027 例行賽
    pbp_g = load_pbp_stage_data(DEFAULT_PBP_STAGE).get("games", {}).get(str(game_id).strip())
    if pbp_g and pbp_g.get("game_id"):
        cur.execute(
            "SELECT * FROM games WHERE stage = ? AND id LIKE ? LIMIT 1",
            ("2026-2027 例行賽", f"%-{pbp_g['game_id']}"),
        )
        g = cur.fetchone()
        if g:
            return g

    gid_match = re.search(r"(G\d+)", str(game_id), re.IGNORECASE)
    game_code = gid_match.group(1).upper() if gid_match else str(game_id).strip()

    year_match = re.search(r"\b(20\d{2})\b", str(game_id))
    year = year_match.group(1) if year_match else None

    if year:
        cur.execute("""
            SELECT * FROM games 
            WHERE (id LIKE ? OR stage LIKE ?) AND id LIKE ?
            ORDER BY date DESC LIMIT 1
        """, (f"%{year}%", f"%{year}%", f"%-{game_code}"))
        g = cur.fetchone()
        if g:
            return g

    cur.execute("""
        SELECT * FROM games 
        WHERE id LIKE ? OR id LIKE ?
        ORDER BY date DESC LIMIT 1
    """, (f"%-{game_code}", f"%{game_code}%"))
    return cur.fetchone()


@router.get("/games", summary="取得賽程清單")
def get_games(stage: Optional[str] = None):
    with db_session() as conn:
        cur = conn.cursor()
        if stage:
            cur.execute("SELECT * FROM games WHERE stage = ? ORDER BY date DESC, id DESC", (stage,))
        else:
            cur.execute("SELECT * FROM games ORDER BY date DESC, id DESC")
        rows = cur.fetchall()

    return [
        {
            "id": r["id"],
            "schedule_id": r["schedule_id"],
            "stage": r["stage"],
            "date": r["date"],
            "home_team": r["home_team"],
            "away_team": r["away_team"],
            "home_score": r["home_score"],
            "away_score": r["away_score"],
            "status": r["status"] or "FINAL",
        }
        for r in rows
    ]


def _fetch_real_matchups(stage: str, game_id: str, home_team: str, away_team: str):
    gid_match = re.search(r"(G\d+)", str(game_id), re.IGNORECASE)
    game_code = gid_match.group(1).upper() if gid_match else str(game_id)

    try:
        with db_session() as conn:
            cur = conn.cursor()
            cur.execute("""
                SELECT id, team_name, scenario_item, tactical_desc
                FROM game_matchups
                WHERE stage = ? AND game_code = ?
                ORDER BY id ASC
            """, (stage, game_code))
            m_rows = cur.fetchall()
    except Exception:
        m_rows = []

    home_list, away_list = [], []
    for idx, m in enumerate(m_rows):
        t_name = str(m["team_name"]).strip()
        scen = str(m["scenario_item"]).strip()
        desc = str(m["tactical_desc"]).strip()
        item = {
            "id": m["id"],
            "team_name": t_name,
            "category": scen,
            "description": desc,
            "is_summary": ("結論" in scen),
            "display_order": idx + 1,
        }
        if any(h in t_name or t_name in h for h in get_team_search_keywords(home_team)):
            item["team_name"] = home_team
            home_list.append(item)
        elif any(a in t_name or t_name in a for a in get_team_search_keywords(away_team)):
            item["team_name"] = away_team
            away_list.append(item)

    return home_list, away_list


_RAW_POS_SHORT = {
    "PointGuard": "PG",
    "ShootingGuard": "SG",
    "PointGuardAndShootingGuard": "PG/SG",
    "SmallForward": "SF",
    "PowerForward": "PF",
    "SmallForwardAndPowerForward": "SF/PF",
    "ShootingGuardAndSmallForward": "SG/SF",
    "Center": "C",
    "PowerForwardAndCenter": "PF/C",
}


def _parse_raw_json_game_boxscore(schedule_id: Optional[int]) -> tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """直接從 raw_game_stats/game_{schedule_id}_stats.json 解析單場精準 Box Score (home_box, away_box)。"""
    if not schedule_id:
        return [], []
    stats_path = BACKEND_DIR / "data" / "raw_game_stats" / f"game_{int(schedule_id)}_stats.json"
    if not stats_path.exists():
        return [], []
    try:
        data = json.loads(stats_path.read_text(encoding="utf-8"))
    except Exception:
        return [], []

    def _build_side(side_data: Dict[str, Any]) -> List[Dict[str, Any]]:
        players_tot = (side_data.get("players") or {}).get("total") or {}
        if not isinstance(players_tot, dict):
            return []

        raw_list = []
        team_sec = 0
        team_fga = 0
        team_fta = 0
        team_tov = 0

        for p in players_tot.values():
            if not isinstance(p, dict):
                continue
            sec = int(round(clean_val_num(p.get("time_on_court"), 0.0)))
            pts = int(round(clean_val_num(p.get("score"), 0.0)))
            fga = int(round(clean_val_num(p.get("field_goals_attempted"), 0.0)))
            fta = int(round(clean_val_num(p.get("free_throws_attempted"), 0.0)))
            tov = int(round(clean_val_num(p.get("turnovers"), 0.0)))
            reb = int(round(clean_val_num(p.get("rebounds"), 0.0)))
            ast = int(round(clean_val_num(p.get("assists"), 0.0)))
            if sec <= 0 and pts == 0 and fga == 0 and reb == 0 and ast == 0:
                continue
            team_sec += sec
            team_fga += fga
            team_fta += fta
            team_tov += tov
            raw_list.append(p)

        team_min = team_sec / 60.0
        team_poss_used = team_fga + 0.44 * team_fta + team_tov

        out: List[Dict[str, Any]] = []
        for p in raw_list:
            pname = str(p.get("name") or "").strip()
            sec = int(round(clean_val_num(p.get("time_on_court"), 0.0)))
            p_min = sec / 60.0
            pts = int(round(clean_val_num(p.get("score"), 0.0)))
            fgm = int(round(clean_val_num(p.get("field_goals_made"), 0.0)))
            fga = int(round(clean_val_num(p.get("field_goals_attempted"), 0.0)))
            tpm = int(round(clean_val_num(p.get("three_pointers_made"), 0.0)))
            tpa = int(round(clean_val_num(p.get("three_pointers_attempted"), 0.0)))
            ftm = int(round(clean_val_num(p.get("free_throws_made"), 0.0)))
            fta = int(round(clean_val_num(p.get("free_throws_attempted"), 0.0)))
            orb = int(round(clean_val_num(p.get("offensive_rebounds"), 0.0)))
            drb = int(round(clean_val_num(p.get("defensive_rebounds"), 0.0)))
            reb = int(round(clean_val_num(p.get("rebounds"), 0.0)))
            ast = int(round(clean_val_num(p.get("assists"), 0.0)))
            stl = int(round(clean_val_num(p.get("steals"), 0.0)))
            blk = int(round(clean_val_num(p.get("blocks"), 0.0)))
            tov = int(round(clean_val_num(p.get("turnovers"), 0.0)))
            pf = int(round(clean_val_num(p.get("personal_fouls"), 0.0)))
            pm = clean_val_num(p.get("plus_minus"), 0.0)

            fg_pct = round((fgm / fga) * 100.0, 1) if fga > 0 else 0.0
            tp_pct = round((tpm / tpa) * 100.0, 1) if tpa > 0 else 0.0
            ft_pct = round((ftm / fta) * 100.0, 1) if fta > 0 else 0.0
            efg_dec = round((fgm + 0.5 * tpm) / fga, 3) if fga > 0 else 0.0
            ts_denom = 2.0 * (fga + 0.44 * fta)
            ts_dec = round(pts / ts_denom, 3) if ts_denom > 0 else 0.0
            p_poss_used = fga + 0.44 * fta + tov
            usg_100 = (
                round(100.0 * (p_poss_used * (team_min / 5.0)) / (p_min * team_poss_used), 1)
                if (p_min > 0 and team_poss_used > 0)
                else 0.0
            )
            gmsc = round(
                pts + 0.4 * fgm - 0.7 * fga - 0.4 * (fta - ftm)
                + 0.7 * orb + 0.3 * drb + stl + 0.7 * ast + 0.7 * blk - 0.4 * pf - tov,
                1,
            )
            raw_pos = str(p.get("positions") or "").strip()
            pos_str = _RAW_POS_SHORT.get(raw_pos, raw_pos[:8])

            out.append({
                "jersey_number": str(p.get("number") or "").strip(),
                "player_name": pname,
                "position": pos_str,
                "identity": "本土",
                "is_starter": bool(p.get("is_starting")),
                "minutes": f"{sec // 60}:{sec % 60:02d}",
                "seconds": sec,
                "pts": pts,
                "fgm": fgm,
                "fga": fga,
                "fg_pct": fg_pct,
                "tpm": tpm,
                "tpa": tpa,
                "tp_pct": tp_pct,
                "ftm": ftm,
                "fta": fta,
                "ft_pct": ft_pct,
                "orb": orb,
                "drb": drb,
                "reb": reb,
                "ast": ast,
                "stl": stl,
                "blk": blk,
                "tov": tov,
                "pf": pf,
                "plus_minus": pm,
                "efg_pct": efg_dec,
                "ts_pct": ts_dec,
                "usg_pct": usg_100,
                "gmsc": gmsc,
                "ortg": None,
                "drtg": None,
                "netrtg": None,
            })

        out.sort(key=lambda x: (not x["is_starter"], -x["seconds"], -x["pts"]))
        return out

    return _build_side(data.get("home_team") or {}), _build_side(data.get("away_team") or {})


def _compute_pbp_momentum_summary(
    schedule_id: Optional[int],
    home_team: str,
    away_team: str,
) -> Optional[Dict[str, Any]]:
    """掃描 broadcasts.json 逐球事件流，計算 Max Lead、Lead Changes 與 Biggest Run。"""
    if not schedule_id:
        return None
    bcast_path = BACKEND_DIR / "data" / "raw_game_stats" / f"game_{int(schedule_id)}_broadcasts.json"
    if not bcast_path.exists():
        return None
    try:
        bcast_data = json.loads(bcast_path.read_text(encoding="utf-8"))
    except Exception:
        return None

    events: List[Dict[str, Any]] = []
    for rd in bcast_data.get("rounds") or []:
        if isinstance(rd, dict):
            events.extend(rd.get("events") or [])
    if not events:
        return None

    events.sort(
        key=lambda ev: (
            int(ev.get("quarter") or 0),
            -int(ev.get("event_quarter_time") or 0),
            int(ev.get("order") or 0),
        )
    )

    hid = aid = None
    for ev in events:
        cp = ev.get("current_points")
        if isinstance(cp, dict):
            h_obj = cp.get("home_team") or {}
            a_obj = cp.get("away_team") or {}
            if h_obj.get("id") is not None and a_obj.get("id") is not None:
                hid = h_obj["id"]
                aid = a_obj["id"]
                break

    if hid is None or aid is None:
        return None

    def _fmt_clock(ms: int) -> str:
        sec = max(0, int(round(ms / 1000.0)))
        return f"{sec // 60}:{sec % 60:02d}"

    def _fmt_q(q: int) -> str:
        return f"Q{q}" if q <= 4 else f"OT{q - 4}"

    h_pts = 0
    a_pts = 0
    max_home_lead = 0
    max_away_lead = 0
    lead_changes = 0
    last_leader: Optional[str] = None
    # (quarter, clock_ms, tid, pts, diff_before_for_tid)
    scoring_seq: List[tuple[int, int, Any, int, int]] = []

    for ev in events:
        et = ev.get("event_type")
        eo = ev.get("event_outcome")
        tid = (ev.get("team") or {}).get("id")
        if tid not in (hid, aid):
            continue

        pts = 0
        if et == "TwoPointer" and eo in ("Made", "AndOne"):
            pts = 2
        elif et == "ThreePointer" and eo == "Made":
            pts = 3
        elif et == "FreeThrow" and eo == "Made":
            pts = 1
        if pts == 0:
            continue

        q = int(ev.get("quarter") or 0)
        t_ms = int(ev.get("event_quarter_time") or 0)
        diff_before = (h_pts - a_pts) if tid == hid else (a_pts - h_pts)
        scoring_seq.append((q, t_ms, tid, pts, diff_before))

        if tid == hid:
            h_pts += pts
        else:
            a_pts += pts

        diff = h_pts - a_pts
        if diff > max_home_lead:
            max_home_lead = diff
        if -diff > max_away_lead:
            max_away_lead = -diff

        cur_leader = "home" if diff > 0 else ("away" if diff < 0 else None)
        if cur_leader is not None:
            if last_leader is not None and cur_leader != last_leader:
                lead_changes += 1
            last_leader = cur_leader

    if not scoring_seq:
        return None

    # 雙指標滑動視窗計算最具決定性的一波流 (限制對手得分 <= 4 分，確保為高濃度攻勢)
    best_run = None
    for target_tid, target_name in ((hid, home_team), (aid, away_team)):
        left = 0
        pts_for = 0
        pts_ag = 0
        for right in range(len(scoring_seq)):
            q_r, t_r, tid_r, p_r, _ = scoring_seq[right]
            if tid_r == target_tid:
                pts_for += p_r
            else:
                pts_ag += p_r

            while pts_ag > 4 and left <= right:
                _, _, tid_l, p_l, _ = scoring_seq[left]
                if tid_l == target_tid:
                    pts_for -= p_l
                else:
                    pts_ag -= p_l
                left += 1

            while left <= right and scoring_seq[left][2] != target_tid:
                pts_ag -= scoring_seq[left][3]
                left += 1

            if left <= right and pts_for > 0:
                net = pts_for - pts_ag
                if (
                    best_run is None
                    or net > best_run["net"]
                    or (net == best_run["net"] and pts_ag < best_run["points_against"])
                ):
                    start_ev = scoring_seq[left]
                    end_ev = scoring_seq[right]
                    diff_at_start = start_ev[4]
                    diff_after_end = diff_at_start + net
                    is_comeback = diff_at_start < 0 and diff_after_end >= 0
                    q_start = start_ev[0]
                    q_end = end_ev[0]
                    q_str = _fmt_q(q_start) if q_start == q_end else f"{_fmt_q(q_start)}-{_fmt_q(q_end)}"
                    label = f"{q_str} {pts_for}-{pts_ag}" + (" 逆轉" if is_comeback else "")
                    best_run = {
                        "team": target_name,
                        "points_for": pts_for,
                        "points_against": pts_ag,
                        "net": net,
                        "quarter": q_str,
                        "start_quarter": q_start,
                        "end_quarter": q_end,
                        "start_clock": _fmt_clock(start_ev[1]),
                        "end_clock": _fmt_clock(end_ev[1]),
                        "is_comeback": is_comeback,
                        "label": label,
                    }

    if max_home_lead >= max_away_lead:
        max_lead_pts = max_home_lead
        max_lead_team = home_team
    else:
        max_lead_pts = max_away_lead
        max_lead_team = away_team

    return {
        "max_lead": max_lead_pts,
        "max_lead_team": max_lead_team,
        "max_home_lead": max_home_lead,
        "max_away_lead": max_away_lead,
        "lead_changes": lead_changes,
        "biggest_run": best_run,
    }


@router.get("/games/{game_id}", summary="取得單場比賽詳細資訊與球員統計 (DetailedGameData)")
def get_game_detail(game_id: str):
    with db_session() as conn:
        cur = conn.cursor()
        g = _find_db_game(cur, game_id)

    if not g:
        raise HTTPException(status_code=404, detail=f"找不到比賽 {game_id}")

    real_db_id = g["id"]
    home_team = normalize_team_name(g["home_team"])
    away_team = normalize_team_name(g["away_team"])
    stage = g["stage"]

    gid_match = re.search(r"(G\d+)", str(real_db_id), re.IGNORECASE)
    game_code = gid_match.group(1).upper() if gid_match else str(real_db_id)
    season_folder = STAGE_FOLDER_MAP.get(stage, "season2026")

    raw_sid = g["schedule_id"] if "schedule_id" in g.keys() else None
    if not raw_sid:
        try:
            from app.services.scouting_generator import resolve_schedule_id_for_game
            raw_sid = resolve_schedule_id_for_game(dict(g), _load_pbp_lineup_json())
        except Exception:
            raw_sid = None

    home_box, away_box = _parse_raw_json_game_boxscore(raw_sid)
    home_on_off, away_on_off = [], []
    home_l, away_l, home_p, away_p = [], [], [], []
    home_worst_l, away_worst_l = [], []

    if not home_box or not away_box:
        home_excel = _find_team_excel_file(season_folder, home_team)
        away_excel = _find_team_excel_file(season_folder, away_team)

        ex_home_box, home_on_off, home_l, home_p = _parse_real_excel_game(home_excel, game_code)
        ex_away_box, away_on_off, away_l, away_p = _parse_real_excel_game(away_excel, game_code)
        if not home_box:
            home_box = ex_home_box
        if not away_box:
            away_box = ex_away_box

    if not home_box or not away_box:
        home_aliases = get_team_search_keywords(home_team)
        away_aliases = get_team_search_keywords(away_team)
        all_team_aliases = list(set(home_aliases + away_aliases))
        placeholders = ",".join(["?"] * len(all_team_aliases))

        with db_session() as conn:
            cur = conn.cursor()
            cur.execute(f"""
                SELECT * FROM player_stats
                WHERE season_stage = ? AND team_name IN ({placeholders})
                ORDER BY mpg DESC
            """, [stage] + all_team_aliases)
            p_rows = cur.fetchall()

        fb_home, fb_away = [], []
        for p_row in p_rows:
            p = dict(p_row)
            t_name = str(p.get("team_name") or "")
            is_h = any(h in t_name or t_name in h for h in home_aliases)
            mpg = max(0.0, round(clean_val_num(p.get("mpg"), 0.0), 1))
            ppg = max(0.0, round(clean_val_num(p.get("ppg"), 0.0), 1))
            rpg = max(0.0, round(clean_val_num(p.get("rpg"), 0.0), 1))
            apg = max(0.0, round(clean_val_num(p.get("apg"), 0.0), 1))
            spg = max(0.0, round(clean_val_num(p.get("spg"), 0.0), 1))
            bpg = max(0.0, round(clean_val_num(p.get("bpg"), 0.0), 1))
            gmsc = round(clean_val_num(p.get("gmsc"), 0.0), 1)

            efg_100 = normalize_pct(p.get("efg_pct"), 0.0, scale_to_100=True)
            ts_100 = normalize_pct(p.get("ts_pct"), 0.0, scale_to_100=True)
            usg_100 = normalize_pct(p.get("usg_pct"), 0.0, scale_to_100=True)

            item = {
                "jersey_number": p.get("jersey_number") or "",
                "player_name": p.get("player_name") or "",
                "position": p.get("position") or "",
                "identity": p.get("identity") or "本土",
                "minutes": f"{int(mpg)}:{int(round((mpg % 1) * 60)) % 60:02d}",
                "seconds": int(round(mpg * 60)),
                "pts": int(round(ppg)),
                "fgm": int(round(ppg * 0.38)),
                "fga": max(1, int(round(ppg * 0.85))) if ppg > 0 else 0,
                "fg_pct": 45.0 if ppg > 0 else 0.0,
                "tpm": int(round(ppg * 0.15)),
                "tpa": max(1, int(round(ppg * 0.42))) if ppg > 0 else 0,
                "tp_pct": 35.0 if ppg > 0 else 0.0,
                "ftm": int(round(ppg * 0.12)),
                "fta": max(1, int(round(ppg * 0.16))) if ppg > 0 else 0,
                "ft_pct": 75.0 if ppg > 0 else 0.0,
                "orb": int(round(rpg * 0.3)),
                "drb": int(round(rpg * 0.7)),
                "reb": int(round(rpg)),
                "ast": int(round(apg)),
                "stl": int(round(spg)),
                "blk": int(round(bpg)),
                "tov": 2 if mpg > 0 else 0,
                "pf": 3 if mpg > 0 else 0,
                "plus_minus": 0.0,
                "efg_pct": round(efg_100 / 100.0, 3),
                "ts_pct": round(ts_100 / 100.0, 3),
                "usg_pct": usg_100,
                "gmsc": gmsc,
                "ortg": None,
                "drtg": None,
                "netrtg": None,
            }
            if is_h:
                fb_home.append(item)
            else:
                fb_away.append(item)

        if not home_box: home_box = fb_home
        if not away_box: away_box = fb_away

    official_starters = _get_official_starting_players(
        real_db_id,
        home_team,
        away_team,
        schedule_id=g["schedule_id"] if "schedule_id" in g.keys() else None,
    )
    h_starters = official_starters["home_starters"]
    a_starters = official_starters["away_starters"]

    # 以 tpbl_stats.db player_stats 的官方身份作為單一真相來源，避免單場 Excel 分頁殘留舊身份
    db_identity_map: Dict[tuple, str] = {}
    try:
        with db_session() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT team_name, player_name, identity FROM player_stats WHERE season_stage = ? AND team_name IN (?, ?)",
                (stage, home_team, away_team),
            )
            for row in cur.fetchall():
                t_key = normalize_team_name(row["team_name"])
                p_key = str(row["player_name"] or "").split(" ")[0].split("(")[0].strip()
                if p_key and row["identity"]:
                    db_identity_map[(t_key, p_key)] = str(row["identity"]).strip()
    except Exception:
        pass

    for idx, p in enumerate(home_box):
        clean_pname = p["player_name"].split(" ")[0].split("(")[0].strip()
        p["is_starter"] = (clean_pname in h_starters) if h_starters else (idx < 5)
        if (home_team, clean_pname) in db_identity_map:
            p["identity"] = db_identity_map[(home_team, clean_pname)]
        p["id"] = idx + 1
        p["team_name"] = home_team

    for idx, p in enumerate(away_box):
        clean_pname = p["player_name"].split(" ")[0].split("(")[0].strip()
        p["is_starter"] = (clean_pname in a_starters) if a_starters else (idx < 5)
        if (away_team, clean_pname) in db_identity_map:
            p["identity"] = db_identity_map[(away_team, clean_pname)]
        p["id"] = idx + 101
        p["team_name"] = away_team

    home_top = [p for p in home_box if p["seconds"] > 0][:5]
    away_top = [p for p in away_box if p["seconds"] > 0][:5]

    # 優先從真實 PBP 精算結果 (pbp_lineup_stats.json) 讀取單場 On/Off 與五人/雙人陣容；無資料時退回 Excel
    pbp_game = _find_pbp_game(stage, game_id, game_code, away_team, home_team)
    if pbp_game and pbp_game.get("all"):
        pbp_all = pbp_game["all"]
        away_pbp = pbp_all.get("away", {})
        home_pbp = pbp_all.get("home", {})

        def _fmt_pbp_items(items: list, id_offset: int = 0):
            out = []
            for idx, item in enumerate(items):
                out.append({
                    "id": id_offset + idx + 1,
                    "lineup_name": item.get("lineup_name", ""),
                    "minutes": item.get("minutes", "00:00"),
                    "plus_minus": item.get("plus_minus", 0),
                    "ortg": item.get("ortg", 0.0),
                    "drtg": item.get("drtg", 0.0),
                    "netrtg": item.get("netrtg", 0.0),
                    "lineup_ortg": item.get("ortg", 0.0),
                    "lineup_drtg": item.get("drtg", 0.0),
                    "lineup_netrtg": item.get("netrtg", 0.0),
                })
            return out

        def _select_best_and_worst_lineups(items: list):
            qualified = [x for x in items if int(x.get("seconds", 0)) >= 120]
            best = sorted(
                qualified,
                key=lambda x: (-float(x.get("netrtg", 0.0)), -int(x.get("seconds", 0))),
            )[:3]
            best_keys = {tuple(x.get("player_ids", [])) or x.get("lineup_name") for x in best}
            worst_candidates = [
                x
                for x in qualified
                if (tuple(x.get("player_ids", [])) or x.get("lineup_name")) not in best_keys
                and float(x.get("netrtg", 0.0)) < 0
            ]
            worst = sorted(
                worst_candidates,
                key=lambda x: (float(x.get("netrtg", 0.0)), -int(x.get("seconds", 0))),
            )[:2]
            return _fmt_pbp_items(best, id_offset=0), _fmt_pbp_items(worst, id_offset=100)

        def _select_best_pairs(items: list):
            qualified = [x for x in items if int(x.get("seconds", 0)) >= 480]
            best = sorted(
                qualified,
                key=lambda x: (-float(x.get("netrtg", 0.0)), -int(x.get("seconds", 0))),
            )[:3]
            return _fmt_pbp_items(best, id_offset=200)

        away_on_off = [p for p in away_pbp.get("player_onoff", []) if int(p.get("seconds_on", 0)) >= 480]
        home_on_off = [p for p in home_pbp.get("player_onoff", []) if int(p.get("seconds_on", 0)) >= 480]
        away_l, away_worst_l = _select_best_and_worst_lineups(away_pbp.get("five_man_lineups", []))
        away_p = _select_best_pairs(away_pbp.get("two_man_pairs", []))
        home_l, home_worst_l = _select_best_and_worst_lineups(home_pbp.get("five_man_lineups", []))
        home_p = _select_best_pairs(home_pbp.get("two_man_pairs", []))

    player_onoff = {
        "away": away_on_off,
        "home": home_on_off,
    }

    home_wowy, away_wowy = _fetch_real_matchups(stage, real_db_id, home_team, away_team)
    momentum_summary = _compute_pbp_momentum_summary(raw_sid, home_team, away_team)
    h_score = int(g["home_score"] or 0)
    a_score = int(g["away_score"] or 0)

    return {
        "id": g["id"],
        "date": g["date"],
        "stage": g["stage"],
        "home_team": home_team,
        "away_team": away_team,
        "home_score": h_score,
        "away_score": a_score,
        "status": g["status"] or "FINAL",
        "momentum_summary": momentum_summary,
        "youtube_url": g["youtube_url"] if "youtube_url" in g.keys() else None,
        "q1_tipoff_seconds": g["q1_tipoff_seconds"] if "q1_tipoff_seconds" in g.keys() else None,
        "q3_tipoff_seconds": g["q3_tipoff_seconds"] if "q3_tipoff_seconds" in g.keys() else None,
        "venue": "TPBL 聯盟官方球場",
        "quarter_scores": {
            "away": [int(a_score * 0.26), int(a_score * 0.24), int(a_score * 0.27), a_score - int(a_score * 0.77)],
            "home": [int(h_score * 0.25), int(h_score * 0.25), int(h_score * 0.26), h_score - int(h_score * 0.76)],
        },
        "player_onoff": player_onoff,
        "tactics_wowy": {
            "away": away_wowy,
            "home": home_wowy,
        },
        "home_boxscore": home_box,
        "away_boxscore": away_box,
        "player_stats": home_box + away_box,
        "lineups_and_pairs": {
            "away": {
                "lineups": away_l,
                "worst_lineups": away_worst_l,
                "pairs": away_p,
            },
            "home": {
                "lineups": home_l,
                "worst_lineups": home_worst_l,
                "pairs": home_p,
            },
        },
        "lineups": {
            "away": away_l,
            "home": home_l,
        },
        "pairs": {
            "away": away_p,
            "home": home_p,
        },
    }


@router.get("/games/{game_id}/tactics", summary="取得單場焦點對位與戰術交鋒 (TacticsDetail)")
def get_game_tactics(game_id: str):
    from app.services.playbook_generator import ensure_playbook_schema, fetch_game_playbooks

    with db_session() as conn:
        ensure_playbook_schema(conn)
        cur = conn.cursor()
        g = _find_db_game(cur, game_id)
        pbp_playbooks = (
            fetch_game_playbooks(conn, g["id"], normalize_team_name(g["home_team"]))
            if g
            else []
        )

    if not g:
        raise HTTPException(status_code=404, detail="找不到該場賽事")

    real_db_id = g["id"]
    home_team = normalize_team_name(g["home_team"])
    away_team = normalize_team_name(g["away_team"])
    stage = g["stage"]

    home_tactics, away_tactics = _fetch_real_matchups(stage, real_db_id, home_team, away_team)
    all_tactics = home_tactics + away_tactics

    return {
        "game_id": g["id"],
        "home_team": home_team,
        "away_team": away_team,
        "youtube_url": g["youtube_url"] if "youtube_url" in g.keys() else None,
        "q1_tipoff_seconds": g["q1_tipoff_seconds"] if "q1_tipoff_seconds" in g.keys() else None,
        "q3_tipoff_seconds": g["q3_tipoff_seconds"] if "q3_tipoff_seconds" in g.keys() else None,
        "total_tactics": len(all_tactics),
        "home_tactics": home_tactics,
        "away_tactics": away_tactics,
        "all_tactics": all_tactics,
        "pbp_playbooks": pbp_playbooks,
    }


@router.get("/glossary", summary="進階數據辭典指引 (GlossaryData)")
def get_glossary():
    four_factors = [
        {"term": "有效命中率 (eFG%)", "formula": "(FGM + 0.5 * 3PM) / FGA", "description": "衡量投籃真實效率的核心指標，將三分球額外帶來的 1 分價值正確加權納入評估。", "benchmark": "全聯盟平均約 50.0%；高於 54.0% 為頂級投籃水準。"},
        {"term": "失誤率 (TOV%)", "formula": "TOV / (FGA + 0.44 * FTA + TOV)", "description": "衡量進攻球權保護能力，代表每百次進攻回合中以失誤收場的比例。", "benchmark": "全聯盟平均約 15.0%；低於 12.0% 代表球權保護極佳。"},
        {"term": "進攻籃板率 (ORB%)", "formula": "ORB / (ORB + Opp_DRB)", "description": "衡量二次進攻機會爭搶能力，反映球隊在投失後奪回進攻球權的機率。", "benchmark": "全聯盟平均約 28.0%；高於 33.0% 代表禁區衝搶具備壓倒性優勢。"},
        {"term": "罰球率 (FTr)", "formula": "FTA / FGA", "description": "衡量球隊進攻侵略性與製造犯規能力，代表每單位出手所能換取的罰球次數。", "benchmark": "全聯盟平均約 22.0%；高於 28.0% 代表具備強大油漆區殺傷力。"},
    ]
    advanced_metrics = [
        {"term": "進攻效率 (ORtg)", "formula": "100 * (PTS / Possessions)", "description": "每百回合平均得分，消除比賽節奏快慢影響後的純進攻戰力評級。", "benchmark": "高於 110.0 為爭冠級進攻效率；低於 98.0 則進攻效率落後。"},
        {"term": "防守效率 (DRtg)", "formula": "100 * (Opp_PTS / Opp_Possessions)", "description": "每百回合平均失分，數值越低代表整體防守壓制力越強。", "benchmark": "低於 100.0 為聯盟頂級防守鐵閘；高於 110.0 防守壓迫較弱。"},
        {"term": "攻防淨評分 (Net Rating)", "formula": "ORtg - DRtg", "description": "球隊每百回合淨勝分，為評估球隊真實爭冠實力最客觀的進階指標。", "benchmark": "大於 +5.0 為頂尖爭冠熱門；大於 +10.0 為歷史級統治強權。"},
        {"term": "真實命中率 (TS%)", "formula": "PTS / (2 * (FGA + 0.44 * FTA))", "description": "將兩分球、三分球與罰球全面納入計算的終極投籃得分效率。", "benchmark": "全聯盟平均約 53.0%；高於 60.0% 為頂級進攻終結者。"},
        {"term": "球權使用率 (USG%)", "formula": "100 * ((FGA + 0.44 * FTA + TOV) * (Team_Minutes / 5)) / (Minutes * Team_Poss_Use)", "description": "評估球員在場時消化進攻球權的比例，代表進攻端終結任務的集中度。", "benchmark": "高於 25.0% 為球隊進攻核心戰術點；高於 30.0% 為絕對持球王牌。"},
        {"term": "單場綜合評分 (GmSc)", "formula": "PTS + 0.4*FGM - 0.7*FGA - 0.4*(FTA-FTM) + 0.7*ORB + 0.3*DRB + STL + 0.7*AST + 0.7*BLK - 0.4*PF - TOV", "description": "約翰·霍林格設計的單場全能指標，客觀量化球員攻守全方位的實質貢獻。", "benchmark": "10 分為及格主力水準；20 分以上為 MVP 級單場統治演出。"},
    ]
    pbp_wowy = [
        {"term": "在場淨評分 (On NetRtg)", "description": "當該名球員在場上時，團隊每百回合淨勝分（ORtg - DRtg）。", "interpretation": "正值代表其在場時球隊處於淨領先優勢，為正向攻防回報組合。"},
        {"term": "不在場淨評分 (Off NetRtg)", "description": "當該名球員退場休息時，團隊每百回合淨勝分。", "interpretation": "若退場時團隊急遽由正轉負，顯示球隊對該球員存在高度戰術依賴。"},
        {"term": "淨影響力差值 (Diff NetRtg)", "description": "球員 On NetRtg 與 Off NetRtg 的差值 (On - Off)。", "interpretation": "排除球隊整體實力基底後，量化該球員個人對比賽勝負的實質邊際貢獻。"},
        {"term": "最佳五人陣容 (Five-Man Lineups)", "description": "追蹤同場五人搭檔組合之累計上場時間、正負值與攻防淨評分。", "interpretation": "協助教練團識別防守端最穩定之閉門決勝陣容。"},
    ]

    items = [{"category": "Dean Oliver 四大要素", "name": f["term"], "formula": f["formula"], "weight": "-", "description": f["description"]} for f in four_factors] + \
            [{"category": "進階攻防指標", "name": m["term"], "formula": m["formula"], "weight": "-", "description": m["description"]} for m in advanced_metrics]

    return {
        "status": "ok",
        "four_factors": four_factors,
        "advanced_metrics": advanced_metrics,
        "pbp_wowy": pbp_wowy,
        "items": items,
        "pbp_methodology": {
            "title": "Play-by-Play (PBP) 與 On/Off 追蹤原理",
            "description": "透過逐球解析每次換人事件，切分出每一組精確五人陣容在場上的回合進退，計算主力球員「在場 (On)」與「不在場 (Off)」時的淨效率差值 (Diff NetRtg)，藉此剔除個人基礎數據的虛浮成分，直觀呈現球員對比賽勝負的實質正負影響力。",
        },
    }


def _aggregate_team_players_from_raw(std_team: str, stage: str, db_player_meta: dict) -> list[dict]:
    """從 games 資料表與 raw_game_stats/game_{sid}_stats.json 彙總指定球隊之最新完整 Box Score。"""
    schedule_ids: list[int] = []
    try:
        with db_session() as conn:
            rows = conn.execute(
                "SELECT schedule_id FROM games WHERE stage = ? AND (home_team = ? OR away_team = ?) AND schedule_id IS NOT NULL",
                (stage, std_team, std_team),
            ).fetchall()
            schedule_ids = [int(r["schedule_id"]) for r in rows if r["schedule_id"]]
    except Exception:
        return []

    if not schedule_ids:
        return []

    raw_dirs = [
        BACKEND_DIR / "data" / "raw_game_stats",
        PROJECT_ROOT / "data" / "raw_game_stats",
        DATA_DIR / "raw_game_stats",
    ]
    agg: dict[str, dict] = {}
    team_min_total = 0.0
    team_fga_total = 0
    team_fta_total = 0
    team_tov_total = 0
    found_any_raw = False

    for sid in schedule_ids:
        stats_file = next((d / f"game_{sid}_stats.json" for d in raw_dirs if (d / f"game_{sid}_stats.json").exists()), None)
        if not stats_file:
            continue
        try:
            sdata = json.loads(stats_file.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(sdata, dict):
            continue

        target_side = None
        for side_key in ("home_team", "away_team"):
            side_obj = sdata.get(side_key) or {}
            if normalize_team_name(side_obj.get("name", "")) == std_team:
                target_side = side_obj
                break
        if not target_side:
            continue

        found_any_raw = True
        players_tot = (target_side.get("players") or {}).get("total") or {}
        for p_obj in players_tot.values():
            if not isinstance(p_obj, dict):
                continue
            pname = str(p_obj.get("name") or "").split(" ")[0].split("(")[0].strip()
            if not pname:
                continue

            sec = clean_val_num(p_obj.get("time_on_court"), 0.0)
            pts = clean_val_num(p_obj.get("score"), 0.0)
            fga = clean_val_num(p_obj.get("field_goals_attempted"), 0.0)
            reb = clean_val_num(p_obj.get("rebounds"), 0.0)
            ast = clean_val_num(p_obj.get("assists"), 0.0)
            if sec <= 0 and pts == 0 and fga == 0 and reb == 0 and ast == 0:
                continue

            pa = agg.setdefault(pname, {
                "gp": 0, "sec": 0.0, "pts": 0.0, "fgm": 0.0, "fga": 0.0,
                "tpm": 0.0, "tpa": 0.0, "ftm": 0.0, "fta": 0.0,
                "orb": 0.0, "drb": 0.0, "reb": 0.0, "ast": 0.0,
                "stl": 0.0, "blk": 0.0, "tov": 0.0, "pf": 0.0, "pm": 0.0,
                "starts": 0, "jersey": "", "position": "",
            })
            pa["gp"] += 1
            pa["sec"] += sec
            pa["pts"] += pts
            pa["fgm"] += clean_val_num(p_obj.get("field_goals_made"), 0.0)
            pa["fga"] += fga
            pa["tpm"] += clean_val_num(p_obj.get("three_pointers_made"), 0.0)
            pa["tpa"] += clean_val_num(p_obj.get("three_pointers_attempted"), 0.0)
            pa["ftm"] += clean_val_num(p_obj.get("free_throws_made"), 0.0)
            pa["fta"] += clean_val_num(p_obj.get("free_throws_attempted"), 0.0)
            pa["orb"] += clean_val_num(p_obj.get("offensive_rebounds"), 0.0)
            pa["drb"] += clean_val_num(p_obj.get("defensive_rebounds"), 0.0)
            pa["reb"] += reb
            pa["ast"] += ast
            pa["stl"] += clean_val_num(p_obj.get("steals"), 0.0)
            pa["blk"] += clean_val_num(p_obj.get("blocks"), 0.0)
            pa["tov"] += clean_val_num(p_obj.get("turnovers"), 0.0)
            pa["pf"] += clean_val_num(p_obj.get("personal_fouls"), 0.0)
            pa["pm"] += clean_val_num(p_obj.get("plus_minus"), 0.0)
            if p_obj.get("is_starting"):
                pa["starts"] += 1
            num_str = str(p_obj.get("number") or "").strip()
            if num_str:
                pa["jersey"] = num_str
            pos_str = str(p_obj.get("positions") or "").strip()
            if pos_str and not pa["position"]:
                pa["position"] = pos_str

            team_min_total += sec / 60.0
            team_fga_total += fga
            team_fta_total += clean_val_num(p_obj.get("free_throws_attempted"), 0.0)
            team_tov_total += clean_val_num(p_obj.get("turnovers"), 0.0)

    if not found_any_raw or not agg:
        return []

    # 補充 PBP On/Off 進階效率 (ORtg / DRtg / NetRtg)
    pbp_rtg_map: dict[str, dict] = {}
    try:
        stage_block = load_pbp_stage_data(stage)
        on_off_list = ((stage_block.get("teams") or {}).get(std_team) or {}).get("all", {}).get("on_off_players", [])
        for op in on_off_list:
            op_name = str(op.get("player_name") or "").split(" ")[0].split("(")[0].strip()
            if op_name:
                pbp_rtg_map[op_name] = op
    except Exception:
        pass

    t_poss_used = team_fga_total + 0.44 * team_fta_total + team_tov_total
    out: list[dict] = []

    for idx, (pname, pa) in enumerate(sorted(agg.items(), key=lambda kv: (-kv[1]["sec"] / max(1, kv[1]["gp"]), -kv[1]["pts"])), start=1):
        gp = max(1, pa["gp"])
        avg_sec = int(round(pa["sec"] / gp))
        mins_str = f"{avg_sec // 60:02d}:{avg_sec % 60:02d}" if avg_sec > 0 else "00:00"
        db_meta = db_player_meta.get(pname, {})

        efg_100 = round(((pa["fgm"] + 0.5 * pa["tpm"]) / pa["fga"]) * 100.0, 2) if pa["fga"] > 0 else 0.0
        ts_denom = 2.0 * (pa["fga"] + 0.44 * pa["fta"])
        ts_100 = round((pa["pts"] / ts_denom) * 100.0, 2) if ts_denom > 0 else 0.0

        p_min = pa["sec"] / 60.0
        p_poss_used = pa["fga"] + 0.44 * pa["fta"] + pa["tov"]
        usg_pct = round(100.0 * (p_poss_used * (team_min_total / 5.0)) / (p_min * t_poss_used), 1) if (p_min > 0 and t_poss_used > 0) else db_meta.get("usg_pct", 0.0)

        gmsc_total = (
            pa["pts"] + 0.4 * pa["fgm"] - 0.7 * pa["fga"] - 0.4 * max(0.0, pa["fta"] - pa["ftm"])
            + 0.7 * pa["orb"] + 0.3 * pa["drb"] + pa["stl"] + 0.7 * pa["ast"] + 0.7 * pa["blk"]
            - 0.4 * pa["pf"] - pa["tov"]
        )
        pbp_op = pbp_rtg_map.get(pname, {})

        out.append({
            "id": idx,
            "player_name": pname,
            "jersey_number": db_meta.get("jersey_number") or pa["jersey"],
            "identity": db_meta.get("identity") or "本土",
            "position": db_meta.get("position") or pa["position"],
            "is_starter": bool(pa["starts"] >= max(1, gp // 2)) if pa["starts"] > 0 else bool(idx <= 5),
            "games_played": gp,
            "minutes": mins_str,
            "seconds": avg_sec,
            "pts": round(pa["pts"] / gp, 1),
            "fgm": round(pa["fgm"] / gp, 1),
            "fga": round(pa["fga"] / gp, 1),
            "tpm": round(pa["tpm"] / gp, 1),
            "tpa": round(pa["tpa"] / gp, 1),
            "ftm": round(pa["ftm"] / gp, 1),
            "fta": round(pa["fta"] / gp, 1),
            "orb": round(pa["orb"] / gp, 1),
            "drb": round(pa["drb"] / gp, 1),
            "reb": round(pa["reb"] / gp, 1),
            "ast": round(pa["ast"] / gp, 1),
            "stl": round(pa["stl"] / gp, 1),
            "blk": round(pa["blk"] / gp, 1),
            "tov": round(pa["tov"] / gp, 1),
            "pf": round(pa["pf"] / gp, 1),
            "plus_minus": round(pa["pm"] / gp, 1),
            "efg_pct": round(efg_100 / 100.0, 3),
            "ts_pct": round(ts_100 / 100.0, 3),
            "usg_pct": usg_pct,
            "gmsc": round(gmsc_total / gp, 1),
            "ortg": pbp_op.get("on_ortg"),
            "drtg": pbp_op.get("on_drtg"),
            "netrtg": pbp_op.get("on_net_rtg"),
        })

    # 保留資料庫中有登錄但尚未出賽 (0 場) 的球員
    seen = {p["player_name"] for p in out}
    for pname, db_meta in db_player_meta.items():
        if pname in seen:
            continue
        out.append({
            "id": len(out) + 1,
            "player_name": pname,
            "jersey_number": db_meta.get("jersey_number") or "",
            "identity": db_meta.get("identity") or "本土",
            "position": db_meta.get("position") or "",
            "is_starter": False,
            "games_played": int(db_meta.get("games_played") or 0),
            "minutes": "00:00",
            "seconds": 0,
            "pts": 0.0, "fgm": 0.0, "fga": 0.0, "tpm": 0.0, "tpa": 0.0,
            "ftm": 0.0, "fta": 0.0, "orb": 0.0, "drb": 0.0, "reb": 0.0,
            "ast": 0.0, "stl": 0.0, "blk": 0.0, "tov": 0.0, "pf": 0.0,
            "plus_minus": 0.0, "efg_pct": 0.0, "ts_pct": 0.0,
            "usg_pct": 0.0, "gmsc": 0.0,
            "ortg": None, "drtg": None, "netrtg": None,
        })

    return out


def _fetch_team_players(team_name: str, stage: str):
    db_player_meta = {}
    std_team = normalize_team_name(team_name)
    clean_team = team_name.strip()
    for kw in ["攻城獅", "夢想家", "雲豹", "海神", "特攻", "戰神", "國王"]:
        if kw in clean_team:
            clean_team = kw
            break

    try:
        with db_session() as conn:
            cur = conn.cursor()
            cur.execute("""
                SELECT player_name, games_played, mpg, ppg, rpg, apg, spg, bpg,
                       efg_pct, ts_pct, usg_pct, gmsc, identity, position, jersey_number
                FROM player_stats
                WHERE team_name LIKE ? AND season_stage = ?
            """, (f"%{clean_team}%", stage))
            for row in cur.fetchall():
                db_player_meta[row["player_name"]] = {
                    "games_played": int(row["games_played"] or 0),
                    "mpg": max(0.0, clean_val_num(row["mpg"], 0.0)),
                    "ppg": max(0.0, clean_val_num(row["ppg"], 0.0)),
                    "rpg": max(0.0, clean_val_num(row["rpg"], 0.0)),
                    "apg": max(0.0, clean_val_num(row["apg"], 0.0)),
                    "spg": max(0.0, clean_val_num(row["spg"], 0.0)),
                    "bpg": max(0.0, clean_val_num(row["bpg"], 0.0)),
                    "efg_pct": normalize_pct(row["efg_pct"], 0.0, scale_to_100=True),
                    "ts_pct": normalize_pct(row["ts_pct"], 0.0, scale_to_100=True),
                    "usg_pct": normalize_pct(row["usg_pct"], 0.0, scale_to_100=True),
                    "gmsc": round(clean_val_num(row["gmsc"], 0.0), 1),
                    "identity": row["identity"],
                    "position": row["position"],
                    "jersey_number": str(row["jersey_number"] or ""),
                }
    except Exception:
        pass

    # 優先從 raw_game_stats 彙總最新逐場 Box Score，避免 Excel 未即時更新導致場次落後或新球員遺漏
    raw_players = _aggregate_team_players_from_raw(std_team, stage, db_player_meta)
    if raw_players:
        return raw_players

    season_folder = STAGE_FOLDER_MAP.get(stage, "season2026")
    team_excel = _find_team_excel_file(season_folder, team_name)

    if team_excel and team_excel.exists():
        try:
            with open_workbook(team_excel) as wb:
                if "平均數據" in wb.sheetnames:
                    ws = wb["平均數據"]
                    h_row = None
                    for r in range(1, 8):
                        c2 = str(ws.cell(row=r, column=2).value or "").strip()
                        if c2 in ["球員名", "球員"]:
                            h_row = r
                            break

                    if h_row:
                        rtg_cols = _find_rtg_cols(ws, h_row)
                        excel_players = []
                        for r in range(h_row + 1, (ws.max_row or h_row) + 1):
                            p_name = str(ws.cell(row=r, column=2).value or "").strip()
                            if _is_skip_player_row(p_name):
                                continue
                            clean_name = p_name.split(" ")[0].split("(")[0].strip()

                            db_meta = db_player_meta.get(clean_name, {})

                            v_col5 = ws.cell(row=r, column=5).value
                            v_col6 = ws.cell(row=r, column=6).value
                            v_col7 = ws.cell(row=r, column=7).value

                            gp = 0
                            raw_time = None
                            time_explicit = False

                            time_candidate = None
                            for val in [v_col7, v_col6, v_col5]:
                                if val is not None and isinstance(val, (datetime, time, timedelta)):
                                    time_candidate = val
                                    break
                                if val is not None and (":" in str(val) or "day" in str(val).lower()):
                                    time_candidate = str(val).strip()
                                    break

                            if time_candidate is not None:
                                raw_time = time_candidate
                                time_explicit = True
                                num_cands = [clean_val_num(x, 0.0) for x in [v_col6, v_col5] if x != time_candidate and x is not None]
                                for n in num_cands:
                                    if 0 < n <= 82 and float(n).is_integer():
                                        gp = int(n)
                                        break
                            else:
                                raw_time = v_col7
                                time_explicit = (v_col7 is not None and str(v_col7).strip() != "")
                                gp = int(round(clean_val_num(v_col6, 0))) or int(round(clean_val_num(v_col5, 0)))

                            if gp <= 0:
                                gp = db_meta.get("games_played", 0)

                            sec = parse_time_to_seconds(raw_time, default_sec=0)
                            if sec == 0 and not time_explicit and db_meta.get("mpg", 0) > 0:
                                db_mpg = db_meta["mpg"]
                                sec = int(round(db_mpg * 60))
                                mins_str = f"{int(db_mpg)}:{int(round((db_mpg % 1) * 60)) % 60:02d}"
                            else:
                                mins_str = f"{sec // 60:02d}:{sec % 60:02d}" if sec > 0 else "00:00"

                            pts = clean_val_num(ws.cell(row=r, column=8).value, 0.0)
                            fgm = clean_val_num(ws.cell(row=r, column=9).value, 0.0)
                            fga = clean_val_num(ws.cell(row=r, column=10).value, 0.0)
                            p3m = clean_val_num(ws.cell(row=r, column=15).value, 0.0)
                            p3a = clean_val_num(ws.cell(row=r, column=16).value, 0.0)
                            ftm = clean_val_num(ws.cell(row=r, column=18).value, 0.0)
                            fta = clean_val_num(ws.cell(row=r, column=19).value, 0.0)
                            orb = clean_val_num(ws.cell(row=r, column=21).value, 0.0)
                            drb = clean_val_num(ws.cell(row=r, column=22).value, 0.0)
                            reb = clean_val_num(ws.cell(row=r, column=23).value, 0.0)
                            ast = clean_val_num(ws.cell(row=r, column=24).value, 0.0)
                            stl = clean_val_num(ws.cell(row=r, column=25).value, 0.0)
                            blk = clean_val_num(ws.cell(row=r, column=26).value, 0.0)
                            tov = clean_val_num(ws.cell(row=r, column=27).value, 0.0)
                            pf = clean_val_num(ws.cell(row=r, column=28).value, 0.0)
                            pm = round(clean_val_num(ws.cell(row=r, column=30).value, 0.0), 1)

                            efg_100 = normalize_pct(ws.cell(row=r, column=31).value, 0.0, scale_to_100=True)
                            ts_100 = normalize_pct(ws.cell(row=r, column=32).value, 0.0, scale_to_100=True)
                            reb_contrib = (0.7 * orb + 0.3 * drb) if (orb > 0 or drb > 0 or reb == 0) else (0.4 * reb)
                            gmsc_val = round(
                                pts + 0.4 * fgm - 0.7 * fga - 0.4 * max(0.0, fta - ftm)
                                + reb_contrib + stl + 0.7 * ast + 0.7 * blk - 0.4 * pf - tov,
                                1,
                            )

                            p_ortg, p_drtg, p_netrtg = _read_excel_rtg(ws, r, rtg_cols)

                            jersey_num = str(ws.cell(row=r, column=1).value or "").replace(".0", "").strip()
                            if not jersey_num and db_meta.get("jersey_number"):
                                jersey_num = db_meta["jersey_number"]

                            pos = str(ws.cell(row=r, column=4).value or "").strip()
                            if not pos and db_meta.get("position"):
                                pos = db_meta["position"]

                            ident = str(ws.cell(row=r, column=3).value or "").strip()
                            if not ident or ident.lower() == "none":
                                ident = db_meta.get("identity", "本土")

                            excel_players.append({
                                "id": r,
                                "player_name": clean_name,
                                "jersey_number": jersey_num,
                                "identity": ident,
                                "position": pos,
                                "is_starter": bool(len(excel_players) < 5),
                                "games_played": gp,
                                "minutes": mins_str,
                                "seconds": sec,
                                "pts": pts,
                                "fgm": fgm,
                                "fga": fga,
                                "tpm": p3m,
                                "tpa": p3a,
                                "ftm": ftm,
                                "fta": fta,
                                "orb": orb,
                                "drb": drb,
                                "reb": reb,
                                "ast": ast,
                                "stl": stl,
                                "blk": blk,
                                "tov": tov,
                                "pf": pf,
                                "plus_minus": pm,
                                "efg_pct": round(efg_100 / 100.0, 3),
                                "ts_pct": round(ts_100 / 100.0, 3),
                                "usg_pct": 20.0 if sec > 0 else 0.0,
                                "gmsc": gmsc_val,
                                "ortg": p_ortg,
                                "drtg": p_drtg,
                                "netrtg": p_netrtg,
                            })

                        if excel_players:
                            return excel_players
        except Exception as e:
            print(f"直讀 Excel 球隊平均數據失敗: {e}")

    with db_session() as conn:
        cur = conn.cursor()
        cur.execute("""
            SELECT * FROM player_stats
            WHERE team_name LIKE ? AND season_stage = ?
            ORDER BY mpg DESC, gmsc DESC
        """, (f"%{clean_team}%", stage))
        rows = cur.fetchall()

        if not rows:
            cur.execute("""
                SELECT * FROM player_stats
                WHERE team_name LIKE ?
                ORDER BY season_stage DESC, mpg DESC, gmsc DESC
            """, (f"%{clean_team}%",))
            rows = cur.fetchall()

    players = []
    seen_names = set()
    for idx, r in enumerate(rows):
        p_name = r["player_name"]
        if p_name in seen_names:
            continue
        seen_names.add(p_name)

        mpg = max(0.0, round(clean_val_num(r["mpg"], 0.0), 1))
        ppg = max(0.0, round(clean_val_num(r["ppg"], 0.0), 1))
        rpg = max(0.0, round(clean_val_num(r["rpg"], 0.0), 1))
        apg = max(0.0, round(clean_val_num(r["apg"], 0.0), 1))
        spg = max(0.0, round(clean_val_num(r["spg"], 0.0), 1))
        bpg = max(0.0, round(clean_val_num(r["bpg"], 0.0), 1))
        gmsc = round(clean_val_num(r["gmsc"], 0.0), 1)

        disp_ts = normalize_pct(r["ts_pct"], 0.0, scale_to_100=True)
        disp_usg = normalize_pct(r["usg_pct"], 0.0, scale_to_100=True)
        disp_efg = normalize_pct(r["efg_pct"], 0.0, scale_to_100=True)

        players.append({
            "id": r["id"],
            "player_name": p_name,
            "jersey_number": r["jersey_number"] or "",
            "identity": r["identity"] or "本土",
            "is_starter": bool(len(players) < 5),
            "games_played": int(r["games_played"] or 0),
            "minutes": f"{int(mpg)}:{int(round((mpg % 1) * 60)) % 60:02d}" if mpg else "00:00",
            "seconds": int(round(mpg * 60)),
            "pts": ppg,
            "fgm": round(ppg * 0.38, 1),
            "fga": round(ppg * 0.85, 1),
            "tpm": round(ppg * 0.15, 1),
            "tpa": round(ppg * 0.42, 1),
            "ftm": round(ppg * 0.12, 1),
            "fta": round(ppg * 0.16, 1),
            "orb": round(rpg * 0.3, 1),
            "drb": round(rpg * 0.7, 1),
            "reb": rpg,
            "ast": apg,
            "stl": spg,
            "blk": bpg,
            "tov": 1.5 if mpg > 0 else 0.0,
            "pf": 2.0 if mpg > 0 else 0.0,
            "plus_minus": 0.0,
            "efg_pct": round(disp_efg / 100.0, 3),
            "ts_pct": round(disp_ts / 100.0, 3),
            "usg_pct": disp_usg,
            "gmsc": gmsc,
            "ortg": None,
            "drtg": None,
            "netrtg": None,
        })
    return players


@router.get("/matchup/playbooks", summary="取得對賽模擬器 2 攻 2 守正規戰術庫 (嚴格過濾髒資料)")
def get_matchup_playbooks(
    response: Response,
    home_team: str = Query(..., description="主隊名稱"),
    away_team: str = Query(..., description="客隊名稱"),
    if_none_match: Optional[str] = Header(default=None, alias="If-None-Match"),
):
    from app.services.playbook_sanitizer import filter_clean_playbook_list

    version_hash = get_data_version_hash()
    not_modified = apply_versioned_etag(response, version_hash, if_none_match)
    if not_modified is not None:
        return not_modified

    home_std = normalize_team_name(home_team)
    away_std = normalize_team_name(away_team)

    library: Dict[str, Any] = {}
    for cand in (
        BACKEND_DIR / "data" / "weekly_previews" / "team_playbook_library.json",
        PROJECT_ROOT / "frontend" / "public" / "weekly_previews" / "team_playbook_library.json",
    ):
        if cand.exists():
            try:
                library = json.loads(cand.read_text(encoding="utf-8"))
                break
            except Exception:
                continue

    def _pick_two(team_name: str, side: str, slot_key: str, label: str, offense_team: str) -> List[Dict[str, Any]]:
        bucket = library.get(team_name) or library.get(team_team_fallback(team_name, library), {})
        raw_list = bucket.get(side, []) if isinstance(bucket, dict) else []
        # 優先取具完整 tags 的正規戰術庫資料（嚴格上限 2 套）
        picked = filter_clean_playbook_list(
            raw_list,
            limit=2,
            require_tags=True,
            strip_clip_info=True,
            default_side=side,
        )
        if len(picked) < 2:
            # 僅當不足 2 套時，才以無 tags 限制但仍通過 Schema 驗證的正規模板補齊至 2 套
            extra = filter_clean_playbook_list(
                raw_list,
                limit=2,
                require_tags=False,
                strip_clip_info=True,
                default_side=side,
            )
            seen = {x["playName"] for x in picked}
            for item in extra:
                if item["playName"] not in seen:
                    picked.append(item)
                    seen.add(item["playName"])
                if len(picked) >= 2:
                    break

        out: List[Dict[str, Any]] = []
        for item in picked[:2]:
            item["key"] = slot_key
            item["label"] = label
            item["offenseTeam"] = offense_team
            out.append(item)
        return out

    def team_team_fallback(target: str, lib: Dict[str, Any]) -> str:
        for k in lib.keys():
            if normalize_team_name(k) == target:
                return k
        return target

    return {
        "home_team": home_std,
        "away_team": away_std,
        "variants": {
            "home_offense": _pick_two(home_std, "offense", "home_offense", "主隊進攻破解", "home"),
            "away_counter": _pick_two(away_std, "defense", "away_counter", "客隊防守反制", "home"),
            "away_offense": _pick_two(away_std, "offense", "away_offense", "客隊進攻破解", "away"),
            "home_counter": _pick_two(home_std, "defense", "home_counter", "主隊防守反制", "away"),
        },
    }


@router.get("/teams/{team_name}/players", summary="取得指定球隊之完整進階球員 Box Score")
def get_team_players(team_name: str, stage: str = Query("2026-2027 例行賽")):
    return _fetch_team_players(team_name, stage)


_PBP_CACHE: Dict[Any, Any] = {}


def clear_pbp_cache() -> None:
    _PBP_CACHE.clear()


register_clear_callback(clear_pbp_cache)


def warmup_player_caches() -> None:
    """背景預熱當季 (2026-2027 例行賽) 的球員進階數據與 PBP 快取；歷史賽季採按需載入。"""
    try:
        _fetch_advanced_players(DEFAULT_PBP_STAGE)
    except Exception:
        pass
    try:
        load_pbp_stage_data(DEFAULT_PBP_STAGE)
    except Exception:
        pass


register_warmup_callback(warmup_player_caches)


@router.get("/teams/{team_name}/pbp", summary="取得球隊 PBP 陣容與 On/Off 數據")
def get_team_pbp(
    response: Response,
    team_name: str,
    stage: str = Query("2026-2027 例行賽"),
    exclude_garbage_time: bool = Query(False, description="是否排除垃圾時間 (Q4 分差 >= 20)"),
):
    if not any(team_name.strip() in aliases for aliases in TEAM_ALIASES_MAP.values()):
        raise HTTPException(status_code=404, detail="找不到該球隊")
    response.headers["Cache-Control"] = "public, max-age=300, stale-while-revalidate=600"
    _xl = _find_team_excel_file(STAGE_FOLDER_MAP.get(stage, "season2026"), team_name)
    try:
        _mtime = _xl.stat().st_mtime if _xl else 0
    except OSError:
        _mtime = 0
    _pbp_json = get_pbp_stage_json_path(stage)
    try:
        _pbp_mtime = _pbp_json.stat().st_mtime if _pbp_json else 0
    except OSError:
        _pbp_mtime = 0
    try:
        _db_mtime = DB_PATH.stat().st_mtime if DB_PATH.exists() else 0
    except OSError:
        _db_mtime = 0
    cache_key = (stage, team_name, exclude_garbage_time, _mtime, _pbp_mtime, _db_mtime)
    cached = _PBP_CACHE.get(cache_key)
    if cached is not None:
        return cached
    result = _build_team_pbp(team_name, stage, exclude_garbage_time=exclude_garbage_time)
    _PBP_CACHE[cache_key] = result
    return result


def _build_team_pbp(team_name: str, stage: str, exclude_garbage_time: bool = False):
    players = _fetch_team_players(team_name, stage)
    std_team = normalize_team_name(team_name)

    stage_block = load_pbp_stage_data(stage)
    team_entry = stage_block.get("teams", {}).get(std_team)
    if team_entry:
        mode_key = "non_garbage" if exclude_garbage_time else "all"
        mode_data = team_entry.get(mode_key) or team_entry.get("all") or {}
        on_off_players = mode_data.get("on_off_players", [])
        five_man_lineups = mode_data.get("five_man_lineups", [])
        foreign_duos = [
            {**d, "features_and_advice": d.get("features_and_advice", "")}
            for d in mode_data.get("foreign_duos", [])
        ]
        return {
            "team_name": team_name,
            "stage": stage,
            "exclude_garbage_time": exclude_garbage_time,
            "garbage_time_filter_supported": True,
            "data_limitation_note": "已啟用官方逐球文字直播 (Broadcasts PBP) 真實精算；支援動態過濾垃圾時間 (Q4 最後 5 分鐘且分差 >= 20 分)。",
            "on_off_players": on_off_players,
            "wowy_players": on_off_players,
            "five_man_lineups": five_man_lineups,
            "foreign_duos": foreign_duos,
            "player_boxscore": players,
            "player_stats": players,
        }

    season_folder = STAGE_FOLDER_MAP.get(stage, "season2026")
    team_excel = _find_team_excel_file(season_folder, team_name)
    # 歷史賽季忠實讀取 Excel 精算結果，不使用任何估算公式或備援
    on_off_players = _parse_season_onoff_from_excel(team_excel)
    five_man_lineups, foreign_duos = _parse_season_pbp_from_excel(team_excel)

    return {
        "team_name": team_name,
        "stage": stage,
        "exclude_garbage_time": False,
        "garbage_time_filter_supported": False,
        "data_limitation_note": "On/Off、五人陣容與雙洋將數據直接讀取 Excel 精算結果；無逐回合節數與即時比分，尚無法動態過濾垃圾時間。",
        "on_off_players": on_off_players,
        "wowy_players": on_off_players,
        "five_man_lineups": five_man_lineups,
        "foreign_duos": foreign_duos,
        "player_boxscore": players,
        "player_stats": players,
    }


def _extract_lineup_from_raw_json(
    resolved_sid: Optional[str],
    target_team: str,
    home_team: str,
    away_team: str,
    is_home: bool,
) -> tuple[list[str], list[str]]:
    """直接從 raw_game_stats/game_{sid}_stats.json 讀取先發與替補名單，若缺少先發標記則以 broadcasts.json Q1 反推。"""
    if not resolved_sid:
        return [], []

    raw_dirs = [
        BACKEND_DIR / "data" / "raw_game_stats",
        PROJECT_ROOT / "data" / "raw_game_stats",
        DATA_DIR / "raw_game_stats",
    ]
    raw_dir = next((d for d in raw_dirs if d.exists()), None)
    if not raw_dir:
        return [], []

    stats_path = raw_dir / f"game_{resolved_sid}_stats.json"
    starters: list[str] = []
    bench_candidates: list[tuple[float, str]] = []

    if stats_path.exists():
        try:
            data = json.loads(stats_path.read_text(encoding="utf-8"))
            json_home = normalize_team_name((data.get("home_team") or {}).get("name", ""))
            json_away = normalize_team_name((data.get("away_team") or {}).get("name", ""))
            norm_target = normalize_team_name(target_team)

            if json_home == norm_target:
                side_obj = data.get("home_team") or {}
            elif json_away == norm_target:
                side_obj = data.get("away_team") or {}
            else:
                side_obj = (data.get("home_team") if is_home else data.get("away_team")) or {}

            players_obj = side_obj.get("players") or {}
            items = players_obj.get("total", {}).values() if isinstance(players_obj, dict) else players_obj

            def _parse_mins(val) -> float:
                if isinstance(val, (int, float)):
                    return float(val)
                s = str(val or "").strip()
                if ":" in s:
                    parts = s.split(":")
                    try:
                        return int(parts[0]) * 60 + int(parts[1])
                    except Exception:
                        return 0.0
                try:
                    return float(s)
                except Exception:
                    return 0.0

            seen_names: set[str] = set()
            all_names_ordered: list[str] = []
            for p in items:
                if not isinstance(p, dict):
                    continue
                pname = str(p.get("name") or (p.get("player") or {}).get("name") or "").split(" ")[0].split("(")[0].strip()
                if not pname or pname in seen_names:
                    continue
                seen_names.add(pname)
                all_names_ordered.append(pname)
                if _is_starter_flag(p):
                    starters.append(pname)
                else:
                    bench_candidates.append((_parse_mins(p.get("time_on_court")), pname))

            # 若官方 JSON 缺少明確 starter 布林欄位，從 broadcasts.json 第一節開賽 5 人推算
            if len(starters) < 5:
                bcast_path = raw_dir / f"game_{resolved_sid}_broadcasts.json"
                fb = _extract_starters_from_broadcasts(bcast_path, home_team, away_team)
                fb_set = fb["home_starters"] if is_home else fb["away_starters"]
                for s in all_names_ordered:
                    if s in fb_set and s not in starters:
                        starters.append(s)
                for s in fb_set:
                    if s not in starters:
                        starters.append(s)

            # 最終容錯：若仍不滿 5 人，依上場時間補齊至 5 人
            if len(starters) < 5 and bench_candidates:
                bench_candidates.sort(key=lambda x: -x[0])
                for _, pname in bench_candidates:
                    if pname not in starters:
                        starters.append(pname)
                    if len(starters) >= 5:
                        break

            starter_set = set(starters[:5])
            bench_candidates.sort(key=lambda x: -x[0])
            bench = [pname for _, pname in bench_candidates if pname not in starter_set]
            return starters[:5], bench[:9]
        except Exception as e:
            print(f"從 Raw JSON 解析陣容失敗 ({stats_path.name}): {e}")

    # 若連 stats.json 都沒有，嘗試直接從 broadcasts.json 推算先發
    bcast_path = raw_dir / f"game_{resolved_sid}_broadcasts.json"
    if bcast_path.exists():
        fb = _extract_starters_from_broadcasts(bcast_path, home_team, away_team)
        fb_set = fb["home_starters"] if is_home else fb["away_starters"]
        if fb_set:
            return list(fb_set)[:5], []

    return [], []


@router.get("/teams/last-lineup", summary="取得球隊上一場真實出賽先發與登錄名單")
def get_team_last_lineup(
    team: str = Query(..., description="球隊名稱，例如：新北國王"),
    stage: str = Query("2026-2027 例行賽")
):
    clean_team = team.strip()
    if not clean_team:
        raise HTTPException(status_code=400, detail="team 參數不可為空")

    norm_team = normalize_team_name(clean_team)
    keywords = get_team_search_keywords(clean_team)
    if norm_team not in keywords:
        keywords = [norm_team] + list(keywords)

    like_clauses = " OR ".join(["home_team LIKE ? OR away_team LIKE ?" for _ in keywords])
    params: list = []
    for kw in keywords:
        params.extend([f"%{kw}%", f"%{kw}%"])
    params.append(stage)

    with db_session() as conn:
        cur = conn.cursor()
        cur.execute(f"""
            SELECT id, schedule_id, home_team, away_team, stage, date
            FROM games
            WHERE ({like_clauses})
              AND stage = ?
              AND (COALESCE(home_score, 0) > 0 OR COALESCE(away_score, 0) > 0)
            ORDER BY date DESC, COALESCE(schedule_id, 0) DESC, id DESC
            LIMIT 1
        """, tuple(params))
        g = cur.fetchone()

    if not g:
        return {"starters": [], "bench": []}

    game_id = g["id"]
    schedule_id = g["schedule_id"]
    h_team = normalize_team_name(g["home_team"])
    a_team = normalize_team_name(g["away_team"])
    is_home = (norm_team == h_team) or any(kw in h_team for kw in keywords)

    resolved_sid = _resolve_raw_stats_schedule_id(game_id, h_team, a_team, schedule_id=schedule_id)
    starters, bench = _extract_lineup_from_raw_json(resolved_sid, norm_team, h_team, a_team, is_home)
    if len(starters) == 5:
        return {"starters": starters, "bench": bench}

    # 備援：若無 Raw JSON，退回舊有 Excel / PBP 邏輯
    off_starters = _get_official_starting_players(game_id, h_team, a_team, schedule_id=schedule_id)
    target_starters_set = off_starters["home_starters"] if is_home else off_starters["away_starters"]

    season_folder = STAGE_FOLDER_MAP.get(stage, "season2026")
    team_excel = _find_team_excel_file(season_folder, team)
    gid_match = re.search(r"(G\d+)", str(game_id), re.IGNORECASE)
    game_code = gid_match.group(1).upper() if gid_match else str(game_id)

    box, _, _, _ = _parse_real_excel_game(team_excel, game_code)

    if box:
        for p in box:
            pname = p["player_name"].split(" ")[0].split("(")[0].strip()
            if pname in target_starters_set and pname not in starters:
                starters.append(pname)
            elif pname not in starters and pname not in bench:
                bench.append(pname)

    if len(starters) < 5:
        all_pnames = [p["player_name"].split(" ")[0].split("(")[0].strip() for p in box] if box else []
        for s in target_starters_set:
            if s not in starters and (not all_pnames or s in all_pnames):
                starters.append(s)

    return {"starters": starters[:5], "bench": bench[:9]}


# =====================================================================
# 本週比賽有趣預測 (AI 深度球探報告：讀取本地快取 & 受保護生成端點)
# =====================================================================

class GenerateWeeklyPreviewRequest(BaseModel):
    home_team: str
    away_team: str
    game_date: str
    game_label: str = "本週焦點大戰"
    extra_notes: Optional[str] = None
    admin_secret: Optional[str] = None
    model_name: Optional[str] = None


@router.get("/weekly-previews", summary="取得當前與已封存週報清單及指定歷史內容 (零 API 消耗)")
def get_weekly_previews_list(
    id: Optional[int] = Query(default=None, description="指定欲查詢的週報存檔 ID"),
    archive_id: Optional[int] = Query(default=None, description="指定欲查詢的歷史週報存檔 ID (別名)"),
):
    from app.services.weekly_preview_archive import get_weekly_previews_overview
    target_id = id if id is not None else archive_id
    return get_weekly_previews_overview(preview_id=target_id)


@router.get("/weekly-previews/injuries", summary="掃描 Excel 傷兵名單工作表並回傳兩隊賽前傷兵狀態")
def get_weekly_preview_injuries(
    home: str = Query(..., description="主隊名稱"),
    away: str = Query(..., description="客隊名稱"),
):
    from app.services.scouting_generator import get_excel_injuries
    home_std = normalize_team_name(home)
    away_std = normalize_team_name(away)
    return get_excel_injuries(home_std, away_std)


@router.get("/weekly-previews/{slug}", summary="取得單場本週比賽深度球探報告完整 JSON (零 API 消耗)")
def get_weekly_preview_detail(
    slug: str,
    archive_id: Optional[int] = Query(default=None, description="指定歷史週報存檔 ID"),
):
    from app.services.scouting_generator import get_saved_preview
    report = get_saved_preview(slug, preview_id=archive_id)
    if not report:
        raise HTTPException(status_code=404, detail=f"找不到週報：{slug}")
    return report


_PREVIEW_GENERATION_JOBS: Dict[str, Dict[str, Any]] = {}
_PREVIEW_GENERATION_JOBS_LOCK = threading.Lock()
_MAX_PREVIEW_JOBS = 50


def _prune_old_preview_jobs_locked() -> None:
    """清理過多或過期的已完成任務，避免記憶體無限累積（需在鎖內呼叫）"""
    if len(_PREVIEW_GENERATION_JOBS) <= _MAX_PREVIEW_JOBS:
        return
    finished = [
        (jid, job.get("finished_at") or job.get("started_at") or 0.0)
        for jid, job in _PREVIEW_GENERATION_JOBS.items()
        if job.get("status") in ("completed", "failed")
    ]
    finished.sort(key=lambda x: x[1])
    to_remove = len(_PREVIEW_GENERATION_JOBS) - _MAX_PREVIEW_JOBS
    for jid, _ in finished[:to_remove]:
        _PREVIEW_GENERATION_JOBS.pop(jid, None)


def _run_weekly_preview_job(
    job_id: str,
    home_team: str,
    away_team: str,
    game_date: str,
    game_label: str,
    extra_notes: Optional[str],
    model_name: Optional[str],
) -> None:
    from app.services.scouting_generator import generate_weekly_preview
    from app.services.github_sync import sync_changes_to_github

    try:
        report = generate_weekly_preview(
            home_team=home_team,
            away_team=away_team,
            game_date=game_date,
            game_label=game_label,
            extra_notes=extra_notes,
            model_name=model_name,
        )
        clear_all_data_caches(re_warmup=False)
        result_payload = report.model_dump(by_alias=True)
        sync_res = sync_changes_to_github(
            f"chore(weekly): generate preview {report.slug}"
        )
        print(f"[_run_weekly_preview_job] slug={report.slug} github_sync={sync_res}", flush=True)
        result_payload["github_sync"] = sync_res
        with _PREVIEW_GENERATION_JOBS_LOCK:
            if job_id in _PREVIEW_GENERATION_JOBS:
                _PREVIEW_GENERATION_JOBS[job_id].update(
                    {
                        "status": "completed",
                        "result": result_payload,
                        "error": None,
                        "finished_at": _time.time(),
                    }
                )
            _prune_old_preview_jobs_locked()
    except Exception as e:
        import traceback
        traceback.print_exc()
        with _PREVIEW_GENERATION_JOBS_LOCK:
            if job_id in _PREVIEW_GENERATION_JOBS:
                _PREVIEW_GENERATION_JOBS[job_id].update(
                    {
                        "status": "failed",
                        "error": f"Gemini 生成球探報告失敗：{e}",
                        "finished_at": _time.time(),
                    }
                )
            _prune_old_preview_jobs_locked()


@router.post("/weekly-previews/generate", status_code=202, summary="管理員觸發 Gemini 非同步生成本週深度球探報告")
def create_weekly_preview(
    req: GenerateWeeklyPreviewRequest,
    background_tasks: BackgroundTasks,
    x_admin_secret: Optional[str] = Header(default=None, alias="X-Admin-Secret"),
):
    expected_secret = os.getenv("ADMIN_SECRET", "").strip()
    if not expected_secret:
        raise HTTPException(
            status_code=503,
            detail="伺服器尚未設定 ADMIN_SECRET 環境變數，已鎖定生成端點以保護 API 額度。",
        )

    provided_secret = (x_admin_secret or req.admin_secret or "").strip()
    if not provided_secret or provided_secret != expected_secret:
        raise HTTPException(status_code=403, detail="管理員密碼驗證失敗 (Invalid ADMIN_SECRET)。")

    home_std = normalize_team_name(req.home_team)
    away_std = normalize_team_name(req.away_team)
    if home_std == away_std:
        raise HTTPException(status_code=400, detail="主隊與客隊不可為同一支球隊。")

    job_id = uuid.uuid4().hex[:12]
    with _PREVIEW_GENERATION_JOBS_LOCK:
        _PREVIEW_GENERATION_JOBS[job_id] = {
            "job_id": job_id,
            "status": "running",
            "error": None,
            "result": None,
            "started_at": _time.time(),
            "finished_at": None,
        }
        _prune_old_preview_jobs_locked()
    background_tasks.add_task(
        _run_weekly_preview_job,
        job_id,
        home_std,
        away_std,
        req.game_date,
        req.game_label,
        req.extra_notes,
        req.model_name,
    )
    return {"job_id": job_id, "status": "running"}


@router.get("/weekly-previews/jobs/{job_id}", summary="查詢賽前報告非同步生成任務狀態")
def get_weekly_preview_job_status(job_id: str):
    with _PREVIEW_GENERATION_JOBS_LOCK:
        job = _PREVIEW_GENERATION_JOBS.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="找不到該生成任務（job_id 不存在或後端已重啟）。")
        job_copy = dict(job)
    end_ts = job_copy["finished_at"] if job_copy["finished_at"] is not None else _time.time()
    elapsed_seconds = max(0, int(round(end_ts - job_copy["started_at"])))
    return {
        "job_id": job_copy["job_id"],
        "status": job_copy["status"],
        "elapsed_seconds": elapsed_seconds,
        "error": job_copy["error"],
        "result": job_copy["result"],
    }


class ImportWeeklyPreviewJsonRequest(BaseModel):
    home_team: str
    away_team: str
    game_date: str
    game_label: str = "本週焦點大戰"
    raw_json: str
    model_used: str = "manual-json-import"
    admin_secret: Optional[str] = None


@router.post("/weekly-previews/build-prompt", summary="管理員組裝含真實數據與確認傷兵之完整 Prompt 字串")
def build_weekly_preview_prompt_endpoint(
    req: GenerateWeeklyPreviewRequest,
    x_admin_secret: Optional[str] = Header(default=None, alias="X-Admin-Secret"),
):
    _require_admin_secret((x_admin_secret or req.admin_secret or "").strip() or None)
    home_std = normalize_team_name(req.home_team)
    away_std = normalize_team_name(req.away_team)
    if home_std == away_std:
        raise HTTPException(status_code=400, detail="主隊與客隊不可為同一支球隊。")

    from app.services.scouting_generator import build_weekly_preview_prompt

    return build_weekly_preview_prompt(
        home_team=home_std,
        away_team=away_std,
        game_date=req.game_date,
        game_label=req.game_label,
        extra_notes=req.extra_notes,
    )


@router.post("/weekly-previews/import-json", summary="管理員手動貼上 JSON 匯入發布週預測報告")
def import_weekly_preview_json_endpoint(
    req: ImportWeeklyPreviewJsonRequest,
    x_admin_secret: Optional[str] = Header(default=None, alias="X-Admin-Secret"),
):
    _require_admin_secret((x_admin_secret or req.admin_secret or "").strip() or None)
    home_std = normalize_team_name(req.home_team)
    away_std = normalize_team_name(req.away_team)
    if home_std == away_std:
        raise HTTPException(status_code=400, detail="主隊與客隊不可為同一支球隊。")
    if not (req.raw_json or "").strip():
        raise HTTPException(status_code=400, detail="請貼上有效的 JSON 內容。")

    from app.services.scouting_generator import import_weekly_preview_json
    from app.services.github_sync import sync_changes_to_github

    try:
        report = import_weekly_preview_json(
            home_team=home_std,
            away_team=away_std,
            game_date=req.game_date,
            game_label=req.game_label,
            raw_json_text=req.raw_json,
            model_used=req.model_used,
        )
        clear_all_data_caches(re_warmup=False)
        result_payload = report.model_dump(by_alias=True)
        result_payload["github_sync"] = sync_changes_to_github(
            f"chore(weekly): import preview {report.slug}"
        )
        return result_payload
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"JSON 解析或結構驗證失敗：{e}")


# =====================================================================
# 後台管理員驗證、傷兵名單 Excel 模板下載／上傳匯入與報告刪除
# =====================================================================

class AdminVerifyRequest(BaseModel):
    secret: str


def _require_admin_secret(provided: Optional[str]) -> None:
    expected = os.getenv("ADMIN_SECRET", "").strip()
    if not expected:
        raise HTTPException(
            status_code=503,
            detail="伺服器尚未設定 ADMIN_SECRET 環境變數。",
        )
    if not provided or provided.strip() != expected:
        raise HTTPException(status_code=401, detail="管理員密碼驗證失敗。")


@router.post("/admin/verify", summary="驗證管理員密碼 (ADMIN_SECRET)")
def verify_admin_secret(req: AdminVerifyRequest):
    _require_admin_secret(req.secret)
    return {"status": "ok", "verified": True}


@router.get("/admin/injury-template", summary="下載傷兵名單標準 Excel 模板 (tpbl_injury_template.xlsx)")
def download_injury_template():
    from app.services.scouting_generator import build_injury_template_bytes
    content = build_injury_template_bytes()
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="tpbl_injury_template.xlsx"'},
    )


@router.post("/admin/upload-injuries", summary="上傳並解析傷兵名單 Excel (.xlsx)")
async def upload_injuries_excel(
    file: UploadFile = File(...),
    x_admin_secret: Optional[str] = Header(default=None, alias="X-Admin-Secret"),
):
    _require_admin_secret(x_admin_secret)
    if not file.filename or not file.filename.lower().endswith(".xlsx"):
        raise HTTPException(status_code=400, detail="請上傳 .xlsx 格式的 Excel 檔案。")
    from app.services.scouting_generator import parse_and_save_injuries_excel
    from app.services.github_sync import sync_changes_to_github
    raw_bytes = await file.read()
    try:
        items = parse_and_save_injuries_excel(raw_bytes)
        clear_all_data_caches(re_warmup=False)
        github_sync = sync_changes_to_github("chore(injuries): upload injury excel")
        return {"status": "ok", "count": len(items), "items": items, "github_sync": github_sync}
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"解析傷兵 Excel 失敗：{e}")


@router.get("/admin/injuries", summary="取得目前已匯入的全聯盟傷兵清單")
def list_admin_injuries(
    x_admin_secret: Optional[str] = Header(default=None, alias="X-Admin-Secret"),
):
    _require_admin_secret(x_admin_secret)
    from app.services.scouting_generator import get_all_injuries
    return {"items": get_all_injuries()}


@router.post("/admin/injuries/sync-official", summary="從 TPBL 官網同步最新傷兵名單")
def sync_official_injuries_endpoint(
    x_admin_secret: Optional[str] = Header(default=None, alias="X-Admin-Secret"),
):
    _require_admin_secret(x_admin_secret)
    from app.services.scouting_generator import sync_official_injuries
    from app.services.github_sync import sync_changes_to_github
    try:
        result = sync_official_injuries()
        clear_all_data_caches(re_warmup=False)
        github_sync = sync_changes_to_github("chore(injuries): sync official injury report")
        return {
            "status": "ok",
            "count": result["count"],
            "items": result["items"],
            "report_name": result.get("report_name", ""),
            "synced_at": result.get("synced_at", ""),
            "source": result.get("source", ""),
            "github_sync": github_sync,
        }
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"同步 TPBL 官網傷兵名單失敗：{e}")


class ArchiveWeeklyPreviewRequest(BaseModel):
    action: Literal["archive", "unarchive"] = "archive"
    week_label: Optional[str] = None
    title: Optional[str] = None


@router.post("/admin/weekly-previews/{preview_id}/archive", summary="管理員一鍵封存或取消封存指定週報")
def archive_weekly_preview_endpoint(
    preview_id: int,
    req: Optional[ArchiveWeeklyPreviewRequest] = None,
    x_admin_secret: Optional[str] = Header(default=None, alias="X-Admin-Secret"),
):
    _require_admin_secret(x_admin_secret)
    from app.services.weekly_preview_archive import set_weekly_preview_archive_status
    from app.services.github_sync import sync_changes_to_github
    action = req.action if req else "archive"
    week_label = req.week_label if req else None
    title = req.title if req else None
    try:
        updated = set_weekly_preview_archive_status(
            preview_id=preview_id,
            action=action,
            week_label=week_label,
            title=title,
        )
        github_sync = sync_changes_to_github(f"chore(weekly): {action} preview {preview_id}")
        return {"status": "ok", "preview": updated, "github_sync": github_sync}
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/admin/weekly-previews/{preview_id}/unarchive", summary="管理員取消封存並設為當前顯示週報")
def unarchive_weekly_preview_endpoint(
    preview_id: int,
    x_admin_secret: Optional[str] = Header(default=None, alias="X-Admin-Secret"),
):
    _require_admin_secret(x_admin_secret)
    from app.services.weekly_preview_archive import set_weekly_preview_archive_status
    from app.services.github_sync import sync_changes_to_github
    try:
        updated = set_weekly_preview_archive_status(preview_id=preview_id, action="unarchive")
        github_sync = sync_changes_to_github(f"chore(weekly): unarchive preview {preview_id}")
        return {"status": "ok", "preview": updated, "github_sync": github_sync}
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.delete("/weekly-previews/{slug}", summary="管理員刪除指定週預測報告")
def delete_weekly_preview_endpoint(
    slug: str,
    x_admin_secret: Optional[str] = Header(default=None, alias="X-Admin-Secret"),
):
    _require_admin_secret(x_admin_secret)
    from app.services.scouting_generator import delete_weekly_preview
    from app.services.github_sync import sync_changes_to_github
    ok = delete_weekly_preview(slug)
    if not ok:
        raise HTTPException(status_code=404, detail=f"找不到報告：{slug}")
    clear_all_data_caches(re_warmup=False)
    github_sync = sync_changes_to_github(f"chore(weekly): delete preview {slug}")
    return {"status": "deleted", "slug": slug, "github_sync": github_sync}


@router.get("/admin/upcoming-schedule", summary="讀取近期尚未完賽的賽程清單並標註是否已生成週報")
def get_admin_upcoming_schedule(
    x_admin_secret: Optional[str] = Header(default=None, alias="X-Admin-Secret"),
):
    _require_admin_secret(x_admin_secret)
    from app.services.scouting_generator import get_upcoming_schedule
    return {"items": get_upcoming_schedule()}


@router.get("/admin/ping-gemini", summary="測試 GEMINI_API_KEY 連線狀態並動態列出可用模型")
def admin_ping_gemini(
    x_admin_secret: Optional[str] = Header(default=None, alias="X-Admin-Secret"),
):
    _require_admin_secret(x_admin_secret)
    from app.services.scouting_generator import ping_gemini_api
    return ping_gemini_api()


# =====================================================================
# 賽後一鍵硬數據同步 + AI 質化戰術短評生成管線
# =====================================================================

class PipelineUpdateStatsRequest(BaseModel):
    fetch_latest: bool = True
    game_ids: Optional[List[int]] = None
    preview_only: bool = True
    approved_game_ids: Optional[List[str]] = None


class PipelineStagingPublishRequest(BaseModel):
    approved_game_ids: List[str] = Field(default_factory=list)


class PipelineGenerateReviewsRequest(BaseModel):
    game_id: Union[int, str]
    model_name: str = ""
    action: Literal["preview", "commit"] = "preview"
    edited_payload: Optional[Dict[str, Any]] = None
    youtube_url: Optional[str] = None
    q1_tipoff_seconds: Optional[int] = None
    q3_tipoff_seconds: Optional[int] = None


class GameYoutubeSyncRequest(BaseModel):
    youtube_url: Optional[str] = None
    q1_tipoff_seconds: Optional[int] = None
    q3_tipoff_seconds: Optional[int] = None


def _get_recent_finished_games(limit: Optional[int] = None) -> List[Dict[str, Any]]:
    from app.services.playbook_generator import ensure_playbook_schema
    from app.services.scouting_generator import resolve_schedule_id_for_game

    pbp_data = load_pbp_stage_data(DEFAULT_PBP_STAGE)
    with db_session() as conn:
        ensure_playbook_schema(conn)
        cur = conn.cursor()
        sql = """
            SELECT id, schedule_id, stage, date, home_team, away_team, home_score, away_score, status,
                   youtube_url, q1_tipoff_seconds, q3_tipoff_seconds
            FROM games
            WHERE COALESCE(status, 'FINAL') LIKE 'FINAL%'
            ORDER BY date DESC, id DESC
        """
        if limit is not None:
            cur.execute(sql + " LIMIT ?", (limit,))
        else:
            cur.execute(sql)
        rows = [dict(r) for r in cur.fetchall()]

        review_counts: Dict[tuple, int] = {}
        try:
            cur.execute("SELECT stage, game_code, COUNT(*) AS cnt FROM game_matchups GROUP BY stage, game_code")
            for rr in cur.fetchall():
                review_counts[(rr["stage"], str(rr["game_code"]).upper())] = int(rr["cnt"] or 0)
        except Exception:
            pass

        playbook_counts: Dict[str, int] = {}
        try:
            cur.execute("SELECT source_game_id, COUNT(*) AS cnt FROM team_playbooks GROUP BY source_game_id")
            for pr in cur.fetchall():
                playbook_counts[str(pr["source_game_id"])] = int(pr["cnt"] or 0)
        except Exception:
            pass

    out: List[Dict[str, Any]] = []
    for r in rows:
        pbp_for_row = pbp_data if (not r.get("stage") or r.get("stage") == DEFAULT_PBP_STAGE) else None
        sid = resolve_schedule_id_for_game(r, pbp_for_row)
        gid_match = re.search(r"(G\d+)", str(r.get("id", "")), re.IGNORECASE)
        game_code = gid_match.group(1).upper() if gid_match else str(r.get("id", ""))
        pb_cnt = playbook_counts.get(str(r["id"]), 0)
        rev_cnt = review_counts.get((r["stage"], game_code), 0)
        out.append({
            "id": r["id"],
            "game_code": game_code,
            "schedule_id": sid,
            "stage": r["stage"],
            "date": r["date"],
            "home_team": r["home_team"],
            "away_team": r["away_team"],
            "home_score": r["home_score"],
            "away_score": r["away_score"],
            "youtube_url": r.get("youtube_url"),
            "q1_tipoff_seconds": r.get("q1_tipoff_seconds"),
            "q3_tipoff_seconds": r.get("q3_tipoff_seconds"),
            "has_reviews": rev_cnt > 0,
            "has_playbooks": pb_cnt > 0,
            "playbook_count": pb_cnt,
        })
    return out


def _detect_fetch_targets(game_ids: Optional[List[int]]) -> List[Dict[str, int]]:
    """決定要抓取的 (schedule_id, g_num) 清單"""
    raw_dir = BACKEND_DIR / "data" / "raw_game_stats"
    raw_dir.mkdir(parents=True, exist_ok=True)

    sched_map_by_sid: Dict[int, int] = {}
    for cand in (
        DATA_DIR / "season2026" / "upcoming_schedule.json",
        BACKEND_DIR / "data" / "season2026" / "upcoming_schedule.json",
    ):
        if cand.exists():
            try:
                items = json.loads(cand.read_text(encoding="utf-8"))
                for it in items:
                    oid = it.get("official_id")
                    gm = re.search(r"G(\d+)", str(it.get("game_id", "")), re.IGNORECASE)
                    if oid and gm:
                        sched_map_by_sid[int(oid)] = int(gm.group(1))
                break
            except Exception:
                pass

    if game_ids:
        return [{"sid": int(sid), "g_num": sched_map_by_sid.get(int(sid), 1)} for sid in game_ids]

    # 自動偵測：找出 upcoming_schedule.json 中日期 <= 今天且缺少 stats 或 broadcasts 的場次，外加 max_existing + 1..2
    today_str = datetime.now().strftime("%Y-%m-%d")
    targets: List[Dict[str, int]] = []
    seen_sids = set()

    for cand in (
        DATA_DIR / "season2026" / "upcoming_schedule.json",
        BACKEND_DIR / "data" / "season2026" / "upcoming_schedule.json",
    ):
        if cand.exists():
            try:
                items = json.loads(cand.read_text(encoding="utf-8"))
                for it in items:
                    oid = it.get("official_id")
                    gdate = str(it.get("date", ""))[:10]
                    if not oid or not gdate or gdate > today_str:
                        continue
                    sid = int(oid)
                    stats_p = raw_dir / f"game_{sid}_stats.json"
                    bcast_p = raw_dir / f"game_{sid}_broadcasts.json"
                    if not (stats_p.exists() and stats_p.stat().st_size > 500 and bcast_p.exists() and bcast_p.stat().st_size > 500):
                        if sid not in seen_sids:
                            seen_sids.add(sid)
                            targets.append({"sid": sid, "g_num": sched_map_by_sid.get(sid, 1)})
                break
            except Exception:
                pass

    if not targets:
        existing_sids = []
        for f in raw_dir.glob("game_*_stats.json"):
            m = re.search(r"game_(\d+)_stats\.json", f.name)
            if m:
                existing_sids.append(int(m.group(1)))
        max_sid = max(existing_sids) if existing_sids else 27557
        for offset in (1, 2):
            sid = max_sid + offset
            targets.append({"sid": sid, "g_num": sched_map_by_sid.get(sid, 1)})

    return targets


def _collect_missing_raw_files(recent_games: List[Dict[str, Any]], explicit_game_ids: Optional[List[int]]) -> List[str]:
    raw_dir = BACKEND_DIR / "data" / "raw_game_stats"
    missing: List[str] = []
    checked_sids = set()

    if explicit_game_ids:
        for sid in explicit_game_ids:
            checked_sids.add(int(sid))
            if not (raw_dir / f"game_{sid}_stats.json").exists():
                missing.append(f"指定場次 schedule_id={sid} 缺少 game_{sid}_stats.json")
            if not (raw_dir / f"game_{sid}_broadcasts.json").exists():
                missing.append(f"指定場次 schedule_id={sid} 缺少 game_{sid}_broadcasts.json")

    for g in recent_games:
        if g.get("stage") != "2026-2027 例行賽":
            continue
        sid = g.get("schedule_id")
        label = f"{g.get('game_code')} ({g.get('date')} {g.get('away_team')} vs {g.get('home_team')})"
        if not sid:
            missing.append(f"{label}: 無法對應官網 schedule_id，缺少 stats.json / broadcasts.json")
            continue
        if int(sid) in checked_sids:
            continue
        checked_sids.add(int(sid))
        if not (raw_dir / f"game_{sid}_stats.json").exists():
            missing.append(f"{label}: 缺少 game_{sid}_stats.json")
        if not (raw_dir / f"game_{sid}_broadcasts.json").exists():
            missing.append(f"{label}: 缺少 game_{sid}_broadcasts.json")

    return missing


@router.get("/admin/pipeline/recent-games", summary="取得資料庫最近已完賽賽事清單（供 AI 短評選單使用）")
def admin_pipeline_recent_games(
    limit: Optional[int] = Query(None, ge=1, le=1000),
    x_admin_secret: Optional[str] = Header(default=None, alias="X-Admin-Secret"),
):
    _require_admin_secret(x_admin_secret)
    return {"recent_games": _get_recent_finished_games(limit=limit)}


@router.post("/admin/pipeline/update-stats", summary="一鍵抓取官方數據、建庫並重算全站進階指標 JSON")
def admin_pipeline_update_stats(
    req: PipelineUpdateStatsRequest,
    x_admin_secret: Optional[str] = Header(default=None, alias="X-Admin-Secret"),
):
    _require_admin_secret(x_admin_secret)
    t0 = _time.time()
    log_chunks: List[str] = []
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}

    def _run_subprocess(label: str, cmd: List[str]) -> bool:
        log_chunks.append(f"▶ {label}\n$ {' '.join(cmd)}")
        proc = subprocess.run(
            cmd,
            cwd=str(BACKEND_DIR),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if proc.stdout:
            log_chunks.append(proc.stdout.strip())
        if proc.stderr:
            log_chunks.append(f"[stderr]\n{proc.stderr.strip()}")
        if proc.returncode != 0:
            log_chunks.append(f"❌ 步驟失敗 (exit code={proc.returncode})，管線已中止。")
            return False
        log_chunks.append(f"✅ {label} 完成")
        return True

    if req.fetch_latest:
        targets = _detect_fetch_targets(req.game_ids)
        for t in targets:
            cmd = [
                sys.executable,
                str(BACKEND_DIR / "fetch_tpbl_boxscores.py"),
                str(t["sid"]),
                "-g",
                str(t["g_num"]),
                "-c",
                "1",
            ]
            if not req.game_ids:
                cmd.append("--skip-existing")
            ok = _run_subprocess(f"步驟 1：抓取官方數據 (schedule_id={t['sid']})", cmd)
            if not ok:
                recent_games = _get_recent_finished_games(10)
                return {
                    "status": "error",
                    "duration_sec": round(_time.time() - t0, 2),
                    "logs": "\n\n".join(log_chunks),
                    "missing_files": _collect_missing_raw_files(recent_games, req.game_ids),
                    "recent_games": recent_games,
                }

    build_cmd = [sys.executable, str(BACKEND_DIR / "build_db.py"), "--season", "season2026"]
    if req.preview_only:
        build_cmd.append("--staging")
    if req.approved_game_ids:
        build_cmd.extend(["--approved-games", ",".join(req.approved_game_ids)])

    step2_label = (
        "步驟 2：寫入 Staging 暫存資料庫並產生預覽 (build_db.py --staging)"
        if req.preview_only
        else "步驟 2：增量更新 SQLite 正式資料庫 (build_db.py --season season2026)"
    )
    if not _run_subprocess(step2_label, build_cmd):
        recent_games = _get_recent_finished_games(10)
        return {
            "status": "error",
            "duration_sec": round(_time.time() - t0, 2),
            "logs": "\n\n".join(log_chunks),
            "missing_files": _collect_missing_raw_files(recent_games, req.game_ids),
            "recent_games": recent_games,
        }

    update_cmd = [sys.executable, str(BACKEND_DIR / "update_all_stats.py")]
    if req.preview_only:
        update_cmd.append("--staging")
    step3_label = (
        "步驟 3：重算進階指標並輸出至 Staging 暫存區 (update_all_stats.py --staging)"
        if req.preview_only
        else "步驟 3：重算全站進階指標並同步至 frontend/public (update_all_stats.py)"
    )
    if not _run_subprocess(step3_label, update_cmd):
        recent_games = _get_recent_finished_games(10)
        return {
            "status": "error",
            "duration_sec": round(_time.time() - t0, 2),
            "logs": "\n\n".join(log_chunks),
            "missing_files": _collect_missing_raw_files(recent_games, req.game_ids),
            "recent_games": recent_games,
        }

    staging_preview = None
    github_sync: Dict[str, Any] = {
        "synced": False,
        "commit_sha": None,
        "skipped_reason": "staging_preview",
        "message": "Staging 預覽階段尚未正式發佈，略過 GitHub 同步",
        "files_synced": 0,
    }
    if req.preview_only:
        manifest_path = BACKEND_DIR / "data" / "staging" / "preview_manifest.json"
        if manifest_path.exists():
            try:
                staging_preview = json.loads(manifest_path.read_text(encoding="utf-8"))
            except Exception:
                staging_preview = None
        log_chunks.append("🧪 已完成 Staging 暫存預覽產出（尚未覆蓋正式資料庫與前台 JSON，等待人工確認發佈）")
    else:
        clear_all_data_caches(re_warmup=True)
        log_chunks.append("✅ 步驟 4：已清除並背景預熱後端記憶體快取 (clear_all_data_caches)")
        from app.services.github_sync import sync_changes_to_github
        github_sync = sync_changes_to_github("chore(pipeline): update stats")
        if github_sync.get("synced"):
            log_chunks.append(f"✅ 步驟 5：{github_sync['message']} (Commit: {github_sync.get('commit_sha')})")

    recent_games = _get_recent_finished_games(10)
    missing_files = _collect_missing_raw_files(recent_games, req.game_ids)

    return {
        "status": "ok",
        "preview_only": req.preview_only,
        "duration_sec": round(_time.time() - t0, 2),
        "logs": "\n\n".join(log_chunks),
        "missing_files": missing_files,
        "recent_games": recent_games,
        "staging_preview": staging_preview,
        "github_sync": github_sync,
    }


def _clear_staging_dir() -> None:
    import shutil
    staging_dir = BACKEND_DIR / "data" / "staging"
    if not staging_dir.exists():
        return
    for item in staging_dir.iterdir():
        try:
            if item.is_file():
                item.unlink()
            elif item.is_dir():
                shutil.rmtree(item, ignore_errors=True)
        except Exception:
            pass


@router.get("/admin/pipeline/staging-preview", summary="讀取目前 Staging 暫存預覽狀態")
def admin_pipeline_staging_preview(
    x_admin_secret: Optional[str] = Header(default=None, alias="X-Admin-Secret"),
):
    _require_admin_secret(x_admin_secret)
    manifest_path = BACKEND_DIR / "data" / "staging" / "preview_manifest.json"
    if not manifest_path.exists():
        return {"has_staging": False, "staging_preview": None}
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        return {"has_staging": True, "staging_preview": data}
    except Exception:
        return {"has_staging": False, "staging_preview": None}


@router.post("/admin/pipeline/staging-publish", summary="確認無誤，正式將 Staging 數據發佈上線")
def admin_pipeline_staging_publish(
    req: PipelineStagingPublishRequest,
    x_admin_secret: Optional[str] = Header(default=None, alias="X-Admin-Secret"),
):
    _require_admin_secret(x_admin_secret)
    t0 = _time.time()
    log_chunks: List[str] = []
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}

    def _run_pub_step(label: str, cmd: List[str]) -> bool:
        log_chunks.append(f"▶ {label}\n$ {' '.join(cmd)}")
        proc = subprocess.run(
            cmd,
            cwd=str(BACKEND_DIR),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if proc.stdout:
            log_chunks.append(proc.stdout.strip())
        if proc.stderr:
            log_chunks.append(f"[stderr]\n{proc.stderr.strip()}")
        if proc.returncode != 0:
            log_chunks.append(f"❌ 發佈失敗 (exit code={proc.returncode})")
            return False
        log_chunks.append(f"✅ {label} 完成")
        return True

    build_cmd = [sys.executable, str(BACKEND_DIR / "build_db.py"), "--season", "season2026"]
    if req.approved_game_ids:
        build_cmd.extend(["--approved-games", ",".join(req.approved_game_ids)])

    if not _run_pub_step("發佈步驟 1：正式寫入 SQLite 資料庫 (build_db.py)", build_cmd):
        return {"status": "error", "duration_sec": round(_time.time() - t0, 2), "logs": "\n\n".join(log_chunks)}

    if not _run_pub_step("發佈步驟 2：正式重算並覆蓋 frontend/public/*.json (update_all_stats.py)", [sys.executable, str(BACKEND_DIR / "update_all_stats.py")]):
        return {"status": "error", "duration_sec": round(_time.time() - t0, 2), "logs": "\n\n".join(log_chunks)}

    _clear_staging_dir()
    clear_all_data_caches(re_warmup=True)
    log_chunks.append("✅ 發佈步驟 3：已清空 Staging 暫存區並預熱後端記憶體快取")

    from app.services.github_sync import sync_changes_to_github
    github_sync = sync_changes_to_github("chore(pipeline): publish staging stats")
    if github_sync.get("synced"):
        log_chunks.append(f"✅ 發佈步驟 4：{github_sync['message']} (Commit: {github_sync.get('commit_sha')})")

    return {
        "status": "ok",
        "duration_sec": round(_time.time() - t0, 2),
        "logs": "\n\n".join(log_chunks),
        "recent_games": _get_recent_finished_games(10),
        "github_sync": github_sync,
    }


@router.post("/admin/pipeline/staging-discard", summary="捨棄本次 Staging 預覽（不影響線上正式數據）")
def admin_pipeline_staging_discard(
    x_admin_secret: Optional[str] = Header(default=None, alias="X-Admin-Secret"),
):
    _require_admin_secret(x_admin_secret)
    _clear_staging_dir()
    return {"status": "ok", "message": "已捨棄本次 Staging 預覽，線上正式資料庫與前台數據未受任何影響。"}


class HistoricalBatchUpdateRequest(BaseModel):
    seasons: List[str] = Field(default_factory=lambda: ["ALL"])
    sync_missing_raw: bool = True


@router.post("/admin/historical-batch-update", summary="歷史賽季批量數據更新（純數據重算，不消耗 AI Token）")
def admin_historical_batch_update(
    req: HistoricalBatchUpdateRequest,
    x_admin_secret: Optional[str] = Header(default=None, alias="X-Admin-Secret"),
):
    """
    針對選定歷史賽季依序執行：
    1. (選用) fetch_tpbl_boxscores.py --sync-missing-from-schedule <season>
    2. build_db.py --season <season> --tolerant-history
    3. update_all_stats.py --season <season>
    4. 清除後端記憶體快取
    嚴格不觸發任何 LLM 短評或 AI SVG 戰術板生成。
    """
    _require_admin_secret(x_admin_secret)
    import subprocess
    import sys
    import time as _time

    t0 = _time.time()
    all_history_seasons = [
        "season2024",
        "season2025",
        "playin2025",
        "playoff2025",
        "final20252026",
        "preseason2026",
    ]
    allowed_set = set(STAGE_FOLDER_MAP.values())
    if not req.seasons or "ALL" in req.seasons:
        targets = [s for s in all_history_seasons if (BACKEND_DIR / "data" / s / "schedule.json").exists()]
    else:
        targets = [s for s in req.seasons if s in allowed_set]

    if not targets:
        raise HTTPException(status_code=400, detail="未指定有效的歷史賽季資料夾")

    folder_to_stage = {v: k for k, v in STAGE_FOLDER_MAP.items()}
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"

    log_chunks: List[str] = []
    results: List[Dict[str, Any]] = []
    overall_ok = True

    def _run_cmd(label: str, cmd: List[str]) -> bool:
        log_chunks.append(f"▶ {label}\n$ {' '.join(cmd)}")
        proc = subprocess.run(
            cmd,
            cwd=str(BACKEND_DIR),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if proc.stdout:
            log_chunks.append(proc.stdout.strip())
        if proc.stderr:
            log_chunks.append(f"[stderr]\n{proc.stderr.strip()}")
        if proc.returncode != 0:
            log_chunks.append(f"❌ {label} 失敗 (exit code={proc.returncode})")
            return False
        log_chunks.append(f"✅ {label} 完成")
        return True

    for season in targets:
        stage_name = folder_to_stage.get(season, season)
        log_chunks.append("=" * 56 + f"\n📦 開始處理賽季：{season} ({stage_name})")
        step_ok = True

        if req.sync_missing_raw:
            step_ok = _run_cmd(
                f"[{season}] 補抓缺漏 Raw JSON",
                [sys.executable, str(BACKEND_DIR / "fetch_tpbl_boxscores.py"), "--sync-missing-from-schedule", season],
            )

        if step_ok:
            step_ok = _run_cmd(
                f"[{season}] 增量寫入資料庫 (tolerant-history)",
                [sys.executable, str(BACKEND_DIR / "build_db.py"), "--season", season, "--tolerant-history"],
            )

        if step_ok:
            step_ok = _run_cmd(
                f"[{season}] 重算多賽季進階指標 JSON",
                [sys.executable, str(BACKEND_DIR / "update_all_stats.py"), "--season", season],
            )

        games_cnt = 0
        players_cnt = 0
        try:
            conn = get_db_connection()
            try:
                games_cnt = conn.execute("SELECT COUNT(*) FROM games WHERE stage = ?", (stage_name,)).fetchone()[0]
                players_cnt = conn.execute("SELECT COUNT(*) FROM player_stats WHERE season_stage = ?", (stage_name,)).fetchone()[0]
            finally:
                conn.close()
        except Exception:
            pass

        if not step_ok:
            overall_ok = False
        results.append({
            "season": season,
            "stage": stage_name,
            "ok": step_ok,
            "games_count": games_cnt,
            "players_count": players_cnt,
        })

    clear_all_data_caches(re_warmup=True)
    log_chunks.append("✅ 已清除後端記憶體快取並完成預熱（全程未觸發任何 AI Token 消耗）")

    from app.services.github_sync import sync_changes_to_github
    github_sync = sync_changes_to_github(f"chore(history): batch update {','.join(targets)}")
    if github_sync.get("synced"):
        log_chunks.append(f"✅ {github_sync['message']} (Commit: {github_sync.get('commit_sha')})")

    return {
        "status": "ok" if overall_ok else "partial_error",
        "duration_sec": round(_time.time() - t0, 2),
        "results": results,
        "logs": "\n\n".join(log_chunks),
        "github_sync": github_sync,
    }


@router.post("/admin/pipeline/generate-reviews", summary="生成或寫入賽後 AI 質化戰術短評（單場 WOWY + 兩隊總評 + 全員賽季短評）")
def admin_pipeline_generate_reviews(
    req: PipelineGenerateReviewsRequest,
    x_admin_secret: Optional[str] = Header(default=None, alias="X-Admin-Secret"),
):
    _require_admin_secret(x_admin_secret)
    from app.services.scouting_generator import (
        PostGameDataMissingError,
        commit_post_game_reviews,
        generate_post_game_reviews,
    )
    from app.services.github_sync import sync_changes_to_github

    try:
        if req.action == "preview":
            preview_res = generate_post_game_reviews(
                req.game_id,
                model_name=req.model_name,
                youtube_url=req.youtube_url,
                q1_tipoff_seconds=req.q1_tipoff_seconds,
                q3_tipoff_seconds=req.q3_tipoff_seconds,
            )
            preview_res["github_sync"] = sync_changes_to_github(
                f"chore(tactical): generate playbooks {req.game_id}"
            )
            return preview_res

        # action == "commit"
        payload = req.edited_payload
        if payload is None:
            payload = generate_post_game_reviews(
                req.game_id,
                model_name=req.model_name,
                youtube_url=req.youtube_url,
                q1_tipoff_seconds=req.q1_tipoff_seconds,
                q3_tipoff_seconds=req.q3_tipoff_seconds,
            )
        result = commit_post_game_reviews(req.game_id, payload)
        clear_all_data_caches(re_warmup=False)
        result["github_sync"] = sync_changes_to_github(
            f"chore(reviews): commit post-game reviews {req.game_id}"
        )
        return result
    except PostGameDataMissingError as e:
        raise HTTPException(
            status_code=400,
            detail={
                "message": str(e),
                "missing_items": e.missing_items,
            },
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"{type(e).__name__}: {str(e)}")


@router.post("/admin/games/{game_id}/youtube-sync", summary="更新單場 YouTube 影片網址與 Q1 開球秒數，並重算該場戰術板跳轉秒數")
def admin_sync_game_youtube(
    game_id: str,
    req: GameYoutubeSyncRequest,
    x_admin_secret: Optional[str] = Header(default=None, alias="X-Admin-Secret"),
):
    _require_admin_secret(x_admin_secret)
    from app.services.playbook_generator import (
        RAW_GAME_STATS_DIR,
        ensure_playbook_schema,
        export_game_playbooks_to_json,
        fetch_game_playbooks,
        lookup_event_youtube_seconds,
    )
    from app.services.scouting_generator import resolve_game_record, resolve_schedule_id_for_game

    with db_session() as conn:
        ensure_playbook_schema(conn)
        game_row = resolve_game_record(conn, game_id)
        if not game_row:
            raise HTTPException(status_code=404, detail=f"找不到場次 {game_id}")

        pbp_data = load_pbp_stage_data(game_row.get("stage") or DEFAULT_PBP_STAGE)

        real_id = game_row["id"]
        clean_url = req.youtube_url.strip() if isinstance(req.youtube_url, str) and req.youtube_url.strip() else None
        tipoff_sec = req.q1_tipoff_seconds
        q3_tipoff_sec = req.q3_tipoff_seconds

        conn.execute(
            "UPDATE games SET youtube_url = ?, q1_tipoff_seconds = ?, q3_tipoff_seconds = ? WHERE id = ?",
            (clean_url, tipoff_sec, q3_tipoff_sec, real_id),
        )

        schedule_id = resolve_schedule_id_for_game(game_row, pbp_data)
        bcast_data: Dict[str, Any] = {}
        if schedule_id:
            bcast_path = RAW_GAME_STATS_DIR / f"game_{schedule_id}_broadcasts.json"
            if bcast_path.exists():
                try:
                    bcast_data = json.loads(bcast_path.read_text(encoding="utf-8"))
                except Exception:
                    bcast_data = {}

        cur = conn.cursor()
        cur.execute(
            "SELECT id, source_quarter, source_clock, svg_playbook_json FROM team_playbooks WHERE source_game_id = ?",
            (real_id,),
        )
        pb_rows = cur.fetchall()
        updated_count = 0
        for row in pb_rows:
            pb_id, q_str, clk_str, svg_raw = row["id"], row["source_quarter"], row["source_clock"], row["svg_playbook_json"]
            new_yt_sec = (
                lookup_event_youtube_seconds(
                    bcast_data,
                    tipoff_sec,
                    q_str,
                    clk_str,
                    q3_tipoff_seconds=q3_tipoff_sec,
                )
                if bcast_data and (tipoff_sec is not None or q3_tipoff_sec is not None)
                else None
            )
            try:
                svg_obj = json.loads(svg_raw)
                if isinstance(svg_obj, dict):
                    svg_obj["youtubeSeconds"] = new_yt_sec
                    if isinstance(svg_obj.get("relatedPlays"), list):
                        for rp in svg_obj["relatedPlays"]:
                            if isinstance(rp, dict) and rp.get("quarter") and rp.get("game_clock"):
                                rp["youtube_seconds"] = (
                                    lookup_event_youtube_seconds(
                                        bcast_data,
                                        tipoff_sec,
                                        str(rp["quarter"]),
                                        str(rp["game_clock"]),
                                        q3_tipoff_seconds=q3_tipoff_sec,
                                    )
                                    if bcast_data and (tipoff_sec is not None or q3_tipoff_sec is not None)
                                    else None
                                )
                    svg_raw = json.dumps(svg_obj, ensure_ascii=False)
            except Exception:
                pass
            cur.execute(
                "UPDATE team_playbooks SET youtube_seconds = ?, svg_playbook_json = ? WHERE id = ?",
                (new_yt_sec, svg_raw, pb_id),
            )
            updated_count += 1

        conn.commit()
        export_game_playbooks_to_json(conn, real_id)
        clear_all_data_caches(re_warmup=False)
        playbooks = fetch_game_playbooks(conn, real_id, normalize_team_name(game_row["home_team"]))

    from app.services.github_sync import sync_changes_to_github
    github_sync = sync_changes_to_github(f"chore(youtube): sync timestamps {real_id}")

    return {
        "status": "ok",
        "game_id": real_id,
        "youtube_url": clean_url,
        "q1_tipoff_seconds": tipoff_sec,
        "q3_tipoff_seconds": q3_tipoff_sec,
        "updated_playbooks": updated_count,
        "pbp_playbooks": playbooks,
        "github_sync": github_sync,
    }
