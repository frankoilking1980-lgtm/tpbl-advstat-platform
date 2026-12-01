"""
GitHub Git Data API 單一原子 Commit 同步模組

在 Cloud Run 線上環境（有設定 GITHUB_TOKEN）執行後台寫入操作後，
將本地異動的資料庫與 JSON 資產打包成單一原子 Commit 推回 GitHub Repo，
避免逐檔更新觸發多次 Cloud Build / Vercel 重建。
本機開發環境（未設定 GITHUB_TOKEN）則靜默跳過。
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_GITHUB_REPO = "frankoilking1980-lgtm/tpbl-advstat-platform"
DEFAULT_GITHUB_BRANCH = "main"
GITHUB_API_BASE = "https://api.github.com"

FIXED_SYNC_PATHS = (
    "backend/data/tpbl_stats.db",
    "backend/data/season2026/schedule.json",
    "backend/data/pbp_lineup_stats.json",
    "backend/data/player_situations_stats.json",
    "backend/data/team_situations_stats.json",
    "backend/data/player_pr_stats.json",
    "frontend/public/pbp_lineup_stats.json",
    "frontend/public/player_situations_stats.json",
    "frontend/public/team_situations_stats.json",
    "frontend/public/player_pr_stats.json",
    "backend/data/injury_report.json",
)

GLOB_SYNC_PATTERNS = (
    "backend/data/raw_game_stats/game_*.json",
    "backend/data/ai_tactical_boards/*.json",
    "backend/data/weekly_previews/*.json",
    "frontend/public/weekly_previews/*.json",
)


def compute_git_blob_sha1(raw_bytes: bytes) -> str:
    """計算與 Git 物件庫完全一致的 blob SHA-1 雜湊值。"""
    header = f"blob {len(raw_bytes)}\0".encode("utf-8")
    return hashlib.sha1(header + raw_bytes).hexdigest()


def _collect_candidate_files(project_root: Path = PROJECT_ROOT) -> List[Tuple[str, Path]]:
    """收集所有存在於本地的候選同步檔案，回傳 (repo 相對路徑, 絕對 Path) 清單。"""
    seen: set[str] = set()
    candidates: List[Tuple[str, Path]] = []

    def _add(path_obj: Path) -> None:
        if not path_obj.is_file():
            return
        try:
            rel = path_obj.resolve().relative_to(project_root.resolve()).as_posix()
        except ValueError:
            return
        if rel not in seen:
            seen.add(rel)
            candidates.append((rel, path_obj))

    for rel_path in FIXED_SYNC_PATHS:
        _add(project_root / rel_path)

    for pattern in GLOB_SYNC_PATTERNS:
        for matched in sorted(project_root.glob(pattern)):
            _add(matched)

    return candidates


def _github_request(
    method: str,
    url: str,
    token: str,
    payload: Optional[Dict[str, Any]] = None,
    timeout: int = 120,
) -> Dict[str, Any]:
    """透過 Python 內建 urllib 呼叫 GitHub REST API。"""
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "tpbl-advstat-cloudrun-sync",
    }
    data_bytes: Optional[bytes] = None
    if payload is not None:
        data_bytes = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=data_bytes, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
        return json.loads(raw) if raw else {}


def _get_head_and_tree(
    repo: str, branch: str, token: str
) -> Tuple[str, str, Dict[str, str]]:
    """取得目標分支最新 HEAD commit SHA、base tree SHA 與遠端檔案 blob SHA 對照表。"""
    ref_url = f"{GITHUB_API_BASE}/repos/{repo}/git/ref/heads/{branch}"
    ref_data = _github_request("GET", ref_url, token)
    head_sha = ref_data["object"]["sha"]

    commit_url = f"{GITHUB_API_BASE}/repos/{repo}/git/commits/{head_sha}"
    commit_data = _github_request("GET", commit_url, token)
    base_tree_sha = commit_data["tree"]["sha"]

    tree_url = f"{GITHUB_API_BASE}/repos/{repo}/git/trees/{base_tree_sha}?recursive=1"
    tree_data = _github_request("GET", tree_url, token)
    remote_shas: Dict[str, str] = {}
    for entry in tree_data.get("tree", []):
        if entry.get("type") == "blob" and "path" in entry and "sha" in entry:
            remote_shas[entry["path"]] = entry["sha"]

    return head_sha, base_tree_sha, remote_shas


def sync_changes_to_github(
    commit_message: str = "chore: sync admin updates from Cloud Run",
    project_root: Path = PROJECT_ROOT,
) -> Dict[str, Any]:
    """
    將本地異動檔案透過 GitHub Git Data API 打包成單一原子 Commit 推回遠端 Repo。

    若未設定 GITHUB_TOKEN，則靜默跳過並回傳 synced=False。
    若更新分支指標遇到 422 Non-fast-forward 衝突，會自動重抓最新 HEAD 並重試 1 次。
    """
    token = os.getenv("GITHUB_TOKEN", "").strip()
    if not token:
        return {
            "synced": False,
            "commit_sha": None,
            "message": "本機模式（未設定 GITHUB_TOKEN），略過 GitHub 同步",
            "files_synced": 0,
        }

    repo = os.getenv("GITHUB_REPO", DEFAULT_GITHUB_REPO).strip() or DEFAULT_GITHUB_REPO
    branch = os.getenv("GITHUB_BRANCH", DEFAULT_GITHUB_BRANCH).strip() or DEFAULT_GITHUB_BRANCH

    candidates = _collect_candidate_files(project_root)
    if not candidates:
        return {
            "synced": False,
            "commit_sha": None,
            "message": "無可同步的候選檔案",
            "files_synced": 0,
        }

    # 預先讀取本地檔案 bytes 並計算 Git blob SHA-1
    local_files: List[Tuple[str, bytes, str]] = []
    for rel_path, abs_path in candidates:
        raw_bytes = abs_path.read_bytes()
        local_sha = compute_git_blob_sha1(raw_bytes)
        local_files.append((rel_path, raw_bytes, local_sha))

    # 快取已上傳的 blob（key = local_sha），422 重試時免重複上傳
    uploaded_blobs: Dict[str, str] = {}

    try:
        for attempt in range(2):
            head_sha, base_tree_sha, remote_shas = _get_head_and_tree(repo, branch, token)

            changed_files = [
                (rel_path, raw_bytes, local_sha)
                for rel_path, raw_bytes, local_sha in local_files
                if remote_shas.get(rel_path) != local_sha
            ]

            if not changed_files:
                return {
                    "synced": False,
                    "commit_sha": head_sha[:7],
                    "message": "無檔案異動，略過建立 Commit",
                    "files_synced": 0,
                }

            tree_entries: List[Dict[str, str]] = []
            for rel_path, raw_bytes, local_sha in changed_files:
                blob_sha = uploaded_blobs.get(local_sha)
                if not blob_sha:
                    blob_resp = _github_request(
                        "POST",
                        f"{GITHUB_API_BASE}/repos/{repo}/git/blobs",
                        token,
                        payload={
                            "content": base64.b64encode(raw_bytes).decode("ascii"),
                            "encoding": "base64",
                        },
                    )
                    blob_sha = blob_resp["sha"]
                    uploaded_blobs[local_sha] = blob_sha

                tree_entries.append(
                    {
                        "path": rel_path,
                        "mode": "100644",
                        "type": "blob",
                        "sha": blob_sha,
                    }
                )

            tree_resp = _github_request(
                "POST",
                f"{GITHUB_API_BASE}/repos/{repo}/git/trees",
                token,
                payload={"base_tree": base_tree_sha, "tree": tree_entries},
            )
            new_tree_sha = tree_resp["sha"]

            commit_resp = _github_request(
                "POST",
                f"{GITHUB_API_BASE}/repos/{repo}/git/commits",
                token,
                payload={
                    "message": commit_message,
                    "tree": new_tree_sha,
                    "parents": [head_sha],
                },
            )
            new_commit_sha = commit_resp["sha"]

            try:
                _github_request(
                    "PATCH",
                    f"{GITHUB_API_BASE}/repos/{repo}/git/refs/heads/{branch}",
                    token,
                    payload={"sha": new_commit_sha, "force": False},
                )
                return {
                    "synced": True,
                    "commit_sha": new_commit_sha[:7],
                    "message": f"已同步推送 {len(changed_files)} 個檔案至 GitHub",
                    "files_synced": len(changed_files),
                }
            except urllib.error.HTTPError as e:
                if e.code == 422 and attempt == 0:
                    logger.warning(
                        "GitHub ref update 422 non-fast-forward conflict on %s/%s; retrying once.",
                        repo,
                        branch,
                    )
                    continue
                raise

    except Exception as exc:
        logger.exception("GitHub 同步推送失敗: %s", exc)
        return {
            "synced": False,
            "commit_sha": None,
            "message": f"GitHub 同步失敗：{exc}",
            "files_synced": 0,
        }

    return {
        "synced": False,
        "commit_sha": None,
        "message": "GitHub 同步失敗：重試後仍發生衝突",
        "files_synced": 0,
    }
