"""
GitHub Git Data API 單一原子 Commit 同步模組

在 Cloud Run 線上環境（有設定 GITHUB_TOKEN）執行後台寫入操作後，
將本地異動的資料庫與 JSON 資產打包成單一原子 Commit 推回 GitHub Repo，
避免逐檔更新觸發多次 Cloud Build / Vercel 重建。
本機開發環境（未設定 GITHUB_TOKEN）則靜默跳過。
"""

from __future__ import annotations

import base64
import gc
import hashlib
import json
import logging
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# 在本機為 <repo>/backend；在 Cloud Run Docker (/app/app/services/github_sync.py) 為 /app
BACKEND_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = BACKEND_DIR / "data"
FRONTEND_PUBLIC_DIR = BACKEND_DIR.parent / "frontend" / "public"
DEFAULT_GITHUB_REPO = "frankoilking1980-lgtm/tpbl-advstat-platform"
DEFAULT_GITHUB_BRANCH = "main"
GITHUB_API_BASE = "https://api.github.com"

DATA_FIXED_PATHS = (
    "tpbl_stats.db",
)

DATA_GLOB_PATTERNS = (
    "*.json",
    "*/schedule.json",
    "pbp/*.json",
    "raw_game_stats/*.json",
    "ai_tactical_boards/*.json",
    "weekly_previews/*.json",
)

FRONTEND_GLOB_PATTERNS = (
    "*.json",
    "pbp/*.json",
    "weekly_previews/*.json",
)


def compute_git_blob_sha1(raw_bytes: bytes) -> str:
    """計算與 Git 物件庫完全一致的 blob SHA-1 雜湊值。"""
    header = f"blob {len(raw_bytes)}\0".encode("utf-8")
    return hashlib.sha1(header + raw_bytes).hexdigest()


def compute_file_git_blob_sha1(file_path: Path, chunk_size: int = 1024 * 1024) -> str:
    """串流讀取檔案並計算 Git blob SHA-1，避免一次將大檔載入記憶體。"""
    file_size = file_path.stat().st_size
    h = hashlib.sha1(f"blob {file_size}\0".encode("utf-8"))
    with file_path.open("rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _collect_candidate_files(
    data_dir: Path = DATA_DIR,
    frontend_public_dir: Path = FRONTEND_PUBLIC_DIR,
) -> List[Tuple[str, Path]]:
    """收集所有存在於本地的候選同步檔案，回傳 (GitHub repo 相對路徑, 絕對 Path) 清單。"""
    seen: set[str] = set()
    candidates: List[Tuple[str, Path]] = []

    def _add(repo_prefix: str, base_dir: Path, path_obj: Path) -> None:
        if not path_obj.is_file():
            return
        try:
            rel_sub = path_obj.resolve().relative_to(base_dir.resolve()).as_posix()
        except ValueError:
            return
        repo_rel = f"{repo_prefix}/{rel_sub}"
        if repo_rel not in seen:
            seen.add(repo_rel)
            candidates.append((repo_rel, path_obj))

    if data_dir.is_dir():
        for rel_path in DATA_FIXED_PATHS:
            _add("backend/data", data_dir, data_dir / rel_path)
        for pattern in DATA_GLOB_PATTERNS:
            for matched in sorted(data_dir.glob(pattern)):
                _add("backend/data", data_dir, matched)

    if frontend_public_dir.is_dir():
        for pattern in FRONTEND_GLOB_PATTERNS:
            for matched in sorted(frontend_public_dir.glob(pattern)):
                _add("frontend/public", frontend_public_dir, matched)
    else:
        # Cloud Run 容器內不含 frontend/public 目錄，仍將 weekly_previews/*.json 與 pbp/*.json 鏡像同步至 GitHub 的 frontend/public/
        for sub_name in ("weekly_previews", "pbp"):
            sub_dir = data_dir / sub_name
            if sub_dir.is_dir():
                for matched in sorted(sub_dir.glob("*.json")):
                    _add(f"frontend/public/{sub_name}", sub_dir, matched)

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


MANAGED_DELETE_PREFIXES = (
    "backend/data/weekly_previews/",
    "frontend/public/weekly_previews/",
)


def _find_deleted_weekly_preview_paths(
    remote_shas: Dict[str, str],
    local_paths: set[str],
) -> List[str]:
    """找出遠端 weekly_previews 目錄下存在、但本地已刪除的頂層 .json 檔案路徑。"""
    deleted: List[str] = []
    for remote_path in sorted(remote_shas.keys()):
        if remote_path in local_paths:
            continue
        for prefix in MANAGED_DELETE_PREFIXES:
            if remote_path.startswith(prefix):
                rest = remote_path[len(prefix):]
                if "/" not in rest and rest.endswith(".json"):
                    deleted.append(remote_path)
                    break
    return deleted


def _log_sync(
    repo: str,
    branch: str,
    token_present: bool,
    candidates: int,
    changed: int,
    status: str,
) -> None:
    msg = (
        f"[github_sync] repo={repo}, branch={branch}, token_present={token_present}, "
        f"data_dir={DATA_DIR}, candidates={candidates}, changed={changed}, status={status}"
    )
    print(msg, flush=True)
    logger.info(msg)


