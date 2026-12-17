#!/usr/bin/env python3
"""Build and stage a local, reviewable series from an editorial plan. No network."""
import argparse
from collections import Counter
from contextlib import ExitStack, redirect_stdout
import csv
import hashlib
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import zipfile

from PIL import Image, ImageOps

import images
import layouts
import wechat_draft as draft


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write(path, value):
    # The exact same UTF-8 bytes are used on different operating systems.
    if not isinstance(value, str):
        value = json.dumps(value, ensure_ascii=False, indent=2) + "\n"
    path.write_bytes(value.encode("utf-8"))


def required(obj, keys):
    for key in keys.split():
        if not isinstance(obj.get(key), str) or not obj[key].strip():
            raise ValueError(f"缺少非空文字字段 {key}")


def validate(report, plan, count):
    if report.get("errors"):
        raise ValueError("盘点中还有异常图片，请先处理，不能直接漏排。")
    records = {p["id"]: p for p in report["images"]}
    if not records or len(records) != len(report["images"]):
        raise ValueError("盘点结果为空或有重复编号。")
    issues = plan["issues"]
    if not isinstance(issues, list) or len(issues) != count or count < 1:
        raise ValueError("计划与用户要求的期数不符。")
    used, looks, colors = [], set(), set()
    for i, item in enumerate(issues, 1):
        required(item, "theme title digest style intro interaction")
        style = item["style"]
        if style not in layouts.STYLES:
            raise ValueError(f"第 {i} 期样式未知，请选择 {', '.join(layouts.STYLES)}")
        if not item["groups"]:
            raise ValueError(f"第 {i} 期还没有分组。")
        ids, modes = [], []
        for group in item["groups"]:
            required(group, "title")
            mode = group.get("layout", layouts.STYLES[style][3])
            if mode not in layouts.LAYOUTS:
                raise ValueError(f"未知布局 {mode}")
            modes.append(mode)
            if not group["ids"] or any(type(n) is not int for n in group["ids"]):
                raise ValueError("每个分组都需要一组整数图片编号。")
            ids.extend(group["ids"])
        cover = item["cover"]
        if type(cover["id"]) is not int or cover["id"] not in ids:
            raise ValueError(f"第 {i} 期必须从本期选封面。")
        x, y = cover.get("focus", [.5, .5])
        if not (0 <= x <= 1 and 0 <= y <= 1 and 1 <= cover.get("zoom", 1) <= 10):
            raise ValueError("封面焦点坐标须在 0 到 1 之间，放大倍数在 1 到 10 之间。")
        key = (style, tuple(dict.fromkeys(modes)))
        palette = layouts.palette(item)
        if key in looks or palette in colors:
            raise ValueError(f"第 {i} 期重复了前面的版式或色板，请调整。")
        looks.add(key)
        colors.add(palette)
        used.extend(ids)
    for key in ("theme", "title", "digest", "intro", "interaction"):
        if len({item[key].strip() for item in issues}) != count:
            raise ValueError(f"各期的 {key} 应分别创作。")
    seen = Counter(used)
    if set(used) != set(records) or len(used) != len(records):
        raise ValueError(f"缺图 {sorted(set(records)-set(used))}，重复 {sorted(n for n in seen if seen[n]>1)}，"
                         f"不存在的编号 {sorted(set(used)-set(records))}")
    return records


def covers(spec, record, folder):
    """Crop the chosen photo around a reviewed focus point. Never retouch the source."""
    x, y = spec.get("focus", [.5, .5])
    raw = Path(record["path"]).read_bytes()
    if hashlib.sha256(raw).hexdigest() != record["sha256"]:
        raise ValueError("封面原图已变化，请重新盘点。")
    with Image.open(io.BytesIO(raw)) as src:
        im = ImageOps.exif_transpose(src).convert("RGBA")
    canvas = Image.new("RGB", im.size, "white")
    canvas.paste(im, mask=im.getchannel("A"))
    width, height = im.size
    crop_w = min(width, height * 2.35) / spec.get("zoom", 1)
    crop_h = crop_w / 2.35
    left = max(0, min(width - crop_w, x * width - crop_w / 2))
    top = max(0, min(height - crop_h, y * height - crop_h / 2))
    wide = canvas.resize((1880, 800), Image.Resampling.LANCZOS,
                         box=(left, top, min(width, left+crop_w), min(height, top+crop_h)))
    sx = max(0, min(1080, round((x * width - left) / crop_w * 1880 - 400)))
    wide.save(folder / "cover-wide.jpg", quality=95, subsampling=0)
    wide.crop((sx, 0, sx+800, 800)).save(folder / "cover-square.jpg", quality=95, subsampling=0)
    return f"{sx/1880:.6f}_0_{(sx+800)/1880:.6f}_1"


def csv_cell(value):
    value = str(value)
    return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value


