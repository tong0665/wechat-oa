#!/usr/bin/env python3
"""离线生成公众号图文审核版本，收到明确推送指令后同步对应版本到草稿箱。"""

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import errno
import hashlib
import html
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen
import uuid

API = "https://api.weixin.qq.com/cgi-bin/"
IMAGE_HOSTS = {"mmbiz.qpic.cn", "mmbiz.qlogo.cn"}
DRAFT_DEFAULTS = {"author": "sweet", "need_open_comment": 1, "only_fans_can_comment": 0}


class DraftError(RuntimeError):
    def __init__(self, message, uncertain=False):
        super().__init__(message)
        self.uncertain = uncertain


@contextmanager
def article_lock(root):
    """Lock this issue, releasing the OS lock automatically if the process exits."""
    with (root / ".wechat.lock").open("a+b") as lock:
        if os.name == "nt":
            import msvcrt

            lock.seek(0)
            try:
                # Windows byte-range locks may extend past the end of an empty file.
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise BlockingIOError from exc
                raise
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def write_json(path, value):
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


class ArticleHTML(HTMLParser):
    def __init__(self, content):
        super().__init__(convert_charrefs=True)
        self.content = content
        self.images = []
        self.text = []
        self.line_starts = [0] + [match.end() for match in re.finditer("\n", content)]
        self.feed(content)
        self.close()

    def handle_starttag(self, tag, attrs):
        forbidden = {"html", "head", "body", "script", "style", "link", "iframe", "object",
                     "embed", "form", "input", "button", "svg", "canvas", "video", "audio"}
        if tag in forbidden:
            raise DraftError(f"正文请使用内联样式片段，发现不支持的标签 {tag}。")
        for key, value in attrs:
            if key.startswith("on") or (value and re.match(r"\s*javascript\s*:", value, re.I)):
                raise DraftError("正文含脚本属性，请移除后重新审核。")
            if key == "style" and value and re.search(r"url\s*\(", value, re.I):
                raise DraftError("请将 CSS 背景图片改为普通 img 标签。")
        if tag == "img":
            attributes = dict(attrs)
            if not attributes.get("src") or sum(key == "src" for key, _ in attrs) != 1:
                raise DraftError("每个 img 标签必须包含一个 src 属性。")
            line, column = self.getpos()
            start = self.line_starts[line - 1] + column
            self.images.append((start, start + len(self.get_starttag_text()), attributes))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)

    def handle_data(self, value):
        self.text.append(value)


def local_file(root, source):
    if not isinstance(source, str) or not source:
        raise DraftError("素材路径不能为空。")
    parsed = urlparse(source)
    if parsed.scheme or parsed.netloc or parsed.query or parsed.fragment or Path(source).is_absolute():
        raise DraftError(f"审核稿需使用本地相对图片路径，{source}。")
    path = (root / source).resolve()
    if root not in path.parents or not path.is_file():
        raise DraftError(f"引用文件须位于本期交付目录内，{source}。")
    return path


def validate_image(data, name, limit):
    header = data[:8]
    if header.startswith(b"\xff\xd8"):
        mime = "image/jpeg"
    elif header == b"\x89PNG\r\n\x1a\n":
        mime = "image/png"
    else:
        raise DraftError(f"请先将图片导出为 JPEG 或 PNG，{name}。")
    if len(data) >= limit:
        raise DraftError(f"图片体积超过接口预检上限，{name}。")
    return mime


