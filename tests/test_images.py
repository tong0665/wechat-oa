"""Offline image workflow checks using only synthetic files."""

import json
from pathlib import Path
import random
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import images


class ImageChecks(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.src = self.root / "冬天 素材"
        self.src.mkdir()
        self.work = self.root / "工作"
        self.assets = self.root / "交付" / "assets"

    def test_scan_natural_duplicates_hidden_links_and_overlap(self):
        sub = self.src / "图片"
        sub.mkdir()
        original = sub / "图10.JPG"
        Image.new("RGB", (20, 47), "teal").save(original)
        (sub / "图2.jpg").write_bytes(original.read_bytes())
        (sub / ".hidden.jpg").write_bytes(original.read_bytes())
        (sub / "描述.txt").write_text("test", encoding="utf-8")
        try:
            (sub / "链接.jpg").symlink_to(original)
            (sub / "循环").symlink_to(self.src, target_is_directory=True)
        except OSError:
            pass  # Windows may require administrator privileges to create links.
        result = images.scan([self.src], self.work)
        self.assertEqual(result["duplicates"], [[1, 2]])
        self.assertEqual([r["name"] for r in result["images"]],
                         ["图片/图2.jpg", "图片/图10.JPG"])
        self.assertEqual(result, json.loads((self.work / "manifest.json").read_text("utf-8")))
        with Image.open(self.work / result["sheets"][0]) as thumb:
            thumb.verify()
        # A repeated input path remains one image, unlike another file with the same bytes.
        repeated = images.scan([original, original, sub], self.root / "again")
        self.assertEqual(len(repeated["images"]), 2)
        out = images.export_image(result["images"][0], self.assets, "01")
        self.assertEqual(out.read_bytes(), original.read_bytes())
        self.assertEqual(images.export_image(result["images"][0], self.assets, "01"), out)

    def test_orientation_and_cmyk(self):
        pic = self.src / "photo.jpg"
        exif = Image.Exif()
        exif[274] = 6
        Image.new("CMYK", (80, 120), (0, 52, 71, 0)).save(pic, exif=exif)
        before = pic.read_bytes()
        rec = images.scan([pic], self.work)["images"][0]
        self.assertEqual((rec["width"], rec["height"]), (120, 80))
        with Image.open(images.export_image(rec, self.assets, "02")) as im:
            self.assertEqual(im.size, (120, 80))
            self.assertEqual(im.mode, "RGB")
            self.assertEqual(im.getexif().get(274, 1), 1)
        self.assertEqual(before, pic.read_bytes())

    def test_cli_mixed_paths(self):
        folder = self.src / "相册"
        folder.mkdir()
        first = self.src / "照片.png"
        Image.new("RGBA", (31, 29), (212, 124, 48, 205)).save(first)
        Image.new("RGB", (17, 33), "green").save(folder / "2.bmp")
        args = [sys.executable, "-B", images.__file__, "scan", "--output", str(self.work),
                str(folder), str(first)]
        subprocess.run(args, capture_output=True, check=True)
        records = json.loads((self.work / "manifest.json").read_text("utf-8"))["images"]
        self.assertEqual({r["name"] for r in records}, {"照片.png", "相册/2.bmp"})
        for rec in records:
            out = images.export_image(rec, self.assets, f"image-{rec['id']:02}")
            if rec["format"] == "PNG":
                self.assertEqual(out.read_bytes(), first.read_bytes())
            else:
                self.assertEqual(out.suffix, ".jpg")

    def test_alpha_and_oversized_photos(self):
        rng = random.Random(20)
        Image.frombytes("RGBA", (720, 480), rng.randbytes(720 * 480 * 4)).save(self.src / "a.png")
        Image.frombytes("RGB", (1380, 920), rng.randbytes(1380 * 920 * 3)).save(
            self.src / "b.jpg", quality=98)
        records = images.scan([self.src], self.work)["images"]
        self.assertEqual(len(records), 2)
        for rec, mode in zip(records, ("RGBA", "RGB")):
            self.assertGreaterEqual(rec["bytes"], 1024**2)
            out = images.export_image(rec, self.assets, str(rec["id"]))
            self.assertLess(out.stat().st_size, 1024**2)
            with Image.open(out) as im:
                self.assertEqual(im.mode, mode)
                self.assertAlmostEqual(im.width / im.height, 1.5, places=2)

    def test_bad_and_animated_files_are_reported_without_losing_valid_ones(self):
        Image.new("RGB", (21, 18), "red").save(self.src / "ok.png")
        (self.src / "broken.jpg").write_bytes(b"not a photo")
        (self.src / "logo.svg").write_text("<svg/>", encoding="utf-8")
        Image.new("RGB", (4, 4), "red").save(
            self.src / "gif.gif", save_all=True,
            append_images=[Image.new("RGB", (4, 4), "blue")])
        cmd = [sys.executable, "-B", images.__file__, "scan", "--output", str(self.work),
               str(self.src)]
        self.assertNotEqual(subprocess.run(cmd, capture_output=True).returncode, 0)
        result = json.loads((self.work / "manifest.json").read_text("utf-8"))
        self.assertEqual([rec["name"] for rec in result["images"]], ["ok.png"])
        self.assertEqual({entry["name"] for entry in result["errors"]},
                         {"broken.jpg", "logo.svg", "gif.gif"})

    def test_multiple_pages_and_no_overwrite(self):
        template = self.src / "0.png"
        Image.new("RGBA", (24, 20), (150, 155, 170, 10)).save(template)
        for n in range(1, images.PAGE + 1):
            (self.src / f"{n}.png").write_bytes(template.read_bytes())
        result = images.scan([self.src], self.src / "local work")
        self.assertEqual(len(result["sheets"]), 2)
        rec = result["images"][0]
        with self.assertRaises(ValueError):
            images.export_image(rec, self.src, "0")
        with self.assertRaises(ValueError):
            images.export_image(rec, self.assets, "../foo")
        self.assets.mkdir(parents=True)
        (self.assets / "01.png").write_bytes(b"existing file")
        with self.assertRaises(FileExistsError):
            images.export_image(rec, self.assets, "01")
        self.assertEqual((self.assets / "01.png").read_bytes(), b"existing file")
        template.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            images.export_image(rec, self.assets, "02")


if __name__ == "__main__":
    unittest.main()
