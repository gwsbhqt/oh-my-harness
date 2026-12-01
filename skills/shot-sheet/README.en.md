[中文](README.md) | English

# shot-sheet

[← oh-my-harness](../../README.en.md)

Arrange screenshots into labeled, numbered contact sheets, build before/after comparisons, draw numbered bounding boxes, or sample GIF/video frames into a timeline sheet. Runs strictly locally with no browser, desktop app, or DSH instance required.

## Installation and entry points

Requires Python 3.10+ and Pillow 10+. Video frame extraction also requires system `ffmpeg` and `ffprobe` (not needed for GIFs or static images); Chinese labels require an installed CJK font (PingFang on macOS, Noto Sans CJK on Linux).

```sh
uv tool install ./skills/shot-sheet
shot-sheet --help
# If uv's tool bin directory is not on PATH:
"$(uv tool dir --bin)/shot-sheet" --help
```

Running directly from source requires the sibling `skills/_shared` directory:

```sh
uv run --project skills/shot-sheet shot-sheet --help
uv run --script skills/shot-sheet/scripts/shot-sheet --help
```

Expose this directory on the agent's skill search path: Python kernels read [PYSKILL.md](PYSKILL.md) (`skills.shot_sheet`, with Pillow 10+ provisioned automatically); CLI agents read [SKILL.md](SKILL.md). Standalone Python projects can `import shot_sheet`.

## Operations

| Command / Function | Purpose |
| --- | --- |
| `sheet` | Arrange screenshots into a titled, numbered grid (`label_position="below"` / `--label-position below` moves captions underneath) |
| `compare` | Render side-by-side before/after pairs |
| `annotate` | Draw numbered red boxes using upright pixel coordinates or `[0, 1]` ratios |
| `media-sheet` / `media_sheet` | Sample GIF or video frames by elapsed time (default: 8 interval midpoints, max 200) into one sheet |
| `extract-frames` / `extract_frames` | Export individual frames by `times`, `interval`, or `count` |

```sh
shot-sheet sheet --panels '[["first.png","First screen"],["second.png","Second screen"]]' --out review.png --cols 2
shot-sheet compare --pairs '[["before.png","after.png","Overview"]]' --out comparison.png
shot-sheet annotate --image page.png --boxes '[[120,300,400,200]]' --out annotated.png
shot-sheet media-sheet --source demo.gif --out timeline.png --count 8 --cols 4
shot-sheet extract-frames --source demo.mp4 --out-dir frames --times '[1.0,3.5,8.0]'
```

See the [CLI reference](references/cli.md), [image functions](src/shot_sheet/__init__.py), [media functions](src/shot_sheet/media.py), and [shared rules](references/common.md) for full signatures and error handling.

## Limits and overwrite rules

- Default maximum output edge is `3900` pixels; EXIF orientation is normalized before layout and box placement.
- `extract_frames` never overwrites existing files; `media_sheet` refuses overwrite unless `overwrite=True` is passed; `sheet`, `compare`, and `annotate` overwrite the target `out` path.
- Missing CJK fonts emit a `RuntimeWarning` and fall back to Pillow's default font.

## Tests and license

```sh
uv sync --project skills/shot-sheet --extra test
uv run --offline --no-sync --project skills/shot-sheet python -m pytest skills/shot-sheet/tests -q
# Generate visual review fixtures (output directory must not already exist):
uv run --offline --no-sync --project skills/shot-sheet python skills/shot-sheet/tests/render_fixture.py skills/shot-sheet/.artifacts/review
```

Tests synthesize images and GIFs on the fly (plus MP4/MOV/MKV/WebM when FFmpeg is present) and validate sdist-to-wheel builds in an isolated venv. The CLI adapter reuses `skills/_shared/agentkit/cli.py` and bundles it at build time.

MIT. See [LICENSE](LICENSE).
