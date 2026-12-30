"""
路径安全与文件名校验工具
统一防止路径遍历（Path Traversal）、符号链接逃逸和敏感文件读写。
"""

from pathlib import Path
from typing import Iterable, Optional, Sequence, Union
import re
import urllib.parse

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._\-\u4e00-\u9fff ]+")
_OVERLONG_UTF8_RE = re.compile(r"%(?:c0|c1|e0%80|f0%80)", re.IGNORECASE)
_UNICODE_SLASHES = {
    "\u2215": "/",
    "\u29f8": "/",
    "\u2044": "/",
    "\uff0f": "/",
    "\uff3c": "/",
}
_WIN_DRIVE_RE = re.compile(r"^[A-Za-z]:")

SENSITIVE_FILENAMES = frozenset({
    ".env",
    ".env.local",
    ".env.production",
    ".env.development",
    "users.json",
    "tasks.json",
    "qa_history.json",
})


def _strip_win_extended_prefix(path: Path) -> Path:
    """移除 Windows Path.resolve() 可能附加的 \\\\?\\ 扩展前缀，避免 is_relative_to 误判"""
    s = str(path)
    if s.startswith("\\\\?\\UNC\\"):
        return Path("\\\\" + s[8:])
    if s.startswith("\\\\?\\"):
        return Path(s[4:])
    return path


def _normalize_and_validate_raw_path(
    raw: str,
    allowed_base_prefixes: Sequence[str] = (),
) -> tuple[str, bool]:
    """
    统一规范化并拦截危险路径变体：
    - 拒绝空字节、过长 UTF-8 编码绕过（%c0%af / %c1%9c / %e0%80%af 等）
    - 最多 3 轮反复 URL 解码，防止一次/二次编码穿越
    - 归一化 Unicode 斜杠变体与反斜杠
    - 拒绝波浪号家目录展开、非白名单 Windows 盘符、NTFS ADS 冒号、四点过滤绕过（....//）
    - 剥离段内 `;params` 路径参数注入后再逐段校验
    返回: (normalized_posix_path, is_absolute)
    """
    if not raw or not raw.strip() or "\x00" in raw:
        raise ValueError("路径不能为空或包含非法字符")

    if _OVERLONG_UTF8_RE.search(raw):
        raise ValueError("拒绝过长 UTF-8 编码路径变体")

    p = raw.strip()
    for _ in range(3):
        dec = urllib.parse.unquote(p)
        if dec == p:
            break
        p = dec

    if "\x00" in p:
        raise ValueError("解码后包含空字节")

    for uni_ch, repl in _UNICODE_SLASHES.items():
        p = p.replace(uni_ch, repl)
    p = p.replace("\\", "/")

    if p.startswith("~") or "/~/" in p:
        raise ValueError("禁止家目录波浪号展开")

    # 检查 Windows 盘符与 ADS 冒号：允许合法的基目录自身绝对路径前缀，其余盘符与冒号一律拒绝
    matched_base_prefix = False
    p_lower = p.lower()
    for bp in allowed_base_prefixes:
        bp_norm = bp.replace("\\", "/").rstrip("/")
        if bp_norm and (p_lower == bp_norm.lower() or p_lower.startswith(bp_norm.lower() + "/")):
            matched_base_prefix = True
            # 对基目录之后的相对片段仍需禁止冒号（防 ADS）
            rel_tail = p[len(bp_norm):]
            if ":" in rel_tail:
                raise ValueError("路径相对片段禁止包含冒号")
            break

    if not matched_base_prefix:
        if _WIN_DRIVE_RE.match(p):
            raise ValueError("禁止跨盘符 Windows 绝对路径")
        if ":" in p:
            raise ValueError("路径禁止包含冒号或 ADS 语法")

    # 检查并拦截四点及以上过滤绕过（如 ....//），保留合法三点目录名（如 .../paper.pdf）
    raw_segments = p.split("/")
    cleaned_segments = []
    for idx, seg in enumerate(raw_segments):
        # 跳过基目录绝对路径里的盘符段（如 C:）
        if idx == 0 and matched_base_prefix and _WIN_DRIVE_RE.match(seg):
            cleaned_segments.append(seg)
            continue
        if ";" in seg:
            seg = seg.split(";", 1)[0]
        if seg and set(seg) == {"."} and len(seg) >= 4:
            raise ValueError("禁止多点路径过滤绕过变体")
        # 仅对普通文件名去除 Windows 尾部点/空格伪装，保留纯 "..." 段
        if seg and set(seg) != {"."}:
            stripped_seg = seg.rstrip(". ")
            if stripped_seg == "..":
                raise ValueError("禁止尾随空白/点伪装上级目录")
        cleaned_segments.append(seg)

    norm_p = "/".join(cleaned_segments)
    is_abs = norm_p.startswith("/") or bool(_WIN_DRIVE_RE.match(norm_p))
    return norm_p, is_abs


