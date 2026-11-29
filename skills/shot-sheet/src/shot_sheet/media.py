"""从 GIF 和视频按时间抽帧，并复用网格拼图。"""

from __future__ import annotations

import bisect
from dataclasses import dataclass
from fractions import Fraction
import json
import math
import os
import re
from pathlib import Path
import shutil
import subprocess
import tempfile

from PIL import Image, UnidentifiedImageError


def _run_media(command, *, action, timeout, stdout=subprocess.PIPE):
    """执行媒体命令，保留工具名、当前操作及原生错误。"""
    try:
        result = subprocess.run(command, stdout=stdout, stderr=subprocess.PIPE, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError(f"{command[0]} {action}超时（超过 {timeout:g} 秒）") from exc
    except OSError as exc:
        raise OSError(exc.errno, f"{command[0]} {action}失败：{exc.strerror}", exc.filename) from exc
    if result.returncode:
        detail = result.stderr.strip() or f"退出码 {result.returncode}"
        raise ValueError(f"{command[0]} {action}失败：{detail}")
    return result


def _number(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} 必须是有限数字")
    return float(value)


@dataclass(frozen=True)
class _VideoTiming:
    time_base: Fraction
    start_pts: int
    container_start: Fraction


def _matroska_video_duration(stream, container, video_start):
    tags = {key.upper(): value for key, value in stream.get("tags", {}).items()}
    tag = tags.get("DURATION", "")
    match = re.fullmatch(r"([0-9]{1,16}):([0-5][0-9]):([0-5][0-9](?:\.[0-9]+)?)", tag)
    if not match:
        return 0.0
    hours, minutes, seconds = match.groups()
    clock = int(hours) * 3600 + int(minutes) * 60 + Fraction(seconds)
    # FFmpeg's Matroska muxer records the ending timestamp in DURATION.
    container_tags = {key.upper(): value for key, value in container.get("tags", {}).items()}
    if container_tags.get("ENCODER", "").startswith("Lavf"):
        return float(clock - Fraction(str(video_start)))
    return float(clock) if video_start == 0 else 0.0


def _video_packet_end(path, timeout):
    # An unindexed recording can have millions of packets. Keep the listing off the Python heap.
    with tempfile.TemporaryFile() as listing:
        _run_media(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                    "packet=pts,duration", "-of", "csv=p=0", str(path)],
                   action="读取视频轨结束时间", timeout=timeout, stdout=listing)
        listing.seek(0)
        latest = None
        for line in listing:
            fields = line.rstrip().split(b",", 2)
            try:
                pts = int(fields[0])
            except ValueError:
                continue
            span = int(fields[1]) if len(fields) > 1 and fields[1].isdigit() else 0
            if latest is None or (pts, span) > latest:
                latest = (pts, span)
    if latest is not None and latest[1] > 0:
        return latest[0] + latest[1]
    return None


