#!/usr/bin/env python3
"""
heic_jpg_conv.py

Convert HEIC/HEIF to JPG and copy/resize JPG/JPEG files into an output folder (preserves subfolders).

Usage:
  ./heic_jpg_conv.py INPUT_FOLDER [options]

Output:
  By default, writes to: ~/Downloads/<INPUT_FOLDER_NAME>/

Arguments:
  INPUT_FOLDER            Folder containing .heic/.heif and/or .jpg/.jpeg files

Options:
  --output DIR            Base output directory (default: ~/Downloads)
  --quality N             JPEG quality 1-100 (default: 90)
  --strip                 Strip metadata (smaller files)
  --overwrite             Overwrite existing output files
  --recursive             Include subfolders
  --workers N             Parallel workers (default: 4)
  --max-size WxH          Max resolution (default: 1920x1080). No upscaling.

Examples:
  ./heic_jpg_conv.py ~/Pictures/Album
  ./heic_jpg_conv.py ~/Pictures/Album --recursive --max-size 2560x1440 --quality 88 --strip
  ./heic_jpg_conv.py ~/Pictures/Album --output /tmp/exports --overwrite
"""

import argparse
import shutil
import subprocess
from pathlib import Path
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
import threading
import os

HEIC_EXTS = {".heic", ".heif"}
JPG_EXTS = {".jpg", ".jpeg"}
print_lock = threading.Lock()


def check_imagemagick():
    cmd = shutil.which("convert")
    if not cmd:
        print("ERROR: ImageMagick 'convert' not found. Install: sudo apt install imagemagick", file=sys.stderr)
        sys.exit(1)

    try:
        out = subprocess.check_output([cmd, "-list", "format"], text=True, stderr=subprocess.STDOUT)
    except subprocess.CalledProcessError as e:
        print("ERROR: Failed to run ImageMagick. Output:\n", e.output, file=sys.stderr)
        sys.exit(1)

    if "HEIC" not in out and "heic" not in out:
        print(
            "ERROR: ImageMagick has no HEIC/HEIF support.\n"
            "Install libheif and reinstall ImageMagick:\n"
            "  sudo apt install libheif1 libheif-examples imagemagick\n",
            file=sys.stderr,
        )
        sys.exit(1)

    return cmd


def parse_max_size(s: str):
    if "x" not in s.lower():
        raise ValueError("max-size must be like 1920x1080")
    w, h = s.lower().split("x", 1)
    return int(w), int(h)


def get_dimensions(identify_cmd: str, src: Path):
    try:
        out = subprocess.check_output([identify_cmd, "-format", "%w %h", str(src)], text=True, stderr=subprocess.DEVNULL)
        w, h = out.strip().split()
        return int(w), int(h)
    except Exception:
        return None


