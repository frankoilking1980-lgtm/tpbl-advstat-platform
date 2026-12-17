import gc
import hashlib
import json
import os
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from fastapi import Response

BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = BACKEND_DIR.parent
BACKEND_DATA_DIR = BACKEND_DIR / "data"
ROOT_DATA_DIR = PROJECT_ROOT / "data"

_CACHE_LOCK = threading.RLock()

# In-memory caches keyed with data_version_hash
_ADVANCED_PLAYERS_CACHE: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
_PLAYER_CARD_CACHE: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
_CLUTCH_LEADERBOARD_CACHE: Dict[Tuple[str, str, str, int, float, int, str], Dict[str, Any]] = {}

DEFAULT_PBP_STAGE = "2026-2027 例行賽"
STAGE_TO_PBP_KEY: Dict[str, str] = {
    "2026-2027 例行賽": "season2026",
    "2026-2027 熱身賽": "preseason2026",
    "2025-2026 冠軍賽": "final20252026",
    "2025-2026 季後賽": "playoff2025",
    "2025-2026 季後挑戰賽": "playin2025",
    "2025-2026 例行賽": "season2025",
    "2024-2025 例行賽": "season2024",
}
MAX_HISTORICAL_PBP_CACHE = 1
_CURRENT_SEASON_PBP_CACHE: Optional[Tuple[str, int, Dict[str, Any]]] = None
_HISTORICAL_PBP_LRU_CACHE: "OrderedDict[str, Tuple[int, Dict[str, Any]]]" = OrderedDict()

_EXTERNAL_CLEAR_CALLBACKS: List[Callable[[], None]] = []
_WARMUP_CALLBACK: Optional[Callable[[], None]] = None


def register_clear_callback(cb: Callable[[], None]) -> None:
    if cb not in _EXTERNAL_CLEAR_CALLBACKS:
        _EXTERNAL_CLEAR_CALLBACKS.append(cb)


def register_warmup_callback(cb: Callable[[], None]) -> None:
    global _WARMUP_CALLBACK
    _WARMUP_CALLBACK = cb


def _iter_core_data_stats(base_dir: Path, prefix: str) -> List[str]:
    if not base_dir.exists():
        return []
    entries: List[str] = []
    skip_dirs = {"backups", "raw_game_stats", "backup", "__pycache__"}
    for root, dirs, files in os.walk(base_dir):
        dirs[:] = [d for d in dirs if d not in skip_dirs and not d.startswith(".")]
        for fname in files:
            if fname.startswith("~$") or fname.startswith("."):
                continue
            ext = os.path.splitext(fname)[1].lower()
            if ext not in {".xlsx", ".json", ".db"}:
                continue
            full_path = os.path.join(root, fname)
            try:
                st = os.stat(full_path)
                rel = os.path.relpath(full_path, base_dir).replace("\\", "/")
                entries.append(f"{prefix}:{rel}:{st.st_mtime_ns}:{st.st_size}")
            except OSError:
                continue
    return entries


def get_data_version_hash() -> str:
    """計算 backend/data/ (及專案 data/) 核心資料檔案之 mtime 組合指紋。"""
    entries: List[str] = []
    entries.extend(_iter_core_data_stats(BACKEND_DATA_DIR, "bd"))
    if ROOT_DATA_DIR.exists() and ROOT_DATA_DIR.resolve() != BACKEND_DATA_DIR.resolve():
        entries.extend(_iter_core_data_stats(ROOT_DATA_DIR, "rd"))
    entries.sort()
    payload = "|".join(entries).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:16]


def get_cached_advanced_players(stage: str, version_hash: str) -> Optional[List[Dict[str, Any]]]:
    with _CACHE_LOCK:
        return _ADVANCED_PLAYERS_CACHE.get((stage, version_hash))


def set_cached_advanced_players(stage: str, version_hash: str, data: List[Dict[str, Any]]) -> None:
    with _CACHE_LOCK:
        # Evict stale versions for this stage to keep memory bounded
        stale_keys = [k for k in _ADVANCED_PLAYERS_CACHE if k[0] == stage and k[1] != version_hash]
        for k in stale_keys:
            _ADVANCED_PLAYERS_CACHE.pop(k, None)
        _ADVANCED_PLAYERS_CACHE[(stage, version_hash)] = data


def get_cached_player_card(stage: str, player_key: str, version_hash: str) -> Optional[Dict[str, Any]]:
    with _CACHE_LOCK:
        return _PLAYER_CARD_CACHE.get((stage, player_key, version_hash))


def set_cached_player_card(stage: str, player_key: str, version_hash: str, data: Dict[str, Any]) -> None:
    with _CACHE_LOCK:
        stale_keys = [k for k in _PLAYER_CARD_CACHE if k[2] != version_hash]
        for k in stale_keys:
            _PLAYER_CARD_CACHE.pop(k, None)
        _PLAYER_CARD_CACHE[(stage, player_key, version_hash)] = data


def get_cached_clutch_leaderboard(
    key: Tuple[str, str, str, int, float, int, str]
) -> Optional[Dict[str, Any]]:
    with _CACHE_LOCK:
        return _CLUTCH_LEADERBOARD_CACHE.get(key)


def set_cached_clutch_leaderboard(
    key: Tuple[str, str, str, int, float, int, str], data: Dict[str, Any]
) -> None:
    with _CACHE_LOCK:
        version_hash = key[-1]
        stale_keys = [k for k in _CLUTCH_LEADERBOARD_CACHE if k[-1] != version_hash]
        for k in stale_keys:
            _CLUTCH_LEADERBOARD_CACHE.pop(k, None)
        _CLUTCH_LEADERBOARD_CACHE[key] = data