def _media_info(source, timeout):
    path = Path(source).expanduser()
    if not path.is_file():
        raise FileNotFoundError(f"找不到输入文件：{path}")
    try:
        with Image.open(path) as image:
            if image.format == "GIF":
                ends = []
                duration_ms = 0
                for index in range(image.n_frames):
                    image.seek(index)
                    duration_ms += max(0, image.info.get("duration", 0))
                    ends.append(duration_ms / 1000)
                if duration_ms <= 0:
                    raise ValueError("GIF 没有可用的帧时长，无法按时间抽帧")
                return path, ends[-1], ends, None
    except UnidentifiedImageError:
        pass

    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise RuntimeError("视频抽帧需要 ffmpeg 和 ffprobe，请先安装 FFmpeg")
    result = _run_media(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=start_time,start_pts,time_base,duration:stream_tags=DURATION:"
         "format=format_name,start_time,duration:format_tags=ENCODER", "-of", "json", str(path)],
        action="读取视频信息", timeout=timeout,
    )
    try:
        info = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise ValueError(f"ffprobe 读取视频信息失败：{exc}") from exc
    streams = info.get("streams", [])
    if not streams:
        raise ValueError("ffprobe 读取视频信息失败：输入文件没有视频画面")
    def finite_or(value, default):
        try:
            number = float(value)
            return number if math.isfinite(number) else default
        except (TypeError, ValueError):
            return default

    stream = streams[0]
    container = info.get("format", {})
    container_start = finite_or(container.get("start_time"), 0.0)
    video_start = finite_or(stream.get("start_time"), container_start)
    stream_duration = finite_or(stream.get("duration"), 0.0)
    try:
        time_base = Fraction(stream["time_base"])
        if time_base <= 0:
            raise ValueError
    except (KeyError, TypeError, ValueError, ZeroDivisionError) as exc:
        raise ValueError("ffprobe 读取视频信息失败：视频没有可用的时间刻度") from exc
    try:
        start_pts = int(stream["start_pts"])
    except (KeyError, TypeError, ValueError):
        start_pts = round(Fraction(str(video_start)) / time_base)
    if "matroska" in container.get("format_name", "").split(","):
        tagged_duration = _matroska_video_duration(stream, container, video_start)
        if tagged_duration > 0 and stream_duration <= 0:
            stream_duration = tagged_duration
        elif tagged_duration <= 0:
            # For streamed Matroska even the reported stream duration may be a file bitrate estimate.
            end_pts = _video_packet_end(path, timeout)
            if end_pts is not None and end_pts > start_pts:
                stream_duration = float((end_pts - start_pts) * time_base)
    container_duration = finite_or(container.get("duration"), 0.0)
    duration = stream_duration if stream_duration > 0 else container_duration - max(0, video_start - container_start)
    if duration <= 0:
        raise ValueError("ffprobe 读取视频信息失败：视频没有可用的时长信息，无法按时间抽帧")
    return path, duration, None, _VideoTiming(time_base, start_pts, Fraction(str(container_start)))


def _sample_times(duration, count, start, end, interval, times, max_frames):
    if type(max_frames) is not int or max_frames < 1:
        raise ValueError("max_frames 必须是正整数")
    start = _number(start, "start")
    if times is not None:
        if count is not None or interval is not None or start != 0 or end is not None:
            raise ValueError("times 不能与 count、interval 或时间范围一起使用")
        if not isinstance(times, (list, tuple)) or not times:
            raise ValueError("times 必须是非空的时间列表")
        if len(times) > max_frames:
            raise ValueError(f"抽帧数量超过 max_frames={max_frames}")
        selected = [_number(t, "times") for t in times]
        if any(t < 0 or t >= duration for t in selected):
            raise ValueError(f"每个采样时间必须在 0（含）到 {duration:.6f} 秒（不含）之间")
        return selected
    if count is not None and interval is not None:
        raise ValueError("count 与 interval 只能指定一个")
    end = duration if end is None else _number(end, "end")
    if start < 0 or start >= end or end > duration:
        raise ValueError(f"时间范围必须满足 0 ≤ start < end ≤ {duration:.6f} 秒")
    if interval is not None:
        interval = _number(interval, "interval")
        if interval <= 0:
            raise ValueError("interval 必须大于 0")
        # Keep decimal sampling boundaries exact until converting a timestamp for the decoder.
        first, step, stop = (Fraction(str(value)) for value in (start, interval, end))
        extra = first + max_frames * step
        if extra < stop and float(extra) < end:
            raise ValueError(f"抽帧数量超过 max_frames={max_frames}")
        selected = []
        for index in range(max_frames):
            point = first + index * step
            if point >= stop or float(point) >= end:
                break
            selected.append(float(point))
        return selected
    count = 8 if count is None else count
    if type(count) is not int or count < 1:
        raise ValueError("count 必须是正整数")
    if count > max_frames:
        raise ValueError(f"抽帧数量超过 max_frames={max_frames}")
    return [start + (i + 0.5) * (end - start) / count for i in range(count)]


