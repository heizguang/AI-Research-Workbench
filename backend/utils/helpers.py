"""
工具函数模块
提供各种辅助功能
"""

import os
import json
import re
import uuid
from typing import Any, Dict, Optional
from datetime import datetime, timedelta, timezone
from pathlib import Path

# 统一使用 Asia/Shanghai (UTC+8) 固定偏移，避免最小容器镜像缺少 tzdata
SHANGHAI_TZ = timezone(timedelta(hours=8))


def now_shanghai() -> datetime:
    """获取当前 Asia/Shanghai (UTC+8) 时区感知时间"""
    return datetime.now(SHANGHAI_TZ)


def now_shanghai_iso() -> str:
    """获取带 +08:00 偏移的 ISO 8601 时间字符串"""
    return now_shanghai().isoformat(timespec="seconds")


def parse_iso_to_epoch(ts: Optional[str]) -> float:
    """安全解析 ISO 时间戳为 Unix 秒，用于按时间可靠排序"""
    if not ts or not isinstance(ts, str):
        return 0.0
    s = ts.strip()
    if not s:
        return 0.0
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=SHANGHAI_TZ)
        return dt.timestamp()
    except Exception:
        return 0.0


def strip_markdown_preview(text: str, max_len: int = 300) -> str:
    """剥离 Markdown 语法符号，生成干净的纯文本摘要预览"""
    if not text:
        return ""
    s = str(text)
    # 去掉代码块围栏
    s = re.sub(r"```[\w-]*\n?", " ", s)
    # 去掉图片 ![alt](url) -> alt
    s = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", s)
    # 去掉链接 [text](url) -> text
    s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s)
    # 去掉标题 #
    s = re.sub(r"^\s{0,3}#{1,6}\s+", "", s, flags=re.MULTILINE)
    # 去掉表格分隔行与竖线
    s = re.sub(r"^\s*\|?(?:\s*:?-{3,}:?\s*\|)+\s*$", " ", s, flags=re.MULTILINE)
    s = s.replace("|", " ")
    # 去掉水平线
    s = re.sub(r"^\s*[-*_]{3,}\s*$", " ", s, flags=re.MULTILINE)
    # 去掉引用块与列表前缀
    s = re.sub(r"^\s*>\s?", "", s, flags=re.MULTILINE)
    s = re.sub(r"^\s*[-*+]\s+", "", s, flags=re.MULTILINE)
    # 去掉粗体、斜体、删除线、行内代码
    s = re.sub(r"\*\*(.+?)\*\*", r"\1", s)
    s = re.sub(r"__(.+?)__", r"\1", s)
    s = re.sub(r"~~(.+?)~~", r"\1", s)
    s = re.sub(r"`([^`]+)`", r"\1", s)
    s = re.sub(r"(?<!\w)\*([^*]+)\*(?!\w)", r"\1", s)
    # 折叠多余空白
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) > max_len:
        return s[:max_len].rstrip() + "..."
    return s


_PLACEHOLDER_REF_PATTERNS = (
    re.compile(r"\[(?:论文标题|标题|作者|年份|若有|待补充|待核验|暂无|URL|链接|DOI|Paper Title|Title|Author|Year|Link|If any)\]", re.IGNORECASE),
    re.compile(r"(?:DOI|URL|链接)\s*[:：]\s*(?:\[(?:若有|待补充|暂无|无|N/A)\]|无|暂无|N/A|#)\s*$", re.IGNORECASE),
)
_REF_HEADING_RE = re.compile(r"^\s*#{1,4}\s*(?:参考来源|参考文献|References?)\s*$", re.IGNORECASE)
_FAKE_LINK_RE = re.compile(r"\[([^\]]+)\]\(\s*(?:#|javascript:[^)]*|about:blank|)\s*\)", re.IGNORECASE)


