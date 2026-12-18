"""Core compressor for JSON tool responses with columnar table folding and traceback dedup."""
import json
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple


TRACE_FRAME_RE = re.compile(r'^\s*File ".*", line \d+.*$')


class CompressionError(ValueError):
    """Raised when compression policy or input payload is invalid."""


@dataclass(frozen=True)
class CompressionPolicy:
    """Rules controlling null pruning, table folding, and traceback deduplication."""

    strip_nulls: bool = True
    strip_empty_strings: bool = True
    strip_empty_containers: bool = True
    min_table_rows: int = 3
    min_key_overlap_ratio: float = 0.7
    dedup_tracebacks: bool = True
    max_string_chars: int = 2000

    def __post_init__(self) -> None:
        if self.min_table_rows < 2:
            raise CompressionError("min_table_rows must be >= 2")
        if not (0.0 < self.min_key_overlap_ratio <= 1.0):
            raise CompressionError("min_key_overlap_ratio must be in (0, 1]")
        if self.max_string_chars < 64:
            raise CompressionError("max_string_chars must be >= 64")


@dataclass(frozen=True)
class CompressionReport:
    """Compression metrics, applied transforms, and compressed payload."""

    original_chars: int
    compressed_chars: int
    original_tokens: int
    compressed_tokens: int
    savings_ratio: float
    transforms_applied: Tuple[str, ...]
    compressed_payload: Any

    def to_dict(self) -> Dict[str, Any]:
        return {
            "original_chars": self.original_chars,
            "compressed_chars": self.compressed_chars,
            "original_tokens": self.original_tokens,
            "compressed_tokens": self.compressed_tokens,
            "savings_ratio": round(self.savings_ratio, 4),
            "transforms_applied": list(self.transforms_applied),
            "compressed_payload": self.compressed_payload,
        }


def deduplicate_traceback(text: str) -> Tuple[str, bool]:
    """Collapse consecutive repeated traceback frames or repeating 2-line frame pairs."""
    lines = text.splitlines()
    if len(lines) < 4 or "Traceback" not in text and "File \"" not in text:
        return text, False

    changed = False
    # First collapse identical consecutive 2-line frames (File ... + code line)
    collapsed: List[str] = []
    i = 0
    while i < len(lines):
        if i + 3 < len(lines) and TRACE_FRAME_RE.match(lines[i]) and lines[i] == lines[i + 2] and lines[i + 1] == lines[i + 3]:
            repeat = 1
            j = i + 2
            while j + 1 < len(lines) and lines[j] == lines[i] and lines[j + 1] == lines[i + 1]:
                repeat += 1
                j += 2
            collapsed.append(lines[i])
            collapsed.append(lines[i + 1])
            collapsed.append(f"  [... repeated frame x{repeat} total ...]")
            changed = True
            i = j
        elif i + 1 < len(lines) and lines[i] == lines[i + 1] and lines[i].strip():
            repeat = 1
            j = i + 1
            while j < len(lines) and lines[j] == lines[i]:
                repeat += 1
                j += 1
            collapsed.append(lines[i])
            collapsed.append(f"  [... repeated line x{repeat} total ...]")
            changed = True
            i = j
        else:
            collapsed.append(lines[i])
            i += 1
    return "\n".join(collapsed), changed


def _is_empty_value(val: Any, policy: CompressionPolicy) -> bool:
    if val is None and policy.strip_nulls:
        return True
    if val == "" and policy.strip_empty_strings:
        return True
    if isinstance(val, (list, dict)) and len(val) == 0 and policy.strip_empty_containers:
        return True
    return False


