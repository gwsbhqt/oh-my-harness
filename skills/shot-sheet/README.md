中文 | [English](README.en.md)

# shot-sheet

[← oh-my-harness](../../README.md)

把多张截图排成带标题和编号的审查图、制作改前改后对比图、绘制编号红框，或按时间从 GIF 与视频抽帧拼图。纯本机运行，不上传素材，也不依赖浏览器、桌面应用或 DSH 实例。

## 安装与入口

需要 Python 3.10+ 与 Pillow 10+。视频抽帧还需系统提供 `ffmpeg` 和 `ffprobe`（GIF 与静态图不需要）；中文标题需要可用 CJK 字体（macOS 默认使用 PingFang，Linux 可装 Noto Sans CJK）。

```sh
uv tool install ./skills/shot-sheet
shot-sheet --help
# 若 PATH 未包含 tool bin 目录：
"$(uv tool dir --bin)/shot-sheet" --help
```

从源码运行需保留相邻的 `skills/_shared`：

```sh
uv run --project skills/shot-sheet shot-sheet --help
uv run --script skills/shot-sheet/scripts/shot-sheet --help
```

Agent 使用时将其加入宿主技能路径：Python 内核读 [PYSKILL.md](PYSKILL.md) 并调用 `skills.shot_sheet`（DSH 与 Antigravity 内核会自动准备 Pillow 10+）；命令行助手读 [SKILL.md](SKILL.md)。普通 Python 项目安装后可直接 `import shot_sheet`。

## 常用操作

| 命令 / 函数 | 作用 |
| --- | --- |
| `sheet` | 将多张图排成网格审查图（`label_position="below"` / `--label-position below` 可把标题放图片下方） |
| `compare` | 成对并排展示改前与改后截图 |
| `annotate` | 按摆正后的像素坐标或 `[0, 1]` 相对比例绘制编号红框 |
| `media-sheet` / `media_sheet` | 按时间从 GIF 或视频抽帧（默认等分 8 段取中点，上限 200 帧）并拼成单张总览图 |
| `extract-frames` / `extract_frames` | 按 `times`、`interval` 或 `count` 导出独立帧文件 |

```sh
shot-sheet sheet --panels '[["first.png","第一屏"],["second.png","第二屏"]]' --out review.png --cols 2
shot-sheet compare --pairs '[["before.png","after.png","总览"]]' --out comparison.png
shot-sheet annotate --image page.png --boxes '[[120,300,400,200]]' --out annotated.png
shot-sheet media-sheet --source demo.gif --out timeline.png --count 8 --cols 4
shot-sheet extract-frames --source demo.mp4 --out-dir frames --times '[1.0,3.5,8.0]'
```

完整签名见 [命令参考](references/cli.md)、[图像函数](src/shot_sheet/__init__.py) 与 [媒体函数](src/shot_sheet/media.py)；失败、取消与清理约定见 [共用规则](references/common.md)。

## 输出限制与覆盖保护

- 成品长边默认不超过 `3900` 像素；按 EXIF 摆正后的方向排版与标注。
- `extract_frames` 始终拒绝覆盖已有目标文件；`media_sheet` 默认拒绝覆盖，需显式 `overwrite=True`；`sheet`、`compare`、`annotate` 会覆写指定的 `out` 路径。
- 缺少 CJK 字体时会发出 `RuntimeWarning` 并回退到 Pillow 默认字体，中文可能显示为方块。

## 测试与许可

```sh
uv sync --project skills/shot-sheet --extra test
uv run --offline --no-sync --project skills/shot-sheet python -m pytest skills/shot-sheet/tests -q
# 生成离线视觉验收图（目标目录必须尚不存在）：
uv run --offline --no-sync --project skills/shot-sheet python skills/shot-sheet/tests/render_fixture.py skills/shot-sheet/.artifacts/review
```

测试现场合成图片与 GIF（若系统有 FFmpeg 则覆盖 MP4/MOV/MKV/WebM），并构建 wheel 与 sdist 在隔离虚拟环境中验证脱离源码树的安装与 CLI 输出。命令行适配器复用 `skills/_shared/agentkit/cli.py` 并在构建时打入包内。

MIT。见 [LICENSE](LICENSE)。
