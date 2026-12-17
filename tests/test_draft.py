"""Offline checks for the review gate and WeChat draft lifecycle."""

from argparse import Namespace
import contextlib
import hashlib
import io
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import zlib

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "scripts"), *sys.path]):
    import wechat_draft as draft


def png(value):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    pixels = zlib.compress(bytes((0, value)))
    header = struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", pixels) + chunk(b"IEND", b"")


class DraftTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "雪日 01"
        self.root.mkdir()
        for i, name in enumerate(["a.png", "b.png", "wide.png", "square.png"]):
            (self.root / name).write_bytes(png(i))
        draft.write_json(self.root / "article.json", {
            "title": "冬日", "digest": "初雪", "content_html": "article.html",
            "cover": "wide.png", "cover_square": "square.png",
            "pic_crop_235_1": "0_0_1_1", "pic_crop_1_1": "0.1_0_0.525532_1",
        })
        self.write_body("你那边下雪了吗？")
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.stack.enter_context(patch.object(draft, "urlopen", side_effect=AssertionError("network")))
        self.credentials = self.stack.enter_context(patch.object(
            draft, "read_credentials", return_value=("mock-account", "mock-secret")))
        self.api = self.stack.enter_context(patch.object(draft, "call_api", side_effect=self.fake_api))
        self.calls = []
        self.saved = None

    def read(self, name):
        return json.loads((self.root / name).read_text(encoding="utf-8"))

    def write_body(self, ending):
        body = '<section><img src="a.png"/><img src="b.png"/><img src="a.png"/>' + ending + '</section>'
        (self.root / "article.html").write_text(body, encoding="utf-8")
        (self.root / "preview.html").write_text(f"<article>{body}</article>", encoding="utf-8")

    def stage(self):
        return draft.stage(self.root)["review_sha256"]

    def sync(self, sha, message="推送"):
        args = Namespace(review_sha=sha, approval=message, env_file=self.root / "unused.env")
        draft.create(self.root, args)

    def fake_api(self, endpoint, *, payload=None, file_bytes=None, **unused):
        self.calls.append(endpoint)
        if endpoint == "stable_token":
            return {"access_token": "mock-token"}
        if endpoint == "media/uploadimg":
            digest = hashlib.sha256(file_bytes).hexdigest()
            return {"url": f"https://mmbiz.qpic.cn/png/{digest}/0"}
        if endpoint == "material/add_material":
            return {"media_id": "mock-cover"}
        if endpoint in {"draft/add", "draft/update"}:
            if endpoint == "draft/update":
                self.assertEqual((payload["media_id"], payload["index"]), ("mock-id", 0))
                item = payload["articles"]
            else:
                item, = payload["articles"]
            self.saved = dict(item)
            self.saved["content"] = item["content"].replace(" src=", " data-src=").replace('/0"', '/640"')
            crops = []
            for field, ratio in (("pic_crop_235_1", "2.35_1"), ("pic_crop_1_1", "1_1")):
                values = map(float, item[field].split("_"))
                crops.append(dict(zip(("x1", "y1", "x2", "y2"), values), ratio=ratio))
            self.saved["cover_info"] = {"crop_percent_list": crops}
            return {"media_id": "mock-id"} if endpoint == "draft/add" else {"errcode": 0}
        if endpoint == "draft/get":
            self.assertEqual(payload["media_id"], "mock-id")
            return {"news_item": [self.saved]}
        if endpoint == "draft/batchget":
            return {"total_count": 1, "item": [
                {"media_id": "mock-id", "content": {"news_item": [self.saved]}}]}
        self.fail(f"Unexpected endpoint {endpoint}")

    def test_stage_is_offline_and_freezes_preview(self):
        sha = self.stage()
        self.assertEqual(self.stage(), sha)
        review = self.read("review.json")
        self.assertEqual(review["image_count"], 3)
        self.assertIn("preview.html", review["files"])
        self.assertEqual(self.read("article.json")["author"], "sweet")
        self.assertEqual(review["status"], "awaiting_approval")
        self.credentials.assert_not_called()
        self.api.assert_not_called()

    def test_cli_stage(self):
        argv = ["wechat_draft.py", "stage", "--article-dir", str(self.root)]
        with patch.object(sys, "argv", argv):
            self.assertEqual(draft.main(), 0)
        self.assertTrue(self.read("review.json")["review_sha256"])
        self.credentials.assert_not_called()
        self.api.assert_not_called()

    def test_lock_contention(self):
        with draft.article_lock(self.root):
            with self.assertRaises(BlockingIOError), draft.article_lock(self.root):
                self.fail("同一期不应出现两个并发写入者")
        with draft.article_lock(self.root):
            pass

    def test_windows_lock_uses_first_byte(self):
        fake = Mock()
        with patch.object(draft.os, "name", "nt"), patch.dict(sys.modules, {"msvcrt": fake}):
            with draft.article_lock(self.root):
                pass
            self.assertEqual(fake.locking.call_args.args[1:], (fake.LK_NBLCK, 1))
            fake.locking.side_effect = PermissionError(draft.errno.EACCES, "busy")
            with self.assertRaises(BlockingIOError), draft.article_lock(self.root):
                self.fail("锁已占用")

    def test_preview_must_match(self):
        (self.root / "preview.html").write_text("旧预览", encoding="utf-8")
        with self.assertRaises(draft.DraftError):
            self.stage()

    def test_approval_phrases(self):
        for message in ("推送", "推送第2期", "只推送第 1、3 期", "这版可以，推送到草稿箱",
                        "没问题 可以推送", "可以的 直接推送", "审核通过，推送草稿", "请全部推送",
                        "推送一下吧", "推送全部4期", "这四期没问题，直接推送到公众号后台的草稿箱"):
            with self.subTest(message=message):
                self.assertTrue(draft.explicit_approval(message))

    def test_partial_scope_before_upload(self):
        self.root = self.root.rename(self.root.parent / "02")
        version = self.stage()
        for message in ("只推送第1期", "推送第三期", "推送第1,3期", "第十一至十三期推送"):
            with self.subTest(message=message), self.assertRaises(draft.DraftError):
                self.sync(version, message)
        self.credentials.assert_not_called()
        self.api.assert_not_called()
        self.sync(version, "只推送第2期")
        self.assertTrue(self.read("draft_result.json")["verified"])
        self.assertTrue(draft.in_scope("12", "推送第十一到十三期"))
        self.assertTrue(draft.in_scope("03", "推送第1、3期"))

    def test_no_approval_no_credentials(self):
        sha = self.stage()
        for message in ("", "谢谢", "好的", "审核通过", "别推送", "推送吗", "可以推送？", "何时推送",
                        "不推送第2期", "推送！撤回", "我说推送时再推送", "修改后再推送", "群发"):
            with self.subTest(message=message), self.assertRaises(draft.DraftError):
                self.sync(sha, message)
        self.assertFalse((self.root / "approval.json").exists())
        self.credentials.assert_not_called()
        self.api.assert_not_called()

    def test_edit_invalidates_review_and_previous_hash(self):
        old_sha = self.stage()
        for name in ("a.png", "wide.png", "square.png", "article.html", "article.json", "preview.html"):
            path = self.root / name
            original = path.read_bytes()
            path.write_bytes(original + b" ")
            with self.subTest(name=name), self.assertRaises(draft.DraftError):
                self.sync(old_sha)
            path.write_bytes(original)
        self.write_body("你最喜欢哪一张？")
        self.assertNotEqual(self.stage(), old_sha)
        with self.assertRaises(draft.DraftError):
            self.sync(old_sha)
        self.credentials.assert_not_called()
        self.api.assert_not_called()

    def test_sync_reuse_and_update(self):
        sha = self.stage()
        self.sync(sha, "这版可以，推送到草稿箱")
        self.assertEqual(self.read("approval.json")["user_message"], "这版可以，推送到草稿箱")
        self.assertTrue(self.read("draft_result.json")["verified"])
        self.assertEqual(self.read("draft_verified.json")["news_item"][0]["author"], "sweet")
        body = (self.root / "wechat-content.html").read_text(encoding="utf-8")
        self.assertEqual(self.read("draft_payload.json")["articles"][0]["content"], body)
        self.assertEqual(body.count("https://mmbiz.qpic.cn/"), 3)
        self.sync(sha)
        self.assertEqual(self.calls.count("draft/add"), 1)
        self.assertNotIn("draft/update", self.calls)
        self.write_body("雪后最想见到谁？")
        next_sha = self.stage()
        self.sync(next_sha)
        self.assertEqual(self.calls.count("draft/update"), 1)
        self.assertEqual(self.calls.count("media/uploadimg"), 2)
        self.assertEqual(self.calls.count("material/add_material"), 1)
        self.assertEqual(self.read("draft_result.json")["review_sha256"], next_sha)
        self.assertEqual(self.read("draft_result.json")["media_id"], "mock-id")
        self.assertIn("雪后最想见到谁？", self.saved["content"])

    def test_resume_after_uncertain_create(self):
        sha = self.stage()

        def delayed(endpoint, **kwargs):
            result = self.fake_api(endpoint, **kwargs)
            if endpoint == "draft/add":
                raise draft.DraftError("timeout", uncertain=True)
            return result

        self.api.side_effect = delayed
        with self.assertRaises(draft.DraftError):
            self.sync(sha)
        self.assertIn("pending", self.read(".wechat-state.json"))
        self.api.side_effect = self.fake_api
        self.sync(sha)
        self.assertEqual(self.calls.count("draft/add"), 1)
        self.assertIn("draft/batchget", self.calls)
        self.assertTrue(self.read("draft_result.json")["verified"])

    def test_saved_difference_is_not_success(self):
        sha = self.stage()
        self.sync(sha)
        self.saved["content"] += "追加文本"
        with self.assertRaises(draft.DraftError):
            self.sync(sha)
        self.assertFalse(self.read("draft_result.json")["verified"])

    def test_different_account_stops_before_network(self):
        sha = self.stage()
        self.sync(sha)
        self.api.reset_mock()
        self.credentials.return_value = ("another-mock-account", "unused-secret")
        with self.assertRaises(draft.DraftError):
            self.sync(sha)
        self.api.assert_not_called()


if __name__ == "__main__":
    unittest.main()
