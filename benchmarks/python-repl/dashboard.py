"""Build a portable, offline dashboard from chronological public benchmark manifests."""

import argparse
import json
import math
import re
from collections import Counter
from decimal import Decimal
from pathlib import Path, PurePosixPath
from urllib.parse import quote, urlsplit, urlunsplit

from records import condition_hash

TURNS = 16
HOSTS = {"dsh", "agy"}
METRICS = {
    "passed": ("通过回合", "回合"),
    "format_passed": ("仅提交规定格式的答卷", "回合"),
    "tool_actions": ("工具调用", "次"),
    "exact_repeat_tool_calls": ("同参再次调用 · 可从公开原文复算", "次"),
    "native_exact_repeat_tool_calls": ("同参再次调用 · 按原始参数编号", "次"),
    "elapsed_s": ("耗时", "秒"),
    "model_steps": ("模型步数", "步"),
    "tool_errors": ("工具错误", "次"),
    "input_tokens": ("输入 token", "token"),
    "output_tokens": ("输出 token", "token"),
    "cache_read_tokens": ("缓存读 token", "token"),
    "cache_write_tokens": ("缓存写 token", "token"),
}


def text(value):
    return str(value) if isinstance(value, (str, int)) and not isinstance(value, bool) else ""


def public_parts(value):
    """Archive names are literal POSIX filenames relative to their manifest."""
    if (
        not isinstance(value, str)
        or not value
        or "\\" in value
        or ":" in value
        or any(ord(c) < 32 for c in value)
    ):
        return ()
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts:
        return ()
    return path.parts


def source_base(value):
    if not value:
        return ""
    url = urlsplit(value)
    if (
        url.scheme not in ("https", "http")
        or not url.hostname
        or url.username is not None
        or url.password is not None
        or url.query
        or url.fragment
        or "\\" in value
    ):
        raise ValueError("归档地址前缀需要一个公开的 HTTP 或 HTTPS 目录地址")
    parts = url.path.strip("/").split("/")
    if url.hostname.lower() == "github.com" and len(parts) >= 4 and parts[2] == "tree":
        parts[2] = "blob"  # GitHub file links use blob, even if the supplied directory uses tree.
    folder = "/".join(parts).strip("/")
    return urlunsplit((url.scheme, url.netloc, f"/{folder}/" if folder else "/", "", ""))


def archive_prefix(manifest, batch, output):
    folder = manifest.parent
    # Use the public results layout even when the generated HTML is staged elsewhere.
    for parent in (folder, *folder.parents):
        if parent.name == "results":
            return folder.relative_to(parent).parts
    if folder == output.parent:
        return ()
    if folder.is_relative_to(output.parent):
        return folder.relative_to(output.parent).parts
    return (folder.name,) if folder.name == batch else ()


def safe_failure(value):
    # Display diagnostics only. Never publish surrounding transcripts, requests or settings.
    value = re.sub(
        r"(?<![\w/])/(?:Users|home|private|var/folders|Volumes)/[^\s，；。]+", "〔本机路径〕", value
    )
    value = re.sub(r"\b[A-Za-z]:\\[^\s，；。]+", "〔本机路径〕", value)
    return re.sub(r"\b[\w.%+-]+@[\w.-]+\.[A-Za-z]{2,}\b", "〔邮箱〕", value)


def reasons(row):
    found = []
    sources = [row] + [row[k] for k in ("grade", "grading", "judge") if isinstance(row.get(k), dict)]
    for source in sources:
        for field in (
            "failures",
            "failure_reasons",
            "failure_reason",
            "failure",
            "error",
            "error_message",
            "reason",
        ):
            value = source.get(field)
            for v in value if isinstance(value, list) else [value]:
                if isinstance(v, dict):
                    v = v.get("message") or v.get("reason") or v.get("code")
                if isinstance(v, str) and v.strip():
                    found.append(safe_failure(v.strip()))
    return list(dict.fromkeys(found))


def tool_labels(value):
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return [f"{name} × {count}" if count > 1 else name for name, count in Counter(value).items()]
    if isinstance(value, dict):
        return [
            f"{name} × {count}" if type(count) is int and count >= 0 else name
            for name, count in value.items()
        ]
    return [value] if isinstance(value, str) and value else None


def clean_turn(row):
    result = {
        "turn": row["turn"],
        "passed": row.get("passed") if type(row.get("passed")) is bool else None,
        "reasons": reasons(row),
        "tools": tool_labels(row.get("tool_names")),
    }
    for key in METRICS:
        if key == "passed":
            continue
        v = row.get(key)
        if key == "format_passed" and type(v) is bool:
            v = int(v)
        valid = type(v) is int or (key == "elapsed_s" and type(v) is float and math.isfinite(v))
        result[key] = v if valid and v >= 0 else None
    return result