def imagemagick_resize_to_jpg(convert_cmd: str, src: Path, dst: Path, quality: int, strip: bool, max_size: str):
    dst.parent.mkdir(parents=True, exist_ok=True)  # <-- creates subfolders in output

    args = [
        convert_cmd,
        str(src),
        "-auto-orient",
        "-resize", f"{max_size}>",
    ]
    if strip:
        args += ["-strip"]
    args += ["-quality", str(quality), str(dst)]

    subprocess.run(args, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def convert_heic_to_jpg(convert_cmd: str, src: Path, dst: Path, quality: int, strip: bool, overwrite: bool, max_size: str):
    if dst.exists() and not overwrite:
        return ("CONVERT SKIP", src.name, None)

    try:
        imagemagick_resize_to_jpg(convert_cmd, src, dst, quality, strip, max_size)
        return ("CONVERT OK", str(src), None)
    except subprocess.CalledProcessError as e:
        return ("CONVERT FAIL", str(src), e.stderr.decode(errors="replace").strip())


def jpg_copy_or_resize(convert_cmd: str, identify_cmd: str, src: Path, dst: Path,
                       quality: int, strip: bool, overwrite: bool, max_size: str, max_w: int, max_h: int):
    if dst.exists() and not overwrite:
        return ("JPG SKIP", src.name, None)

    dst.parent.mkdir(parents=True, exist_ok=True)  # <-- creates subfolders in output

    dims = get_dimensions(identify_cmd, src)

    # If already <= max size, fast copy
    if dims:
        w, h = dims
        if w <= max_w and h <= max_h:
            try:
                shutil.copy2(src, dst)
                return ("JPG COPY OK", str(src), None)
            except Exception as e:
                return ("JPG COPY FAIL", str(src), str(e))

    # Otherwise resize/re-encode
    try:
        imagemagick_resize_to_jpg(convert_cmd, src, dst, quality, strip, max_size)
        return ("JPG RESIZE OK", str(src), None)
    except subprocess.CalledProcessError as e:
        return ("JPG RESIZE FAIL", str(src), e.stderr.decode(errors="replace").strip())


def out_path_preserve_structure(input_dir: Path, out_dir: Path, src: Path, force_jpg: bool):
    rel = src.relative_to(input_dir)
    dst = out_dir / rel
    if force_jpg:
        dst = dst.with_suffix(".jpg")
    return dst


def main():
    parser = argparse.ArgumentParser(description="Parallel HEIC->JPG conversion + JPG resize into ~/Downloads/<FolderName>")
    parser.add_argument("input_folder", help="Folder containing .heic/.heif and/or .jpg/.jpeg files")
    parser.add_argument("--output", default=str(Path.home() / "Downloads"),
                        help="Base output directory (default: ~/Downloads)")
    parser.add_argument("--quality", type=int, default=90, help="JPEG quality (default: 90)")
    parser.add_argument("--strip", action="store_true", help="Strip metadata to reduce file size")
    parser.add_argument("--overwrite", action="store_true", help="Overwrite existing output files")
    parser.add_argument("--recursive", action="store_true", help="Also process files in subfolders")
    parser.add_argument("--workers", type=int, default=4,
                        help="Number of parallel workers (default: min(8, cpu_count))")
    parser.add_argument("--max-size", default="1920x1080",
                        help="Max output resolution WIDTHxHEIGHT (default: 1920x1080)")
    args = parser.parse_args()

    input_dir = Path(args.input_folder).expanduser().resolve()
    if not input_dir.is_dir():
        print(f"ERROR: Not a directory: {input_dir}", file=sys.stderr)
        sys.exit(1)

    base_out = Path(args.output).expanduser().resolve()
    out_dir = base_out / input_dir.name
    out_dir.mkdir(parents=True, exist_ok=True)

    convert_cmd = check_imagemagick()
    identify_cmd = shutil.which("identify")
    if not identify_cmd:
        print("ERROR: ImageMagick 'identify' not found.", file=sys.stderr)
        sys.exit(1)

    max_w, max_h = parse_max_size(args.max_size)

    pattern = "**/*" if args.recursive else "*"
    files = [p for p in input_dir.glob(pattern) if p.is_file()]

    heic_files = sorted([p for p in files if p.suffix.lower() in HEIC_EXTS])
    jpg_files = sorted([p for p in files if p.suffix.lower() in JPG_EXTS])

    total_tasks = len(jpg_files) + len(heic_files)
    if total_tasks == 0:
        print("No HEIC/HEIF or JPG/JPEG files found.")
        sys.exit(0)

    cpu = os.cpu_count() or 4
    workers = args.workers if args.workers and args.workers > 0 else min(8, cpu)

    print(f"Input folder:  {input_dir}")
    print(f"Output folder: {out_dir}")
    print(f"Recursive:     {args.recursive}")
    print(f"JPG files:     {len(jpg_files)}")
    print(f"HEIC files:    {len(heic_files)}")
    print(f"Total tasks:   {total_tasks}")
    print(f"Workers:       {workers}")
    print(f"Max size:      {args.max_size} (no upscaling)")
    print("-" * 60)

    futures = []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for src in jpg_files:
            dst = out_path_preserve_structure(input_dir, out_dir, src, force_jpg=False)
            futures.append(ex.submit(
                jpg_copy_or_resize,
                convert_cmd, identify_cmd, src, dst,
                args.quality, args.strip, args.overwrite,
                args.max_size, max_w, max_h
            ))

        for src in heic_files:
            dst = out_path_preserve_structure(input_dir, out_dir, src, force_jpg=True)
            futures.append(ex.submit(
                convert_heic_to_jpg,
                convert_cmd, src, dst,
                args.quality, args.strip, args.overwrite,
                args.max_size
            ))

        done_count = 0
        converted = jpg_copied = jpg_resized = skipped = failed = 0

        for fut in as_completed(futures):
            status, fname, err = fut.result()
            done_count += 1

            if status == "CONVERT OK":
                converted += 1
            elif status == "JPG COPY OK":
                jpg_copied += 1
            elif status == "JPG RESIZE OK":
                jpg_resized += 1
            elif status.endswith("SKIP"):
                skipped += 1
            elif status.endswith("FAIL"):
                failed += 1

            with print_lock:
                # fname is full relative path string now
                print(f"[{done_count}/{total_tasks}] {status}: {fname}", flush=True)
                if err:
                    print(f"    -> {err}", file=sys.stderr, flush=True)

    print("-" * 60)
    print("DONE")
    print(f"Converted HEIC: {converted}")
    print(f"JPG copied:     {jpg_copied}")
    print(f"JPG resized:    {jpg_resized}")
    print(f"Skipped:        {skipped}")
    print(f"Failed:         {failed}")
    print(f"Output folder:  {out_dir}")


if __name__ == "__main__":
    main()