def _resolve_pbp_season_key(stage: str) -> Optional[str]:
    clean_stage = (stage or DEFAULT_PBP_STAGE).strip()
    if clean_stage in STAGE_TO_PBP_KEY:
        return STAGE_TO_PBP_KEY[clean_stage]
    if clean_stage in STAGE_TO_PBP_KEY.values():
        return clean_stage
    for base_dir in (BACKEND_DATA_DIR / "pbp", PROJECT_ROOT / "frontend" / "public" / "pbp"):
        manifest_path = base_dir / "pbp_manifest.json"
        if manifest_path.exists():
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                entry = (manifest.get("stages") or {}).get(clean_stage)
                if isinstance(entry, dict) and entry.get("season_key"):
                    return str(entry["season_key"])
            except Exception:
                pass
    return None


def get_pbp_stage_json_path(stage: str = DEFAULT_PBP_STAGE, prefer_staging: bool = False) -> Optional[Path]:
    """依賽季階段取得對應的分季 PBP JSON 檔案路徑；prefer_staging=True 時優先讀取 staging/pbp/。"""
    season_key = _resolve_pbp_season_key(stage)
    if not season_key:
        return None
    filename = f"{season_key}.json"
    candidates = []
    if prefer_staging:
        candidates.append(BACKEND_DATA_DIR / "staging" / "pbp" / filename)
    candidates.extend([
        BACKEND_DATA_DIR / "pbp" / filename,
        PROJECT_ROOT / "frontend" / "public" / "pbp" / filename,
    ])
    for cand in candidates:
        if cand.exists():
            return cand
    return None


def load_pbp_stage_data(stage: str = DEFAULT_PBP_STAGE, prefer_staging: bool = False) -> Dict[str, Any]:
    """按需讀取指定賽季的分季 PBP JSON，並以 LRU 快取保護記憶體（當季常駐 + 最多 1 個歷史賽季）。"""
    global _CURRENT_SEASON_PBP_CACHE
    target_stage = (stage or DEFAULT_PBP_STAGE).strip() or DEFAULT_PBP_STAGE
    p = get_pbp_stage_json_path(target_stage, prefer_staging=prefer_staging)
    if not p:
        return {}
    staging_pbp_dir = BACKEND_DATA_DIR / "staging" / "pbp"
    is_staging_file = p.parent == staging_pbp_dir
    if is_staging_file:
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}
    try:
        mtime_ns = p.stat().st_mtime_ns
    except OSError:
        return {}

    with _CACHE_LOCK:
        if target_stage == DEFAULT_PBP_STAGE:
            if (
                _CURRENT_SEASON_PBP_CACHE is not None
                and _CURRENT_SEASON_PBP_CACHE[0] == target_stage
                and _CURRENT_SEASON_PBP_CACHE[1] == mtime_ns
            ):
                return _CURRENT_SEASON_PBP_CACHE[2]
        else:
            cached_entry = _HISTORICAL_PBP_LRU_CACHE.get(target_stage)
            if cached_entry is not None and cached_entry[0] == mtime_ns:
                _HISTORICAL_PBP_LRU_CACHE.move_to_end(target_stage)
                return cached_entry[1]

    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {}
    except Exception:
        return {}

    evicted = False
    with _CACHE_LOCK:
        if target_stage == DEFAULT_PBP_STAGE:
            _CURRENT_SEASON_PBP_CACHE = (target_stage, mtime_ns, data)
        else:
            _HISTORICAL_PBP_LRU_CACHE[target_stage] = (mtime_ns, data)
            _HISTORICAL_PBP_LRU_CACHE.move_to_end(target_stage)
            while len(_HISTORICAL_PBP_LRU_CACHE) > MAX_HISTORICAL_PBP_CACHE:
                _HISTORICAL_PBP_LRU_CACHE.popitem(last=False)
                evicted = True
    if evicted:
        gc.collect()
    return data


def clear_all_data_caches(re_warmup: bool = False) -> None:
    """清除所有記憶體快取；先強制 gc.collect() 釋放舊物件，再視需要於背景預熱最新資料。"""
    global _CURRENT_SEASON_PBP_CACHE
    with _CACHE_LOCK:
        _ADVANCED_PLAYERS_CACHE.clear()
        _PLAYER_CARD_CACHE.clear()
        _CLUTCH_LEADERBOARD_CACHE.clear()
        _CURRENT_SEASON_PBP_CACHE = None
        _HISTORICAL_PBP_LRU_CACHE.clear()
    for cb in list(_EXTERNAL_CLEAR_CALLBACKS):
        try:
            cb()
        except Exception:
            pass
    gc.collect()
    if re_warmup and _WARMUP_CALLBACK is not None:
        threading.Thread(target=_WARMUP_CALLBACK, daemon=True).start()


def apply_versioned_etag(
    response: Response,
    version_hash: str,
    if_none_match: Optional[str] = None,
) -> Optional[Response]:
    """設定 Cache-Control: no-cache 與 ETag，若 If-None-Match 命中則回傳 304 Not Modified。"""
    etag_value = f'"{version_hash}"'
    response.headers["Cache-Control"] = "no-cache"
    response.headers["ETag"] = etag_value
    if if_none_match:
        candidates = [
            tag.strip().removeprefix("W/").strip().strip('"')
            for tag in if_none_match.split(",")
        ]
        if version_hash in candidates or "*" in candidates:
            return Response(
                status_code=304,
                headers={
                    "Cache-Control": "no-cache",
                    "ETag": etag_value,
                },
            )
    return None