def load_article(root, *, fill_defaults=False):
    metadata_bytes = local_file(root, "article.json").read_bytes()
    metadata = json.loads(metadata_bytes.decode("utf-8-sig"))
    required = {"title", "digest", "content_html", "cover"}
    if not isinstance(metadata, dict) or not required.issubset(metadata):
        raise DraftError("article.json 缺少 title、digest、content_html 或 cover。")
    for key in ("title", "digest", "author", "content_source_url"):
        if not isinstance(metadata.get(key, ""), str):
            raise DraftError(f"article.json 的 {key} 需为字符串。")
    if not metadata["title"].strip() or len(metadata["title"].encode("utf-8")) > 64:
        raise DraftError("标题不能为空，预检上限为 UTF-8 64 字节。")
    if len(metadata["digest"]) > 120 or len(metadata.get("author", "")) > 16:
        raise DraftError("摘要预检上限为 120 字，作者为 16 字。")
    if len(metadata.get("content_source_url", "").encode()) > 1024:
        raise DraftError("原文链接需小于等于 1 KiB。")
    for key in ("need_open_comment", "only_fans_can_comment"):
        if metadata.get(key, 0) not in (0, 1):
            raise DraftError(f"{key} 只能为 0 或 1。")
    for key in ("pic_crop_235_1", "pic_crop_1_1"):
        if key in metadata:
            try:
                x1, y1, x2, y2 = map(float, metadata[key].split("_"))
            except (AttributeError, TypeError, ValueError):
                raise DraftError(f"{key} 需采用 X1_Y1_X2_Y2 坐标格式。") from None
            if not (0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1):
                raise DraftError(f"{key} 的裁剪坐标无效。")
    content_path = local_file(root, metadata["content_html"])
    content_bytes = content_path.read_bytes()
    content = content_bytes.decode("utf-8-sig")
    if not content.strip() or len(content) >= 20000 or len(content.encode()) >= 1024 * 1024:
        raise DraftError("正文不能为空，需少于 20,000 字符且小于 1 MiB。")
    parsed = ArticleHTML(content)
    sources = list(dict.fromkeys(attributes["src"] for _, _, attributes in parsed.images))
    if "images" in metadata:
        try:
            expected = [item["path"] for item in metadata["images"]]
        except (TypeError, KeyError):
            raise DraftError("可选 images 字段需为包含 path 的对象列表。") from None
        if sources != expected:
            raise DraftError("images 字段需与正文图片首次出现顺序一致。")
    snapshot = {"article.json": metadata_bytes, metadata["content_html"]: content_bytes}
    if (root / "preview.html").exists():
        preview = local_file(root, "preview.html").read_bytes()
        if content not in preview.decode("utf-8-sig"):
            raise DraftError("preview.html 应原样嵌入本期正文，请更新预览并重新审核。")
        snapshot["preview.html"] = preview
    for source in sources:
        path = local_file(root, source)
        data = path.read_bytes()
        validate_image(data, source, 1024 * 1024)
        snapshot[source] = data
    for key in ("cover", "cover_square"):
        if key == "cover" or metadata.get(key):
            path = local_file(root, metadata[key])
            data = snapshot.get(metadata[key])
            if data is None:
                data = path.read_bytes()
            validate_image(data, metadata[key], 10 * 1024 * 1024)
            snapshot[metadata[key]] = data
    # Freeze defaults at review time. Never reinterpret a previously approved draft on upload.
    if fill_defaults and not DRAFT_DEFAULTS.keys() <= metadata.keys():
        metadata = {**DRAFT_DEFAULTS, **metadata}
        write_json(root / "article.json", metadata)
        snapshot["article.json"] = (root / "article.json").read_bytes()
    checksums = {name: hashlib.sha256(data).hexdigest() for name, data in sorted(snapshot.items())}
    revision = hashlib.sha256(json.dumps(checksums, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return metadata, content, parsed, sources, snapshot, checksums, revision


def stage(root):
    root = Path(root).resolve()
    metadata, _, parsed, _, _, checksums, revision = load_article(root, fill_defaults=True)
    review = {"status": "awaiting_approval", "review_sha256": revision, "title": metadata["title"],
              **{key: metadata[key] for key in DRAFT_DEFAULTS},
              "image_count": len(parsed.images), "created_at": now(), "files": checksums}
    write_json(root / "review.json", review)
    print(json.dumps(review, ensure_ascii=False, indent=2))
    return review


def read_credentials(env_file):
    app_id, secret = os.environ.get("WECHAT_APP_ID"), os.environ.get("WECHAT_APP_SECRET")
    if app_id and secret:
        return app_id, secret
    if app_id or secret:
        raise DraftError("请完整设置两个环境变量，或将它们都放在项目 .env，避免混用公众号配置。")
    values = {}
    if env_file and env_file.exists():
        for line in env_file.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.removeprefix("export ").split("=", 1)
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            values[key.strip()] = value
    app_id = values.get("WECHAT_APP_ID")
    secret = values.get("WECHAT_APP_SECRET")
    if not app_id or not secret:
        raise DraftError("请通过环境变量或 --env-file 提供 WECHAT_APP_ID 与 WECHAT_APP_SECRET。")
    return app_id, secret


def call_api(endpoint, *, token=None, payload=None, file=None, file_bytes=None):
    query = {"access_token": token} if token else {}
    if file:
        image_bytes = file.read_bytes() if file_bytes is None else file_bytes
        mime = validate_image(image_bytes, file.name, 10 * 1024 * 1024)
        extension = ".png" if mime == "image/png" else ".jpg"
        boundary = "wechat-" + uuid.uuid4().hex
        data = (f'--{boundary}\r\nContent-Disposition: form-data; name="media"; filename="image{extension}"\r\n'
                f"Content-Type: {mime}\r\n\r\n").encode() + image_bytes
        data += f"\r\n--{boundary}--\r\n".encode()
        content_type = "multipart/form-data; boundary=" + boundary
        if endpoint == "material/add_material":
            query["type"] = "image"
    else:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        content_type = "application/json; charset=utf-8"
    request = Request(API + endpoint + "?" + urlencode(query), data=data,
                      headers={"Content-Type": content_type}, method="POST")
    try:
        with urlopen(request, timeout=60) as response:
            result = json.loads(response.read().decode("utf-8-sig"))
    except HTTPError as error:
        raise DraftError(f"{endpoint} HTTP {error.code}。", uncertain=error.code >= 500) from None
    except (URLError, TimeoutError, OSError):
        raise DraftError(f"{endpoint} 请求失败或超时，需核实处理结果。", uncertain=True) from None
    except (ValueError, UnicodeError):
        raise DraftError(f"{endpoint} 返回无法解析的响应。", uncertain=True) from None
    if not isinstance(result, dict):
        raise DraftError(f"{endpoint} 响应格式异常。", uncertain=True)
    if result.get("errcode", 0):
        message = str(result.get("errmsg", ""))
        secrets = [token, (payload or {}).get("secret"), (payload or {}).get("appid")]
        for value in secrets:
            if value:
                message = message.replace(value, "[redacted]")
        hint = "请将请求出口 IP 加入公众号后台的 IP 白名单。" if result["errcode"] == 40164 else ""
        raise DraftError(f"{endpoint} 微信错误 {result['errcode']}，{message}。{hint}")
    return result


def prepare(root, metadata, content, parsed, sources, snapshot, token, state, state_path):
    uploads = state.setdefault("uploads", {})
    urls = {}
    for source, endpoint, field in [(source, "media/uploadimg", "url") for source in sources] + [
            (metadata["cover"], "material/add_material", "media_id")]:
        path = root / source
        image_bytes = snapshot[source]
        key = endpoint + ":" + hashlib.sha256(image_bytes).hexdigest()
        result = uploads.get(key)
        if not result:
            print("上传素材 " + source, flush=True)
            result = call_api(endpoint, token=token, file=path, file_bytes=image_bytes)
        if not result.get(field):
            raise DraftError(f"{endpoint} 响应缺少 {field}。")
        if field == "url" and urlparse(result["url"]).hostname not in IMAGE_HOSTS:
            raise DraftError("正文图片接口返回了非微信素材域名。")
        uploads[key] = {field: result[field]}
        write_json(state_path, state)
        if field == "url":
            urls[source] = result["url"]
        else:
            cover_media_id = result["media_id"]
    for start, end, attributes in reversed(parsed.images):
        attributes = dict(attributes, src=urls[attributes["src"]])
        tag = "<img " + " ".join(f'{key}="{html.escape(value or "", quote=True)}"'
                                  for key, value in attributes.items()) + "/>"
        content = content[:start] + tag + content[end:]
    if len(content) >= 20000 or len(content.encode()) >= 1024 * 1024:
        raise DraftError("替换图片 URL 后正文超过微信长度限制，请修订后重新审核。")
    article = {key: metadata.get(key, "") for key in ("title", "author", "digest", "content_source_url")}
    for key in ("pic_crop_235_1", "pic_crop_1_1"):
        if key in metadata:
            article[key] = metadata[key]
    article.update(content=content, thumb_media_id=cover_media_id,
                   need_open_comment=metadata.get("need_open_comment", 0),
                   only_fans_can_comment=metadata.get("only_fans_can_comment", 0))
    payload = {"articles": [article]}
    write_json(root / "draft_payload.json", payload)
    (root / "wechat-content.html").write_text(content, encoding="utf-8")
    return payload


class SavedHTML(HTMLParser):
    def __init__(self, content):
        super().__init__(convert_charrefs=True)
        self.text = []
        self.images = []
        self.feed(content)

    def handle_data(self, value):
        self.text.append(value)

    def handle_starttag(self, tag, attrs):
        if tag == "img":
            attrs = dict(attrs)
            url = attrs.get("src") or attrs.get("data-src") or ""
            parsed = urlparse(url)
            # WeChat may change only a trailing display-size suffix, such as /0 to /640.
            base, _, size = parsed.path.rpartition("/")
            self.images.append((parsed.hostname, base if base and size.isdecimal() else parsed.path))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)


def matches(saved, article):
    fields = ("title", "author", "digest", "content_source_url", "thumb_media_id")
    if any(saved.get(key, "") != article.get(key, "") for key in fields):
        return False
    if any(saved.get(key, 0) != article.get(key, 0)
           for key in ("need_open_comment", "only_fans_can_comment")):
        return False
    crops = {item.get("ratio"): item for item in saved.get("cover_info", {}).get("crop_percent_list", [])}
    for field, ratio in (("pic_crop_235_1", "2.35_1"), ("pic_crop_1_1", "1_1")):
        if field in article:
            try:
                expected = list(map(float, article[field].split("_")))
                actual = [float(crops[ratio][key]) for key in ("x1", "y1", "x2", "y2")]
            except (KeyError, TypeError, ValueError):
                return False
            if any(abs(left - right) > 0.000001 for left, right in zip(expected, actual)):
                return False
    left, right = SavedHTML(saved.get("content", "")), SavedHTML(article["content"])
    return "".join(left.text).split() == "".join(right.text).split() and left.images == right.images


def finish(root, token, state, state_path, media_id, revision, article):
    state.update(media_id=media_id, revision=revision, verified=False)
    state.pop("pending", None)
    write_json(state_path, state)
    record = {"status": "created", "media_id": media_id, "review_sha256": revision,
              "title": article["title"], "verified": False, "updated_at": now()}
    write_json(root / "draft_result.json", record)
    verified = call_api("draft/get", token=token, payload={"media_id": media_id})
    write_json(root / "draft_verified.json", verified)
    items = verified.get("news_item", [])
    if len(items) != 1 or not matches(items[0], article):
        raise DraftError("草稿已保存，回读内容与审核版本存在差异，请核对 draft_verified.json。")
    state["verified"] = True
    write_json(state_path, state)
    record.update(verified=True)
    write_json(root / "draft_result.json", record)
    print("草稿保存成功并已回读核验，media_id=" + media_id)


def recover_pending(root, token, state, state_path):
    pending = state["pending"]
    article = pending["payload"]["articles"][0]
    media_id = pending.get("media_id")
    if media_id:
        saved = call_api("draft/get", token=token, payload={"media_id": media_id})
        items = saved.get("news_item", [])
        found = len(items) == 1 and matches(items[0], article)
    else:
        candidates = []
        for offset in range(0, 100, 20):
            result = call_api("draft/batchget", token=token,
                              payload={"offset": offset, "count": 20, "no_content": 0})
            for item in result.get("item", []):
                articles = item.get("content", {}).get("news_item", [])
                if len(articles) == 1 and matches(articles[0], article):
                    candidates.append(item["media_id"])
            if offset + 20 >= result.get("total_count", 0):
                break
        found = len(candidates) == 1
        media_id = candidates[0] if found else None
    if not found:
        raise DraftError("上次保存请求的结果尚未确认。请先在公众号草稿箱核实，再处理状态中的 pending 记录。")
    finish(root, token, state, state_path, media_id, pending["revision"], article)


def explicit_approval(message):
    """Guard against accidental uploads. The caller must still check user intent and issue scope."""
    if not isinstance(message, str):
        return False
    # Preserve commas between issue numbers, e.g. 第1,3期.
    phrase = re.sub(r"(?<=\d)[,，]\s*(?=\d)", "、", message)
    phrase = re.sub(r"[\s，,。！!]+", "", phrase).lower()
    if not phrase or len(phrase) > 160:
        return False
    # Accept only a direct instruction. Arbitrary prose containing “推送” isn't approval.
    number = r"[0-9零〇一二三四五六七八九十百两]+"
    issues = rf"第?{number}(?:期?[、和及至到\-~]第?{number})*期"
    scope = rf"(?:本期|这期|这批|这版|这组|这次|这些|所有期|这?{issues})"
    confirm = r"(?:(?:审核)?没(?:有)?问题|已?审核通过|通过了?|确认|可以了?|可以的|好的?|行|ok)"
    request = r"(?:请|帮我|请帮我|麻烦|麻烦帮我|给我|现在|直接|先|只|仅|全部|都|一起|批量|一并|全都)"
    target = rf"(?:一下)?(?:全部|所有)?(?:{scope})?"
    destination = r"(?:(?:到|至|为|成|进)?(?:微信)?(?:公众号)?(?:后台)?(?:的)?草稿箱?|到(?:微信)?(?:公众号后台|公众号|后台))"
    pattern = (
        rf"(?:{scope})?{confirm}{{0,2}}{request}{{0,3}}(?:把?{scope})?{request}{{0,2}}"
        rf"(?:推送{target}{destination}?|(?:同步|上传|放入|放进|存入|保存){target}{destination})(?:吧|啦|了)?"
    )
    return bool(re.fullmatch(pattern, phrase))


def in_scope(folder, message):
    """Double-check explicit ordinal lists against the numbered compose folders."""
    if not folder.isdecimal() or "第" not in message:
        return True
    issue = int(folder)
    tokens = re.findall(r"[0-9零〇一二三四五六七八九十百两]+|[至到~、和及,，-]", message.split("第", 1)[1])
    digits = str.maketrans("零〇一二三四五六七八九两", "001234567892")
    last, interval = None, False
    for token in tokens:
        value = token.translate(digits)
        if value in ("至", "到", "~", "-"):
            interval = True
            continue
        if value in ("、", "和", "及", ",", "，"):
            interval = False
            continue
        hundreds = 0
        if "百" in value:
            h, value = value.split("百", 1)
            hundreds = int(h or 1) * 100
        if "十" in value:
            t, rest = value.split("十", 1)
            value = str(int(t or 1) * 10 + int(rest or 0))
        number = hundreds + int(value or 0)
        if issue == number or (interval and last is not None and last <= issue <= number):
            return True
        last, interval = number, False
    return False


def create(root, args):
    root = Path(root).resolve()
    metadata, content, parsed, sources, snapshot, _, revision = load_article(root)
    review_path = root / "review.json"
    if not review_path.exists():
        raise DraftError("请先执行 stage 并向用户交付审核。")
    review = json.loads(review_path.read_text())
    if not isinstance(review, dict) or review.get("review_sha256") != revision or args.review_sha != revision:
        raise DraftError("当前文件与用户审核版本不一致，请重新 stage 并取得新版本确认。")
    if not explicit_approval(args.approval):
        raise DraftError("未收到对当前版本的明确推送指令。请先交付审核，用户确认后可回复「推送」。")
    if not in_scope(root.name, args.approval):
        raise DraftError("本期不在用户指定的推送范围内。")
    write_json(root / "approval.json", {"review_sha256": revision,
               "user_message": args.approval.strip(), "recorded_at": now()})
    app_id, secret = read_credentials(args.env_file)
    account = hashlib.sha256(app_id.encode()).hexdigest()
    state_path = root / ".wechat-state.json"
    state = json.loads(state_path.read_text()) if state_path.exists() else {"account": account}
    if state.get("account") != account:
        raise DraftError("该交付目录已关联其他公众号，请为新账号建立独立交付目录。")
    token_result = call_api("stable_token", payload={"grant_type": "client_credential",
                            "appid": app_id, "secret": secret, "force_refresh": False})
    token = token_result.get("access_token")
    if not token:
        raise DraftError("stable_token 响应缺少 access_token。")
    if state.get("pending"):
        recover_pending(root, token, state, state_path)
    payload = prepare(root, metadata, content, parsed, sources, snapshot, token, state, state_path)
    article = payload["articles"][0]
    media_id = state.get("media_id")
    if not media_id and state.get("drafts"):
        legacy_ids = {record.get("media_id") for record in state["drafts"].values()
                      if record.get("media_id")}
        receipt_path = root / "draft_result.json"
        receipt = json.loads(receipt_path.read_text()) if receipt_path.exists() else {}
        candidate = receipt.get("media_id")
        if candidate not in legacy_ids:
            if len(legacy_ids) != 1:
                raise DraftError("旧版记录包含多篇草稿，请先确认本期对应的 media_id。")
            candidate = next(iter(legacy_ids))
        saved = call_api("draft/get", token=token, payload={"media_id": candidate})
        if len(saved.get("news_item", [])) != 1:
            raise DraftError("旧版草稿包含多篇图文，请先确认本期对应的文章。")
        media_id = candidate
        state["media_id"] = media_id
        if matches(saved["news_item"][0], article):
            state["revision"] = revision
    if media_id and state.get("revision") == revision:
        finish(root, token, state, state_path, media_id, revision, article)
        return
    endpoint = "draft/update" if media_id else "draft/add"
    request = {"media_id": media_id, "index": 0, "articles": article} if media_id else payload
    state["pending"] = {"revision": revision, "media_id": media_id, "payload": payload}
    write_json(state_path, state)
    try:
        result = call_api(endpoint, token=token, payload=request)
    except DraftError as error:
        if not error.uncertain:
            state.pop("pending", None)
            write_json(state_path, state)
        raise
    media_id = media_id or result.get("media_id")
    if not media_id:
        raise DraftError("保存草稿响应缺少 media_id，需核实草稿箱。", uncertain=True)
    finish(root, token, state, state_path, media_id, revision, article)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    stage_parser = commands.add_parser("stage", help="本地校验并生成待审核版本，全程离线")
    stage_parser.add_argument("--article-dir", type=Path, required=True)
    create_parser = commands.add_parser("create", help="同步用户明确批准的版本到公众号草稿箱")
    create_parser.add_argument("--article-dir", type=Path, required=True)
    create_parser.add_argument("--review-sha", required=True)
    create_parser.add_argument("--approval", required=True, help="用户明确确认当前版本的消息原文")
    create_parser.add_argument("--env-file", type=Path, default=Path.cwd() / ".env")
    args = parser.parse_args()
    root = args.article_dir.resolve()
    try:
        if not root.is_dir():
            raise DraftError("本期交付目录不存在。")
        with article_lock(root):
            if args.command == "stage":
                stage(root)
            else:
                create(root, args)
    except BlockingIOError:
        print("本目录的其他任务正在运行，请等待其结束。", file=sys.stderr)
        return 1
    except (DraftError, OSError, ValueError, KeyError) as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