def whole_metrics(turns, complete):
    totals = dict.fromkeys(METRICS)
    known = {k: sum(t[k] is not None for t in turns) for k in METRICS}
    if complete:
        for key, count in known.items():
            if count != TURNS or (key.endswith("_tokens") and known["model_steps"] != TURNS):
                continue
            if key == "elapsed_s":
                totals[key] = float(sum(Decimal(str(t[key])) for t in turns))
            else:
                totals[key] = sum(t[key] for t in turns)
    return totals, known


def load_data(manifests, output, base_url):
    batches, runs = [], []
    seen = {}
    for batch_index, manifest in enumerate(manifests):
        data = json.loads(manifest.read_text(encoding="utf-8"))
        label = text(data.get("round")) or f"批次 {batch_index + 1}"
        batches.append(label)
        prefix = archive_prefix(manifest.resolve(), label, output.resolve())
        for raw in data["runs"]:
            host, mode, campaign = (raw[k] for k in ("host", "mode", "campaign"))
            if host not in HOSTS or mode not in ("repl", "standard") or campaign not in ("A", "B", "C"):
                raise ValueError("运行包含未知的宿主、模式或工作流")
            rid = text(raw.get("id"))
            model, commit, status = (text(raw.get(k)) for k in ("model", "plugin_commit", "status"))
            seed = text(data.get("seed"))
            packet = data.get("packs", {}).get(campaign, {})
            digest = text(packet.get("sha256")).lower() if isinstance(packet, dict) else ""
            if not re.fullmatch(r"[a-f0-9]{64}", digest):
                digest = ""
            valid = bool(model and digest)
            conditions = condition_hash(data, raw)
            group = [host, campaign, model, digest, seed, conditions] if valid else ["unknown", len(runs)]
            # A copied reference in a later manifest is the very same observation.
            identity = (
                (host, mode, campaign, rid, model, digest, seed, conditions, commit)
                if rid and valid
                else None
            )
            turns = [clean_turn(t) for t in raw.get("turns", [])]
            numbers = [t["turn"] for t in turns]
            if any(type(n) is not int or not 1 <= n <= TURNS for n in numbers) or len(set(numbers)) != len(
                numbers
            ):
                raise ValueError("回合编号须唯一且在 1 到 16 之间")
            turns.sort(key=lambda t: t["turn"])
            complete = (
                status == "completed"
                and len(turns) == TURNS
                and all(t["passed"] is not None for t in turns)
            )
            totals, known = whole_metrics(turns, complete)
            archive = raw.get("archive") or {}
            parts = public_parts(archive.get("path")) if isinstance(archive, dict) else ()
            href = base_url + "/".join(quote(p, safe="") for p in (*prefix, *parts)) if parts else None
            if identity:
                signature = (status, turns)
                if seen.get(identity) == signature:
                    continue
                seen[identity] = signature
            telemetry = data.get("telemetry")
            wording = telemetry.get(host) if isinstance(telemetry, dict) else None
            runs.append(
                {
                    "batch": batch_index,
                    "host": host,
                    "mode": mode,
                    "campaign": campaign,
                    "id": rid,
                    "model": model,
                    "commit": commit,
                    "status": status,
                    "seed": seed,
                    "pack": digest,
                    "conditions": conditions,
                    "policy": safe_failure(wording) if isinstance(wording, str) else "",
                    "matchable": valid,
                    "group": json.dumps(group, separators=(",", ":")),
                    "turns": turns,
                    "complete": complete,
                    "totals": totals,
                    "known": known,
                    "href": href,
                }
            )
    book = json.loads(Path(__file__).with_name("tasks.json").read_text(encoding="utf-8"))
    campaigns = {
        key: {"name": v["name"], "titles": {str(t["turn"]): t["title"] for t in v["turns"]}}
        for key, v in book["campaigns"].items()
    }
    return {"batches": batches, "runs": runs, "metrics": METRICS, "campaigns": campaigns}


def main():
    parser = argparse.ArgumentParser(description="从按时间排列的公开记录生成单文件离线测评看板。")
    parser.add_argument("records", nargs="+", type=Path, help="从早到晚的批次记录")
    parser.add_argument(
        "--output", type=Path, required=True, help="输出 HTML，默认归档链接相对于公开结果目录"
    )
    parser.add_argument("--source-base", help="公开结果目录的网页地址，可用 GitHub 的 tree 地址")
    args = parser.parse_args()
    try:
        if args.output.resolve() in (p.resolve() for p in args.records):
            raise ValueError("输出不能覆盖作为输入的批次记录")
        data = load_data(args.records, args.output, source_base(args.source_base))
        payload = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        payload = payload.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
        template = Path(__file__).with_name("dashboard-template.html").read_text(encoding="utf-8")
        page = template.replace("__DATA__", payload)
        args.output.write_text(page, encoding="utf-8")
    except (ValueError, KeyError, OSError) as error:
        parser.exit(1, f"生成失败：{error}\n")


if __name__ == "__main__":
    main()