def _save_frame(image, target, frame_max_edge):
    image = image.convert("RGB")
    if frame_max_edge is not None:
        image.thumbnail((frame_max_edge, frame_max_edge), Image.Resampling.LANCZOS)
    image.save(target, format="PNG")
    return image.size


def _decode_frames(path, ends, times, temp_dir, frame_max_edge, timing, timeout):
    frames = []
    if ends is not None:
        with Image.open(path) as image:
            for index, timestamp in enumerate(times):
                image.seek(bisect.bisect_right(ends, timestamp))
                target = Path(temp_dir) / f"{index:06d}.png"
                width, height = _save_frame(image, target, frame_max_edge)
                frames.append((target, timestamp, width, height))
    else:
        decoded = {}
        for index, timestamp in enumerate(times):
            target = Path(temp_dir) / f"{index:06d}.png"
            tick = timing.start_pts + Fraction(str(timestamp)) // timing.time_base
            if tick in decoded:
                previous, width, height = decoded[tick]
                shutil.copyfile(previous, target)
                frames.append((target, timestamp, width, height))
                continue
            seek_us = max(0, math.floor((tick * timing.time_base - timing.container_start) * 1_000_000))
            # Seek to a keyframe, then work in presentation order. The fps filter keeps the last
            # frame at time zero (at or before the request) when the first later frame reaches it.
            choose_frame = f"settb={timing.time_base},setpts='gt(PTS,{tick})*ceil(1/TB)',fps=1:start_time=0:eof_action=pass"
            result = _run_media(
                ["ffmpeg", "-nostdin", "-v", "error", "-copyts", "-noaccurate_seek", "-ss", f"{seek_us}us",
                 "-i", str(path), "-map", "0:v:0", "-vf", choose_frame, "-frames:v", "1", "-y", str(target)],
                action=f"{timestamp:.3f} 秒抽帧", timeout=timeout,
            )
            if not target.is_file() or target.stat().st_size == 0:
                raise ValueError(f"ffmpeg {timestamp:.3f} 秒抽帧失败：{result.stderr.strip() or '没有可解码的画面'}")
            with Image.open(target) as image:
                width, height = _save_frame(image, target, frame_max_edge)
            decoded[tick] = (target, width, height)
            frames.append((target, timestamp, width, height))
    return frames


def extract_frames(source: str, out_dir: str, *, count: int | None = None,
                   start: float = 0.0, end: float | None = None,
                   interval: float | None = None, times: list[float] | None = None,
                   frame_max_edge: int | None = None, prefix: str = "frame",
                   max_frames: int = 200, timeout: float | None = None):
    """按时间从 GIF 或视频导出 PNG 图片，返回时长和每张图的路径、采样时间与尺寸。

    source 是本地文件；out_dir 是输出目录。默认将全长均分为 8 段，取每段中点；
    count 可调数量，start/end 可选时间范围，interval 改为从 start 按秒间隔抽帧；
    times 是明确的秒数列表，与 count、interval 和范围互斥。end 和文件时长不含末端。
    frame_max_edge 可限制每帧长边；prefix 为文件名前缀；max_frames 默认最多 200 张。
    不覆盖已存在的帧；视频需要 ffmpeg 与 ffprobe，缺依赖或解码失败会抛出异常。
    视频采样时间是请求的位置，画面取该时刻正在显示的实际帧。
    timeout 以秒限制每次 ffprobe 或 ffmpeg 调用。默认等待命令完成。
    """
    if timeout is not None:
        timeout = _number(timeout, "timeout")
        if timeout <= 0:
            raise ValueError("timeout 必须大于 0")
    if frame_max_edge is not None and (type(frame_max_edge) is not int or frame_max_edge <= 0):
        raise ValueError("frame_max_edge 必须是正整数")
    if not isinstance(prefix, str) or not prefix or prefix in (".", "..") or Path(prefix).name != prefix:
        raise ValueError("prefix 必须是不含目录的文件名前缀")
    path, duration, ends, timing = _media_info(source, timeout)
    selected = _sample_times(duration, count, start, end, interval, times, max_frames)
    destination = Path(out_dir).expanduser()
    destination.mkdir(parents=True, exist_ok=True)
    targets = [destination / f"{prefix}-{i + 1:04d}.png" for i in range(len(selected))]
    for target in targets:
        if target.exists() or target.is_symlink():
            raise FileExistsError(f"输出文件已存在：{target}")
    created = []
    with tempfile.TemporaryDirectory(prefix="shot-sheet-frames-") as temp_dir:
        frames = _decode_frames(path, ends, selected, temp_dir, frame_max_edge, timing, timeout)
        try:
            for (temporary, _, _, _), target in zip(frames, targets):
                with temporary.open("rb") as src, target.open("xb") as dst:
                    created.append(target)
                    shutil.copyfileobj(src, dst)
        except Exception:
            for target in created:
                target.unlink(missing_ok=True)
            raise
    return {"source": str(path), "duration": duration,
            "frames": [{"path": str(target), "time": timestamp, "width": width, "height": height}
                       for target, (_, timestamp, width, height) in zip(targets, frames)]}