def sync_changes_to_github(
    commit_message: str = "chore: sync admin updates from Cloud Run",
    data_dir: Path = DATA_DIR,
    frontend_public_dir: Path = FRONTEND_PUBLIC_DIR,
) -> Dict[str, Any]:
    """
    將本地異動檔案透過 GitHub Git Data API 打包成單一原子 Commit 推回遠端 Repo。

    若未設定 GITHUB_TOKEN，則靜默跳過並回傳 synced=False。
    若更新分支指標遇到 422 Non-fast-forward 衝突，會自動重抓最新 HEAD 並重試 1 次。
    """
    token = os.getenv("GITHUB_TOKEN", "").strip()
    repo = os.getenv("GITHUB_REPO", DEFAULT_GITHUB_REPO).strip() or DEFAULT_GITHUB_REPO
    branch = os.getenv("GITHUB_BRANCH", DEFAULT_GITHUB_BRANCH).strip() or DEFAULT_GITHUB_BRANCH

    if not token:
        _log_sync(repo, branch, False, 0, 0, "skipped:no_token")
        return {
            "synced": False,
            "commit_sha": None,
            "skipped_reason": "no_token",
            "message": "本機模式（未設定 GITHUB_TOKEN），略過 GitHub 同步",
            "files_synced": 0,
        }

    candidates = _collect_candidate_files(data_dir, frontend_public_dir)
    if not candidates:
        _log_sync(repo, branch, True, 0, 0, "skipped:no_candidates")
        return {
            "synced": False,
            "commit_sha": None,
            "skipped_reason": "no_candidates",
            "message": f"無可同步的候選檔案 (data_dir={data_dir})",
            "files_synced": 0,
        }

    # 逐檔串流計算 Git blob SHA-1，僅保留路徑與雜湊（不保留檔案內容於記憶體）
    local_files: List[Tuple[str, Path, str]] = []
    for rel_path, abs_path in candidates:
        local_sha = compute_file_git_blob_sha1(abs_path)
        local_files.append((rel_path, abs_path, local_sha))
    local_path_set = {rel_path for rel_path, _, _ in local_files}

    # 快取已上傳的 blob（key = local_sha），422 重試時免重複上傳
    uploaded_blobs: Dict[str, str] = {}

    try:
        for attempt in range(2):
            head_sha, base_tree_sha, remote_shas = _get_head_and_tree(repo, branch, token)

            changed_files = [
                (rel_path, abs_path, local_sha)
                for rel_path, abs_path, local_sha in local_files
                if remote_shas.get(rel_path) != local_sha
            ]
            deleted_paths = _find_deleted_weekly_preview_paths(remote_shas, local_path_set)

            if not changed_files and not deleted_paths:
                _log_sync(repo, branch, True, len(candidates), 0, f"skipped:no_changes(head={head_sha[:7]})")
                return {
                    "synced": False,
                    "commit_sha": head_sha[:7],
                    "skipped_reason": "no_changes",
                    "message": "數據無變動，略過重複推送 GitHub",
                    "files_synced": 0,
                }

            tree_entries: List[Dict[str, Any]] = []
            for rel_path, abs_path, local_sha in changed_files:
                blob_sha = uploaded_blobs.get(local_sha)
                if not blob_sha:
                    raw_bytes = abs_path.read_bytes()
                    b64_content = base64.b64encode(raw_bytes).decode("ascii")
                    del raw_bytes
                    blob_resp = _github_request(
                        "POST",
                        f"{GITHUB_API_BASE}/repos/{repo}/git/blobs",
                        token,
                        payload={
                            "content": b64_content,
                            "encoding": "base64",
                        },
                    )
                    del b64_content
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

            for del_path in deleted_paths:
                tree_entries.append(
                    {
                        "path": del_path,
                        "mode": "100644",
                        "type": "blob",
                        "sha": None,
                    }
                )

            total_ops = len(changed_files) + len(deleted_paths)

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
                _log_sync(
                    repo,
                    branch,
                    True,
                    len(candidates),
                    total_ops,
                    f"synced:{new_commit_sha[:7]}(deleted={len(deleted_paths)})",
                )
                return {
                    "synced": True,
                    "commit_sha": new_commit_sha[:7],
                    "skipped_reason": None,
                    "message": f"已同步推送 {total_ops} 個檔案異動至 GitHub（含刪除 {len(deleted_paths)} 個）",
                    "files_synced": total_ops,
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
        _log_sync(repo, branch, True, len(candidates), 0, f"error:{exc}")
        logger.exception("GitHub 同步推送失敗: %s", exc)
        return {
            "synced": False,
            "commit_sha": None,
            "skipped_reason": "error",
            "message": f"GitHub 同步失敗：{exc}",
            "files_synced": 0,
        }
    finally:
        gc.collect()

    _log_sync(repo, branch, True, len(candidates), 0, "error:conflict")
    return {
        "synced": False,
        "commit_sha": None,
        "skipped_reason": "conflict",
        "message": "GitHub 同步失敗：重試後仍發生衝突",
        "files_synced": 0,
    }