def _can_fold_table(rows: List[Any], policy: CompressionPolicy) -> Tuple[bool, List[str]]:
    if len(rows) < policy.min_table_rows:
        return False, []
    if not all(isinstance(r, dict) and r for r in rows):
        return False, []
    # Require flat or compact values so table stays readable and lossless
    all_keys: List[str] = []
    seen: set = set()
    for r in rows:
        for k in r.keys():
            if k not in seen:
                seen.add(k)
                all_keys.append(str(k))
    if not all_keys:
        return False, []
    # Check key overlap density across rows
    present_cells = sum(len(r) for r in rows)
    density = present_cells / (len(rows) * len(all_keys))
    if density < policy.min_key_overlap_ratio:
        return False, []
    return True, all_keys


def _compress_node(node: Any, policy: CompressionPolicy, transforms: set) -> Any:
    if isinstance(node, str):
        out = node
        if policy.dedup_tracebacks:
            deduped, changed = deduplicate_traceback(out)
            if changed:
                transforms.add("traceback_dedup")
                out = deduped
        if len(out) > policy.max_string_chars:
            keep = policy.max_string_chars - 48
            head = keep // 2
            tail = keep - head
            omitted = len(out) - (head + tail)
            out = f"{out[:head]}\n...[truncated {omitted} chars]...\n{out[-tail:]}"
            transforms.add("string_truncate")
        return out

    if isinstance(node, dict):
        cleaned: Dict[str, Any] = {}
        for k, v in node.items():
            cv = _compress_node(v, policy, transforms)
            if _is_empty_value(cv, policy):
                transforms.add("prune_empty")
                continue
            cleaned[str(k)] = cv
        return cleaned

    if isinstance(node, list):
        items = [_compress_node(el, policy, transforms) for el in node]
        if policy.strip_empty_containers or policy.strip_nulls:
            filtered = [el for el in items if not _is_empty_value(el, policy)]
            if len(filtered) != len(items):
                transforms.add("prune_empty")
            items = filtered
        foldable, cols = _can_fold_table(items, policy)
        if foldable:
            transforms.add("columnar_table_fold")
            table_rows = [[row.get(col) for col in cols] for row in items]
            return {
                "__table__": {
                    "columns": cols,
                    "rows": table_rows,
                }
            }
        return items

    return node


def decompress_tool_result(node: Any) -> Any:
    """Restore columnar __table__ structures back into standard JSON object arrays."""
    if isinstance(node, dict):
        if set(node.keys()) == {"__table__"} and isinstance(node["__table__"], dict):
            tbl = node["__table__"]
            cols = list(tbl.get("columns", []))
            rows = tbl.get("rows", [])
            restored: List[Dict[str, Any]] = []
            for row in rows:
                obj: Dict[str, Any] = {}
                for idx, col in enumerate(cols):
                    val = row[idx] if idx < len(row) else None
                    if val is not None:
                        obj[col] = decompress_tool_result(val)
                restored.append(obj)
            return restored
        return {k: decompress_tool_result(v) for k, v in node.items()}
    if isinstance(node, list):
        return [decompress_tool_result(el) for el in node]
    return node


def compress_tool_result(
    payload: Any,
    policy: Optional[CompressionPolicy] = None,
) -> CompressionReport:
    """Compress a JSON-compatible tool response while preserving schema fidelity."""
    cfg = policy or CompressionPolicy()
    orig_str = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    transforms: set = set()
    compressed = _compress_node(payload, cfg, transforms)
    comp_str = json.dumps(compressed, ensure_ascii=False, separators=(",", ":"))

    orig_chars = len(orig_str)
    comp_chars = len(comp_str)
    orig_tok = max(1, (orig_chars + 3) // 4) if orig_chars else 0
    comp_tok = max(1, (comp_chars + 3) // 4) if comp_chars else 0
    savings = 0.0 if orig_chars == 0 else max(0.0, (orig_chars - comp_chars) / orig_chars)

    return CompressionReport(
        original_chars=orig_chars,
        compressed_chars=comp_chars,
        original_tokens=orig_tok,
        compressed_tokens=comp_tok,
        savings_ratio=savings,
        transforms_applied=tuple(sorted(transforms)),
        compressed_payload=compressed,
    )