def sanitize_output_references(text: str) -> str:
    """
    输出后处理防编造与去假链接：
    1. 将 `[文本](#)` 或空/非法协议假链接转为纯文本，不保留 `#` 假链接；
    2. 在 `## 参考来源` / `## 参考文献` 章节中剔除占位式虚假文献条目（如 `[论文标题]`、`DOI: [若有]`）；
    3. 若剔除后参考文献章节为空，连同标题一并移除。
    """
    if not text:
        return text

    # 1) 清除假链接 [label](#) / [label]() / [label](javascript:...)
    cleaned = _FAKE_LINK_RE.sub(r"\1", text)

    lines = cleaned.splitlines()
    out_lines: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if _REF_HEADING_RE.match(line):
            heading = line
            i += 1
            section_lines: list[str] = []
            while i < len(lines) and not re.match(r"^\s*#{1,4}\s+\S", lines[i]):
                section_lines.append(lines[i])
                i += 1

            kept: list[str] = []
            for sline in section_lines:
                stripped = sline.strip()
                if not stripped:
                    kept.append(sline)
                    continue
                if any(pat.search(stripped) for pat in _PLACEHOLDER_REF_PATTERNS):
                    continue
                kept.append(sline)

            # 仅当至少保留 1 条实质性内容时才保留参考文献标题
            has_real_entry = any(l.strip() for l in kept)
            if has_real_entry:
                out_lines.append(heading)
                out_lines.extend(kept)
            else:
                # 去掉标题前多余空行
                while out_lines and not out_lines[-1].strip():
                    out_lines.pop()
            continue

        # 正文中若出现孤立的占位式参考行，也剔除
        stripped = line.strip()
        if stripped and any(pat.search(stripped) for pat in _PLACEHOLDER_REF_PATTERNS) and (
            "DOI" in stripped or "论文标题" in stripped or "若有" in stripped
        ):
            i += 1
            continue

        out_lines.append(line)
        i += 1

    return "\n".join(out_lines).rstrip()


_LOG_SECRET_PATTERNS = [
    (re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]{12,}", re.IGNORECASE), r"\1***REDACTED***"),
    (re.compile(r"\b(sk-[A-Za-z0-9_\-]{8,})\b"), "***API_KEY_REDACTED***"),
    (re.compile(r"\b(AIza[0-9A-Za-z_\-]{12,})\b"), "***GEMINI_KEY_REDACTED***"),
    (re.compile(r"\b(tvly-[A-Za-z0-9_\-]{8,})\b"), "***TAVILY_KEY_REDACTED***"),
    (
        re.compile(r'(["\']?(?:api_key|secret_key|password|token|authorization)["\']?\s*[:=]\s*["\']?)([^"\'\s,}\]]{6,})', re.IGNORECASE),
        r"\1***REDACTED***",
    ),
]
_RAW_JSON_BLOB_RE = re.compile(r"(\{[^{}\n]{220,}\}|\[[^\[\]\n]{220,}\])")


def sanitize_log_line(line: str) -> str:
    """对日志行进行脱敏与原始大段 JSON 摘要压缩，避免日志页直出密钥或冗长原始 JSON"""
    if not line:
        return ""
    s = line
    for pat, repl in _LOG_SECRET_PATTERNS:
        s = pat.sub(repl, s)

    def _summarize_json(match: re.Match) -> str:
        blob = match.group(1)
        try:
            parsed = json.loads(blob)
            if isinstance(parsed, dict):
                keys = list(parsed.keys())[:6]
                suffix = ", ..." if len(parsed) > 6 else ""
                return f"<JSON object: keys=[{', '.join(map(str, keys))}{suffix}], len={len(blob)}>"
            if isinstance(parsed, list):
                return f"<JSON array: items={len(parsed)}, len={len(blob)}>"
        except Exception:
            pass
        return f"{blob[:120]}... <truncated {len(blob)} chars>"

    s = _RAW_JSON_BLOB_RE.sub(_summarize_json, s)
    return s


def generate_id() -> str:
    """生成唯一ID"""
    return str(uuid.uuid4())


def get_timestamp() -> str:
    """获取当前 Asia/Shanghai ISO 时间戳"""
    return now_shanghai_iso()