def _time_label(seconds):
    total_ms = round(seconds * 1000)
    minutes, milliseconds = divmod(total_ms, 60000)
    seconds, milliseconds = divmod(milliseconds, 1000)
    return f"{minutes:02d}:{seconds:02d}.{milliseconds:03d}"


def media_sheet(source: str, out: str, *, count: int | None = None,
                start: float = 0.0, end: float | None = None,
                interval: float | None = None, times: list[float] | None = None,
                frame_max_edge: int | None = None, max_frames: int = 200,
                title: str | None = None, subtitle: str | None = None,
                cols: int = 2, notes: list[tuple[str, str]] | None = None,
                cell: tuple[int, int] = (1200, 750), max_edge: int = 3900,
                upscale: bool = True, overwrite: bool = False, timeout: float | None = None):
    """从 GIF 或视频抽帧并拼图，返回成品尺寸、素材时长和各帧采样时间。

    抽帧参数与 extract_frames 相同；title、subtitle、cols、notes、cell 和 max_edge
    与 sheet 相同。默认等比放大小帧，可用 upscale=False 关闭；默认不覆盖成品，
    明确设置 overwrite=True 才覆盖已有输出文件。标签显示请求采样时间；临时帧
    在完成或失败后清理，不修改输入文件。timeout 以秒限制每次 ffprobe 或 ffmpeg 调用。
    """
    from . import sheet

    output = Path(out).expanduser()
    if output.resolve() == Path(source).expanduser().resolve():
        raise ValueError("输出不能与输入文件相同")
    if output.exists() and not overwrite:
        raise FileExistsError(f"输出文件已存在：{output}")
    with tempfile.TemporaryDirectory(prefix="shot-sheet-media-") as temp_dir:
        result = extract_frames(source, temp_dir, count=count, start=start, end=end,
                                interval=interval, times=times, frame_max_edge=frame_max_edge,
                                max_frames=max_frames, timeout=timeout)
        panels = [(frame["path"], _time_label(frame["time"])) for frame in result["frames"]]
        with tempfile.NamedTemporaryFile(prefix=".shot-sheet-", suffix=output.suffix or ".png",
                                         dir=output.parent, delete=False) as temporary:
            temp_output = Path(temporary.name)
        try:
            rendered = sheet(panels, str(temp_output), title=title, subtitle=subtitle,
                             cols=cols, notes=notes, cell=cell, max_edge=max_edge, upscale=upscale)
            if overwrite:
                os.replace(temp_output, output)
            else:
                os.link(temp_output, output)
        finally:
            temp_output.unlink(missing_ok=True)
    return {"out": str(output), "width": rendered["width"], "height": rendered["height"],
            "duration": result["duration"],
            "frames": [{"time": frame["time"]} for frame in result["frames"]]}
