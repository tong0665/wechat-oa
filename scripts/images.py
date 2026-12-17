#!/usr/bin/env python3
"""Offline image inventory, numbered proofs and non-destructive article exports."""

import argparse
from collections import defaultdict
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import re
import stat
import sys
import unicodedata

from PIL import Image, ImageDraw, ImageFont, ImageOps


LIMIT = 1024 * 1024
COLS, ROWS, TILE = 6, 8, 196
PAGE = COLS * ROWS
# Keep unsupported image extensions visible to reviewers, without opening documents.
Image.init()
IMAGE_EXTS = set(Image.registered_extensions()) - {".pdf", ".ps", ".eps", ".mpg", ".mpeg"}
IMAGE_EXTS.update(".webp .avif .heic .heif .hif .svg .svgz .raw .dng .cr2 .cr3 .nef .arw .orf .jxl".split())
DECODERS = [fmt for fmt in ("JPEG", "PNG", "WEBP", "BMP", "GIF", "TIFF", "AVIF")
            if fmt in Image.OPEN]


def _order(item):
    name = item[0]
    parts = re.split(r"([0-9]+)", unicodedata.normalize("NFKC", name).casefold())
    return [int(s) if i % 2 else s for i, s in enumerate(parts)], name


def _read(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("原图不存在或已改为链接")
    return path.read_bytes()


def _decode(data):
    with Image.open(BytesIO(data), formats=DECODERS) as source:
        if getattr(source, "n_frames", 1) != 1:
            raise ValueError("动图或多页图片，请先确认要使用的静态版本")
        source.load()
        unchanged = source.getexif().get(274, 1) == 1 and (
            source.format == "PNG" or
            (source.format == "JPEG" and source.mode in {"L", "RGB"})
        )
        im = ImageOps.exif_transpose(source)
        return im, source.format, unchanged


def _convert(im):
    transparent = "A" in im.getbands() or "transparency" in im.info
    return im.convert("RGBA" if transparent else "RGB")


def _encode(im):
    """Preserve the full frame. Downsize only the working copy if needed."""
    im = _convert(im)
    alpha = im.mode == "RGBA"
    if len(im.info.get("icc_profile") or b"") > 128 * 1024:
        im.info.pop("icc_profile", None)
    while True:
        for quality in ((None,) if alpha else (95, 88, 80)):
            buf = BytesIO()
            if alpha:
                im.save(buf, format="PNG", optimize=True)
            else:
                im.save(buf, format="JPEG", quality=quality, optimize=True)
            if buf.tell() < LIMIT:
                return buf.getvalue(), ".png" if alpha else ".jpg"
        if max(im.size) == 1:
            raise ValueError("图片无法压缩至微信正文限制内")
        scale = min(.9, .94 * (LIMIT / buf.tell()) ** .5)
        edge = max(1, int(max(im.size) * scale))
        im.thumbnail((edge, edge), Image.Resampling.LANCZOS)


def export_image(record, directory, stem):
    """Write a manifest entry to a fresh assets directory. Return its Path."""
    if not isinstance(stem, str) or not re.fullmatch(r"[\w-]+", stem):
        raise ValueError("文件名应为不带路径和扩展名的文字、数字、下划线或短横线")
    original = Path(record["path"])
    data = _read(original)
    if hashlib.sha256(data).hexdigest() != record["sha256"]:
        raise ValueError(f"原图已变化，请重新盘点 {record['name']}")
    im, fmt, unchanged = _decode(data)
    if unchanged and len(data) < LIMIT:
        suffix = ".png" if fmt == "PNG" else ".jpg"
    else:
        data, suffix = _encode(im)
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    output = directory / (stem + suffix)
    if output.is_symlink() or output.resolve() == original.resolve():
        raise ValueError("目标路径不能是链接或原图")
    if output.is_file() and output.read_bytes() == data:
        return output
    with output.open("xb") as f:
        f.write(data)
    return output


def _collect(inputs, output, result):
    roots = [Path(p).expanduser().absolute() for p in inputs]
    files = {}

    def visit(path, name, explicit=False):
        if path.is_symlink() or path.name.startswith("."):
            result["skipped"].append(name)
            return
        if os.name == "nt":
            try:
                entry = path.lstat()
            except OSError:
                result["errors"].append({"name": name, "reason": "路径无效或无法读取"})
                return
            if (entry.st_file_attributes & stat.FILE_ATTRIBUTE_HIDDEN
                    or entry.st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT):
                result["skipped"].append(name)
                return
        if path.resolve() == output:
            return
        if path.is_dir():
            try:
                children = sorted(path.iterdir(), key=lambda p: p.name)
            except OSError:
                result["errors"].append({"name": name or ".", "reason": "无法列出目录"})
                return
            for child in children:
                visit(child, f"{name}/{child.name}" if name else child.name)
        elif not path.is_file():
            result["errors"].append({"name": name, "reason": "路径无效或无法读取"})
        elif explicit or path.suffix.lower() in IMAGE_EXTS:
            files.setdefault(path.resolve(), name)
        else:
            result["skipped"].append(name)

    for path in roots:
        if path.resolve() == output or output in path.resolve().parents:
            raise ValueError("请将盘点输出目录和输入素材分开")
        visit(path, "" if len(roots) == 1 and path.is_dir() else path.name, True)
    return sorted(((name, p) for p, name in files.items()), key=_order)


def _sheet(output, result, items, font):
    cols = min(COLS, len(items))
    rows = (len(items) + cols - 1) // cols
    page = Image.new("RGB", (cols * TILE, rows * (TILE + 27)), "#f5f6f7")
    draw = ImageDraw.Draw(page)
    for pos, (num, thumb) in enumerate(items):
        x, y = pos % cols * TILE, pos // cols * (TILE + 27)
        xy = x + (TILE - thumb.width) // 2, y + (TILE - thumb.height) // 2
        page.paste(thumb, xy, thumb if thumb.mode == "RGBA" else None)
        draw.text((x + TILE // 2, y + TILE + 10), f"{num:03}", fill="#1c3648",
                  font=font, anchor="mm")
    filename = f"sheet-{len(result['sheets']) + 1:03}.jpg"
    with (output / filename).open("xb") as f:
        page.save(f, "JPEG", quality=89)
    result["sheets"].append(filename)
    items.clear()


def scan(inputs, output):
    """Write private work files; expose relative names only in the proof sheets."""
    output = Path(output).expanduser().resolve()
    result = dict(images=[], sheets=[], errors=[], skipped=[], duplicates=[])
    files = _collect(inputs, output, result)
    output.mkdir(parents=True, exist_ok=True)
    if (output / "manifest.json").exists() or any(output.glob("sheet-*.jpg")):
        raise FileExistsError("该目录已有盘点文件，请选择新的工作目录")
    hashes, items = defaultdict(list), []
    try:
        font = ImageFont.load_default(size=17)
    except TypeError:  # Pillow 10.0
        font = ImageFont.load_default()
    for name, path in files:
        try:
            data = _read(path)
            im, fmt, _ = _decode(data)
            width, height = im.size
            im.thumbnail((TILE - 6, TILE - 6), Image.Resampling.LANCZOS)
            thumb = _convert(im)
        except (OSError, SyntaxError, ValueError, EOFError, Image.DecompressionBombError) as e:
            message = str(e) if isinstance(e, ValueError) else "文件损坏、无法读取或格式不受支持"
            result["errors"].append({"name": name, "reason": message})
            continue
        num = len(result["images"]) + 1
        digest = hashlib.sha256(data).hexdigest()
        hashes[digest].append(num)
        result["images"].append(dict(id=num, name=name, path=str(path), sha256=digest,
                                     width=width, height=height, format=fmt, bytes=len(data)))
        items.append((num, thumb))
        if len(items) == PAGE:
            _sheet(output, result, items, font)
    if items:
        _sheet(output, result, items, font)
    result["duplicates"] = [ids for ids in hashes.values() if len(ids) > 1]
    manifest = output / "manifest.json"
    fd = os.open(manifest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
        f.write("\n")
    return result


def main():
    parser = argparse.ArgumentParser(description="盘点本地图片，生成编号小样和私有清单")
    cmd = parser.add_subparsers(required=True).add_parser("scan")
    cmd.add_argument("--output", type=Path, required=True, help="新工作目录")
    cmd.add_argument("inputs", type=Path, nargs="+", help="图片或文件夹")
    args = parser.parse_args()
    try:
        report = scan(args.inputs, args.output)
    except (ValueError, OSError) as e:
        print(f"盘点未完成，{e}", file=sys.stderr)
        return 1
    print(f"可用 {len(report['images'])} 张，内容相同 {len(report['duplicates'])} 组，"
          f"跳过 {len(report['skipped'])} 项，异常 {len(report['errors'])} 项。")
    for entry in report["errors"]:
        print(entry["name"], entry["reason"], file=sys.stderr)
    if not report["images"]:
        print("没有可读图片，请核对输入。", file=sys.stderr)
    return 1 if report["errors"] or not report["images"] else 0


if __name__ == "__main__":
    sys.exit(main())