def _resolve_lexical_segments(base: Path, norm_p: str, is_abs: bool) -> Path:
    """在词法层先执行段级归约，防止 Windows 将 '...' 错误规范化或逃逸，同时保留后续 OS resolve 查符号链接"""
    base_norm = _strip_win_extended_prefix(base.resolve())
    if is_abs:
        # 提取 Windows 盘符根或 POSIX 根
        if _WIN_DRIVE_RE.match(norm_p):
            drive = norm_p[:2] + "/"
            segs = [s for s in norm_p[2:].split("/") if s]
            stack: list[str] = []
            for seg in segs:
                if seg == ".":
                    continue
                if seg == "..":
                    if not stack:
                        raise ValueError("路径越界至根目录之外")
                    stack.pop()
                else:
                    stack.append(seg)
            return Path(drive).joinpath(*stack)
        segs = [s for s in norm_p.split("/") if s]
        stack = []
        for seg in segs:
            if seg == ".":
                continue
            if seg == "..":
                if not stack:
                    raise ValueError("路径越界至根目录之外")
                stack.pop()
            else:
                stack.append(seg)
        return Path("/").joinpath(*stack)

    # 相对路径：在 base_norm 下严格压栈，任何弹出到 base 之外立即拒绝
    stack = []
    for seg in norm_p.split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            if not stack:
                raise ValueError("相对路径越界")
            stack.pop()
        else:
            stack.append(seg)
    return base_norm.joinpath(*stack)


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
    """将用户路径归一化并解析到 base_dir 下，严格校验不越界（防编码穿越、Unicode 斜杠、四点绕过与符号链接逃逸）"""
    raw = str(user_path) if user_path is not None else ""
    base = _strip_win_extended_prefix(Path(base_dir).resolve())
    norm_p, is_abs = _normalize_and_validate_raw_path(raw, allowed_base_prefixes=(str(base), str(base_dir)))

    # 1) 词法段级归约校验（先拦截编码后 .. 越界，且兼容 Windows 下合法 '...' 路径）
    lexical = _resolve_lexical_segments(base, norm_p, is_abs)
    if not lexical.is_relative_to(base):
        raise ValueError(f"路径越界: {raw}")

    # 2) OS 真实解析（捕获符号链接指向基目录之外的逃逸）
    # 注意：Windows 下对包含 '...' 等纯多点不存在目录调用 resolve() 会去掉尾点或加 \\?\，
    # 因此逐级检查已存在的父路径符号链接，并兼容不存在目标路径。
    resolved = _strip_win_extended_prefix(lexical.resolve())
    if not resolved.is_relative_to(base):
        raise ValueError(f"路径越界（符号链接或规范化逃逸）: {raw}")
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

    base_prefixes: list[str] = []
    resolved_bases: list[Path] = []
    for base in allowed_bases:
        try:
            b_res = _strip_win_extended_prefix(Path(base).resolve())
            resolved_bases.append(b_res)
            base_prefixes.append(str(b_res))
            base_prefixes.append(str(base))
        except OSError:
            continue

    try:
        norm_p, is_abs = _normalize_and_validate_raw_path(raw, allowed_base_prefixes=base_prefixes)
    except ValueError:
        return None

    try:
        candidate = Path(norm_p)
        resolved = _strip_win_extended_prefix(candidate.resolve())
    except OSError:
        return None

    if deny_sensitive and is_sensitive_filename(resolved):
        return None

    for base_resolved in resolved_bases:
        try:
            if resolved.is_relative_to(base_resolved):
                return resolved
        except OSError:
            continue
    return None
