"""
一次性遷移腳本：將舊版單一巨大的 pbp_lineup_stats.json 無損拆分為分季檔案
輸出至：
  - backend/data/pbp/{season_key}.json + pbp_manifest.json
  - frontend/public/pbp/{season_key}.json + pbp_manifest.json
"""

import json
from pathlib import Path

CURRENT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = CURRENT_DIR.parent

SRC_JSON = CURRENT_DIR / "data" / "pbp_lineup_stats.json"
BACKEND_PBP_DIR = CURRENT_DIR / "data" / "pbp"
FRONTEND_PBP_DIR = PROJECT_ROOT / "frontend" / "public" / "pbp"

STAGE_TO_KEY = {
    "2024-2025 例行賽": "season2024",
    "2025-2026 例行賽": "season2025",
    "2025-2026 季後挑戰賽": "playin2025",
    "2025-2026 季後賽": "playoff2025",
    "2025-2026 冠軍賽": "final20252026",
    "2026-2027 熱身賽": "preseason2026",
    "2026-2027 例行賽": "season2026",
}
DEFAULT_STAGE = "2026-2027 例行賽"


def main():
    if not SRC_JSON.exists():
        print(f"❌ 找不到來源檔案：{SRC_JSON}")
        return

    print(f"📖 讀取來源檔：{SRC_JSON} ({SRC_JSON.stat().st_size / (1024 * 1024):.2f} MB)")
    payload = json.loads(SRC_JSON.read_text(encoding="utf-8"))
    stages = payload.get("stages") or {}
    if not stages and payload.get("teams") is not None:
        root_stage = (payload.get("meta") or {}).get("stage") or DEFAULT_STAGE
        stages = {
            root_stage: {
                "meta": payload.get("meta", {}),
                "games": payload.get("games", {}),
                "teams": payload.get("teams", {}),
            }
        }

    BACKEND_PBP_DIR.mkdir(parents=True, exist_ok=True)
    FRONTEND_PBP_DIR.mkdir(parents=True, exist_ok=True)

    manifest_stages = {}
    for stage_name, block in stages.items():
        season_key = STAGE_TO_KEY.get(stage_name)
        if not season_key:
            print(f"⚠️ 略過未知賽季階段：{stage_name}")
            continue

        filename = f"{season_key}.json"
        out_block = {
            "meta": block.get("meta", {"stage": stage_name}),
            "games": block.get("games", {}),
            "teams": block.get("teams", {}),
        }
        raw_text = json.dumps(out_block, ensure_ascii=False, indent=2)

        b_out = BACKEND_PBP_DIR / filename
        f_out = FRONTEND_PBP_DIR / filename
        b_out.write_text(raw_text, encoding="utf-8")
        f_out.write_text(raw_text, encoding="utf-8")

        games_count = len(out_block["games"])
        size_mb = b_out.stat().st_size / (1024 * 1024)
        print(f"  ✅ {stage_name} -> {filename} ({games_count} 場, {size_mb:.2f} MB)")

        manifest_stages[stage_name] = {
            "season_key": season_key,
            "file": filename,
            "games_count": games_count,
        }

    manifest = {
        "default_stage": DEFAULT_STAGE,
        "stages": manifest_stages,
    }
    manifest_text = json.dumps(manifest, ensure_ascii=False, indent=2)
    (BACKEND_PBP_DIR / "pbp_manifest.json").write_text(manifest_text, encoding="utf-8")
    (FRONTEND_PBP_DIR / "pbp_manifest.json").write_text(manifest_text, encoding="utf-8")
    print(f"🚀 已產生 pbp_manifest.json（共 {len(manifest_stages)} 個賽季）")


if __name__ == "__main__":
    main()