def ensure_dir(dir_path: str) -> str:
    """确保目录存在"""
    os.makedirs(dir_path, exist_ok=True)
    return dir_path


def read_json(file_path: str) -> Dict[str, Any]:
    """读取JSON文件"""
    with open(file_path, 'r', encoding='utf-8') as f:
        return json.load(f)


def write_json(data: Dict[str, Any], file_path: str) -> None:
    """写入JSON文件"""
    ensure_dir(os.path.dirname(file_path))
    with open(file_path, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def clean_filename(filename: str) -> str:
    """清理文件名"""
    # 移除或替换非法字符
    illegal_chars = '<>:"/\\|?*'
    for char in illegal_chars:
        filename = filename.replace(char, '_')
    return filename


def get_file_extension(filename: str) -> str:
    """获取文件扩展名"""
    return os.path.splitext(filename)[1].lower()


def format_file_size(size_bytes: int) -> str:
    """格式化文件大小"""
    for unit in ['B', 'KB', 'MB', 'GB']:
        if size_bytes < 1024.0:
            return f"{size_bytes:.2f} {unit}"
        size_bytes /= 1024.0
    return f"{size_bytes:.2f} TB"


def parse_markdown_sections(content: str) -> list:
    """解析Markdown章节"""
    sections = []
    current_section = None
    current_content = []

    for line in content.split("\n"):
        if line.startswith("#"):
            if current_section:
                sections.append({
                    "title": current_section,
                    "content": "\n".join(current_content).strip()
                })
            current_section = line.lstrip("#").strip()
            current_content = []
        else:
            current_content.append(line)

    if current_section:
        sections.append({
            "title": current_section,
            "content": "\n".join(current_content).strip()
        })

    return sections


def extract_key_points(content: str, max_points: int = 5) -> list:
    """提取关键点"""
    # 简单的关键点提取
    points = []
    lines = content.split("\n")

    for line in lines:
        line = line.strip()
        if line.startswith("- ") or line.startswith("* "):
            points.append(line[2:])
        elif line.startswith("1. ") or line.startswith("2. "):
            points.append(line[3:])

    return points[:max_points]


def validate_topic(topic: str) -> bool:
    """验证主题"""
    if not topic or len(topic.strip()) == 0:
        return False
    if len(topic) > 500:
        return False
    return True


def sanitize_input(text: str) -> str:
    """清理用户输入"""
    # 移除潜在的恶意内容
    text = text.strip()
    # 不截断数据，由 LLM 参数控制输出长度
    return text


class Config:
    """配置管理类"""

    def __init__(self, config_path: str = "./config.json"):
        self.config_path = config_path
        self.config = self._load_config()

    def _load_config(self) -> Dict[str, Any]:
        """加载配置"""
        if os.path.exists(self.config_path):
            return read_json(self.config_path)
        return self._get_default_config()

    def _get_default_config(self) -> Dict[str, Any]:
        """获取默认配置"""
        return {
            "llm": {
                "model": "gpt-4",
                "temperature": 0.7,
                "max_tokens": 4000
            },
            "search": {
                "provider": "serpapi",
                "max_results": 10
            },
            "export": {
                "default_format": "markdown",
                "output_dir": "./data/exports"
            },
            "ppt": {
                "default_template": "default",
                "default_style": "professional"
            }
        }

    def get(self, key: str, default: Any = None) -> Any:
        """获取配置值"""
        keys = key.split(".")
        value = self.config

        for k in keys:
            if isinstance(value, dict) and k in value:
                value = value[k]
            else:
                return default

        return value

    def set(self, key: str, value: Any) -> None:
        """设置配置值"""
        keys = key.split(".")
        config = self.config

        for k in keys[:-1]:
            if k not in config:
                config[k] = {}
            config = config[k]

        config[keys[-1]] = value

    def save(self) -> None:
        """保存配置"""
        write_json(self.config, self.config_path)


# 全局配置实例
config = Config()
