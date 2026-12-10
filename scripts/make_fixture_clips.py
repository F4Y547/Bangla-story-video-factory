"""Generate clearly-labelled test clips for pipeline validation.

These are NOT generated animation. They are synthetic slate clips used to verify
that import, timing, subtitles and the FFmpeg renderer work end to end without a
Google Flow account. Every file is stamped "FIXTURE" on screen and its database
row is marked source='fixture'.

Usage:
    python scripts/make_fixture_clips.py <project_id> [--size 1920x1080]
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sqlmodel import select  # noqa: E402

from app.config import settings  # noqa: E402
from app.db import get_session, init_db  # noqa: E402
from app.models import Project, Shot  # noqa: E402

PALETTE = ["0x24344d", "0x2f4858", "0x33658a", "0x1f2d3d", "0x3a5068", "0x264653"]


def _drawtext_filter(shot_key: str, index: int, font: str) -> str:
    text = f"FIXTURE  {shot_key}  t=%{{pts\\:hms}}"
    escaped_font = font.replace("\\", "/").replace(":", "\\:")
    return (
        f"drawtext=fontfile='{escaped_font}':text='{text}':"
        f"fontcolor=white:fontsize=44:x=(w-text_w)/2:y=(h-text_h)/2,"
        f"drawtext=fontfile='{escaped_font}':text='TEST FOOTAGE - NOT GENERATED ANIMATION':"
        f"fontcolor=0xffcc66:fontsize=28:x=(w-text_w)/2:y=h-90"
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("project_id")
    parser.add_argument("--size", default="1920x1080")
    parser.add_argument("--out", default="")
    args = parser.parse_args()

    width, height = (int(x) for x in args.size.lower().split("x"))
    font = "C:/Windows/Fonts/arial.ttf"
    if not Path(font).exists():
        font = str(next(iter(Path("C:/Windows/Fonts").glob("*.ttf")), ""))

    init_db()
    out_dir = Path(args.out) if args.out else ROOT.parent / "storage" / f"fixtures_{args.project_id}"
    out_dir.mkdir(parents=True, exist_ok=True)

    with get_session() as session:
        project = session.get(Project, args.project_id)
        if project is None:
            print(f"unknown project {args.project_id}")
            return 1
        shots = session.exec(
            select(Shot).where(Shot.project_id == project.id).order_by(Shot.shot_key)
        ).all()
        if not shots:
            print("no shots; run the script stage first")
            return 1

        for i, shot in enumerate(shots):
            duration = max(1.0, float(shot.duration_seconds or 4.0))
            target = out_dir / f"{shot.shot_key}_take1.mp4"
            colour = PALETTE[i % len(PALETTE)]
            cmd = [
                settings.ffmpeg, "-hide_banner", "-y", "-loglevel", "error",
                "-f", "lavfi",
                "-i", f"color=c={colour}:s={width}x{height}:r=30:d={duration:.2f}",
                "-vf", _drawtext_filter(shot.shot_key, i, font),
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "28",
                "-pix_fmt", "yuv420p", "-an", str(target),
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True)
            if proc.returncode != 0:
                print(f"FAILED {shot.shot_key}: {proc.stderr[-300:]}")
                return 2
            print(f"  {target.name}  {duration:.2f}s")

    print(f"\nWrote {len(shots)} fixture clips to {out_dir}")
    print("These are synthetic slates for pipeline testing, not generated animation.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
