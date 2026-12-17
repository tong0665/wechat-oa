"""Local end-to-end checks against generated images only."""
import json
from pathlib import Path
import subprocess
import sys
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch
import zipfile
from PIL import Image

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE / "scripts"))
import compose
import images
import layouts
import wechat_draft as draft


def issue(number, ids, style):
    return {"theme":f"主题 {number}", "title":f"标题 {number}", "digest":f"摘要 {number}",
            "intro":f"开篇 {number}", "interaction":f"你更喜欢第 {number} 组吗？", "style":style,
            "cover":{"id":ids[0],"focus":[.3,.4]}, "groups":[{"title":"小组","ids":ids}]}


class BuildTests(unittest.TestCase):
    def setUp(self):
        t = TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.base = Path(t.name).resolve()
        self.source = self.base/"我的图片"
        self.source.mkdir()
        for i in range(1, 9):
            im = Image.new("RGB", (100 + i*5, 131), (i*29, 80, 133))
            im.save(self.source / f"{i}.png")
        self.manifest = self.base/"private"/"manifest.json"
        self.report = images.scan([self.source], self.manifest.parent)
        self.plan_path = self.base/"plan.json"
        self.out = self.base/"冬日 图文"
        self.plan = {"issues":[issue(1, [1, 2, 3, 4], "rally"), issue(2, [6, 5, 8, 7], "letter")]}

    def build(self, revise=False):
        compose.write(self.plan_path, self.plan)
        with patch.object(draft, 'call_api', side_effect=AssertionError("unexpected network")), \
                patch.object(draft, 'read_credentials', side_effect=AssertionError("unexpected credential access")):
            return compose.compose(self.manifest, self.plan_path, 2, self.out, revise, True)

    def test_review_and_specific_cover_change(self):
        before = self.build()
        self.assertEqual([r["image_count"] for r in before], [4,4])
        for i in [1, 2]:
            d = self.out/f"{i:02}"
            m = compose.read(d/"article.json")
            self.assertEqual((m['author'], m['need_open_comment'], m['only_fans_can_comment']), ('sweet',1,0))
            a = (d/"article.html").read_text(encoding="utf-8")
            self.assertIn(a, (d/"preview.html").read_text(encoding="utf-8"))
            self.assertGreater(a.index('id="interaction"'), a.rindex('<img'))
            self.assertTrue(a.endswith(self.plan["issues"][i-1]["interaction"] + "</section></section>"))
        compose.write(self.out/"02"/".wechat-state.json", {"media_id":"test-id"})
        original = self.out/"01"/"review.json"
        previous = compose.read(original)
        previous["created_at"] = "2000-01-01T00:00:00Z"
        compose.write(original, previous)
        self.plan["issues"][1]["cover"]["id"] = 8
        after = self.build(True)
        self.assertEqual(compose.read(original),previous)
        self.assertNotEqual(before[1]['review_sha256'],after[1]['review_sha256'])
        self.assertEqual(before[1]['files']['article.html'],after[1]['files']['article.html'])
        self.assertEqual(compose.read(self.out/"02"/".wechat-state.json")["media_id"],'test-id')
        with zipfile.ZipFile(self.out.with_suffix(".zip")) as z:
            self.assertIsNone(z.testzip())
            self.assertFalse(any(".wechat" in n or "manifest.json" in n or ".env" in n for n in z.namelist()))
            self.assertTrue(all(str(self.base).encode() not in z.read(n) for n in z.namelist()))

    def test_stop_on_manual_edits(self):
        self.build()
        f = self.out/"01"/"article.html"
        original = f.read_text(encoding="utf-8")
        content = original+"<p>手工修改</p>"
        compose.write(f, content)
        with self.assertRaises(draft.DraftError):
            self.build(True)
        preview = f.parent/"preview.html"
        compose.write(preview, preview.read_text(encoding="utf-8").replace(original, content))
        with patch("builtins.print"):
            draft.stage(f.parent)
        self.plan["issues"][1]["cover"]["id"] = 8
        with self.assertRaises(ValueError):
            self.build(True)
        self.assertEqual(f.read_text(encoding='utf-8'),content)

    def test_missing_duplicate_or_reused_look(self):
        with self.assertRaises(ValueError):
            compose.validate(self.report,self.plan,1)
        for attr,val in [("style","rally"), ("interaction",self.plan["issues"][0]["interaction"]),
                         ("cover",{"id":1}), ("groups",[{"title":"X","ids":[6,6,8,7]}])]:
            with self.subTest(attr=attr), patch.dict(self.plan["issues"][1],{attr:val}), self.assertRaises(ValueError):
                self.build()
        self.assertFalse(self.out.exists())

    def test_all_layouts_with_long_series(self):
        for style in layouts.STYLES:
            obj = issue(1,list(range(1,83)),style)
            rows = [{"file":f"assets/{n:03}.jpg","ratio":1} for n in range(82)]
            html = layouts.render(obj,[rows])
            parsed = draft.ArticleHTML(html)
            self.assertEqual([img["src"] for _,_,img in parsed.images],[p["file"] for p in rows])
            self.assertLess(len(html)-sum(len(r['file']) for r in rows)+82*165,20000)

    def test_isolated_installation(self):
        destination = self.base/"新电脑"
        with patch.dict("os.environ",{"CODEX_HOME":str(destination)}):
            cmd = [sys.executable, "-B", str(HERE/"install.py")]
            subprocess.run(cmd,check=True,capture_output=True)
            self.assertNotEqual(subprocess.run(cmd,capture_output=True).returncode,0)
            folder = destination/"skills"/"wechat-oa"
            self.assertFalse((folder/".env").exists())
            compose.write(self.plan_path,self.plan)
            subprocess.run([sys.executable,"-B",str(folder/"scripts"/"compose.py"),
                            "--manifest",str(self.manifest),"--out",str(self.out),
                            "--count","2","--plan",str(self.plan_path)],cwd=self.base,check=True,capture_output=True)
            self.assertTrue((self.out/"02"/"review.json").is_file())


if __name__ == "__main__":
    unittest.main()