def build_issue(item, number, records, directory, writer, defaults):
    assets = directory / "assets"
    assets.mkdir(parents=True)
    groups, order = [], []
    for group in item["groups"]:
        photos = []
        for n in group["ids"]:
            src = records[n]
            idx = len(order) + 1
            dst = images.export_image(src, assets, f"{idx:03}")
            rel = f"assets/{dst.name}"
            with Image.open(dst) as im:
                photos.append({"file": rel, "ratio": im.width / im.height})
            order.append(rel)
            writer.writerow([number, idx, csv_cell(group["title"]), n, csv_cell(src["name"]),
                             f"{number:02}/{rel}", src['sha256'], hashlib.sha256(dst.read_bytes()).hexdigest()])
        groups.append(photos)
    crop = covers(item["cover"], records[item["cover"]["id"]], assets)
    meta = dict(title=item["title"], digest=item["digest"], content_html="article.html",
                cover="assets/cover-wide.jpg", cover_square="assets/cover-square.jpg",
                content_source_url="", pic_crop_235_1="0_0_1_1", pic_crop_1_1=crop)
    for key, base in draft.DRAFT_DEFAULTS.items():
        meta[key] = item.get(key, defaults.get(key, base))
    html = layouts.render(item, groups)
    parsed = draft.ArticleHTML(html)
    if [attrs["src"] for _, _, attrs in parsed.images] != order:
        raise ValueError(f"第 {number} 期图片顺序有误。")
    estimated = len(html) - sum(map(len, order)) + len(order) * 165
    if estimated >= 20000:
        print(f"第 {number} 期替换微信图片网址后预计有 {estimated} 字符，请检查篇幅和分组。", file=sys.stderr)
    write(directory/"article.json", meta)
    write(directory/"article.html", html)
    write(directory/"preview.html", layouts.preview(item, groups, number, meta, html))
    with redirect_stdout(io.StringIO()):
        review = draft.stage(directory)
    return review


def compose(manifest, plan_path, count, out, revise=False, archive=False):
    plan = read(plan_path)
    report = read(manifest)
    records = validate(report, plan, count)
    if out.is_symlink():
        raise ValueError("输出目录不能是符号链接。")
    out = out.resolve()
    if any(out in Path(r["path"]).resolve().parents for r in records.values()):
        raise ValueError("请将交付目录与原素材分开。")
    marker = ".wechat-oa.json"
    archive_path = out.with_name(out.name + ".zip")
    if revise:
        if not (out/marker).is_file() or read(out/marker).get("count") != count:
            raise ValueError("只能在原批次目录按原期数修订。")
    elif (out.exists() and (not out.is_dir() or any(out.iterdir()))) or (archive and archive_path.exists()):
        raise ValueError("请使用新的输出目录。修改原批次请使用 --revise。")
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent, prefix=".wechat-oa-") as tmp, ExitStack() as locks:
        temp = Path(tmp)
        files = ["index.html", "images.csv"]
        reviews = []
        with (temp/"images.csv").open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["期次", "顺序", "分组", "图片编号", "相对文件名", "交付文件", "原图 SHA256", "交付 SHA256"])
            for i, item in enumerate(plan["issues"], 1):
                sub = f"{i:02}"
                review = build_issue(item, i, records, temp/sub, writer, plan.get("defaults", {}))
                reviews.append(review)
                files.extend(f"{sub}/{f}" for f in [*review["files"], "review.json"])
        write(temp/"index.html", layouts.index(plan, [r["image_count"] for r in reviews]))
        write(temp/marker, {"count": count, "reviews": [r["review_sha256"] for r in reviews]})
        keep = set()
        if revise:
            previous = read(out/marker)["reviews"]
            if len(previous) != count:
                raise ValueError("原批次的审核记录不完整。")
            for i in range(1, count+1):
                d = out/f"{i:02}"
                if d.is_symlink() or not d.is_dir() or (d/".wechat.lock").is_symlink():
                    raise ValueError("修订目录不完整或含符号链接。")
                locks.enter_context(draft.article_lock(d))
                if (d/".wechat-state.json").exists() and read(d/".wechat-state.json").get("pending"):
                    raise ValueError(f"第 {i} 期上次同步状态未知，请先核对草稿。")
                current = draft.load_article(d)[-1]
                new = reviews[i-1]["review_sha256"]
                if current not in {previous[i-1], new}:
                    raise ValueError(f"第 {i} 期有计划外改动，已停止以保留原稿。请先将定制改动同步回排版计划。")
                if current == new:
                    saved = read(d/"review.json")
                    if (saved.get("review_sha256") == current and
                            saved.get("files") == reviews[i-1]["files"]):
                        reviews[i-1] = saved
                        (temp/d.name/"review.json").write_bytes((d/"review.json").read_bytes())
                        keep.add(d.name)
            if any((out/f).resolve() != out/f for f in files + [marker]):
                raise ValueError("交付路径含符号链接，请核对。")
        if archive:
            with zipfile.ZipFile(temp/"bundle.zip", "w", zipfile.ZIP_DEFLATED, compresslevel=2) as z:
                for f in files:
                    z.write(temp/f, arcname=f"{out.name}/{f}")
        # Commit only reviewed public files. Keep per-issue sync history and unrelated files.
        out.mkdir(exist_ok=True)
        for f in files + [marker]:
            if f.split("/")[0] in keep:
                continue
            (out/f).parent.mkdir(parents=True, exist_ok=True)
            (temp/f).replace(out/f)
        if archive:
            (temp/"bundle.zip").replace(archive_path)
    return reviews


def main():
    parser = argparse.ArgumentParser(description="按本地选题计划生成公众号图文、预览和分期审核记录")
    for key in ("manifest", "plan", "out"):
        parser.add_argument("--"+key, type=Path, required=True)
    parser.add_argument("--count", type=int, required=True, help="用户要求的期数")
    parser.add_argument("--revise", action="store_true", help="按原期号修改既有批次，保留同步记录")
    parser.add_argument("--zip", action="store_true", help="只打包审稿文件")
    args = parser.parse_args()
    try:
        reviews = compose(args.manifest, args.plan, args.count, args.out, args.revise, args.zip)
    except (OSError, KeyError, TypeError, ValueError, draft.DraftError) as exc:
        print(f"排版未完成，{exc}", file=sys.stderr)
        return 1
    for i, r in enumerate(reviews, 1):
        print(f"{i:02}　{r['title']}　{r['image_count']} 张　{r['review_sha256']}")
    print(f"仅本地待审　{args.out/'index.html'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
