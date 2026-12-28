"""
路径安全与文件名校验工具
统一防止路径遍历（Path Traversal）、符号链接逃逸和敏感文件读写。
"""

from pathlib import Path
from typing import Iterable, Optional, Sequence, Union
import re

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._\-\u4e00-\u9fff ]+")

SENSITIVE_FILENAMES = frozenset({
    ".env",
    ".env.local",
    ".env.production",
    ".env.development",
    "users.json",
    "tasks.json",
    "qa_history.json",
})


def is_sensitive_filename(path: Union[str, Path]) -> bool:
    """检查目标文件名是否为敏感配置文件或状态存储"""
    name = Path(path).name.lower()
    if name in SENSITIVE_FILENAMES:
        return True
    if name.startswith(".env."):
        return True
    return False


def validate_safe_id(raw_id: str, label: str = "ID") -> str:
    """校验资源 ID（仅允许字母、数字、下划线、连字符）"""
    if not isinstance(raw_id, str) or not _SAFE_ID_RE.match(raw_id):
        raise ValueError(f"非法的 {label}: {raw_id!r}")
    return raw_id


def sanitize_filename(name: Optional[str], default: str = "report") -> str:
    """清洗用户提供的文件名（剥离路径分隔符、..、控制字符）"""
    if not name or not isinstance(name, str):
        return default
    cleaned = name.replace("\x00", "").replace("\\", "/")
    cleaned = cleaned.rsplit("/", 1)[-1]
    cleaned = cleaned.replace("..", "")
    cleaned = _SAFE_FILENAME_RE.sub("_", cleaned).strip(" .")
    if not cleaned:
        return default
    return cleaned[:120]


def safe_resolve_under(base_dir: Union[str, Path], user_path: Union[str, Path]) -> Path:
    """将用户路径解析到 base_dir 下并校验不越界（防 .. 和符号链接逃逸）"""
    raw = str(user_path) if user_path is not None else ""
    if not raw or not raw.strip() or "\x00" in raw:
        raise ValueError("路径不能为空或包含非法字符")

    base = Path(base_dir).resolve()
    candidate_input = Path(raw)
    if candidate_input.is_absolute():
        resolved = candidate_input.resolve()
    else:
        resolved = (base / candidate_input).resolve()

    if not resolved.is_relative_to(base):
        raise ValueError(f"路径越界: {raw}")
    return resolved


def resolve_within_any(
    user_path: Union[str, Path],
    allowed_bases: Sequence[Union[str, Path]],
    *,
    deny_sensitive: bool = True,
) -> Optional[Path]:
    """校验路径位于任一允许基目录内；合法则返回解析后的 Path，否则返回 None"""
    raw = str(user_path) if user_path is not None else ""
    if not raw or not raw.strip() or "\x00" in raw:
        return None

    candidate = Path(raw)
    try:
        resolved = candidate.resolve()
    except OSError:
        return None

    if deny_sensitive and is_sensitive_filename(resolved):
        return None

    for base in allowed_bases:
        try:
            base_resolved = Path(base).resolve()
            if resolved.is_relative_to(base_resolved):
                return resolved
        except OSError:
            continue
    return None
