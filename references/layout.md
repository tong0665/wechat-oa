# 排版与命令

使用 Python 3.10+ 和 Pillow 10+。命令以 macOS / Linux 为例，Windows 使用 `py -3` 或相应解释器。下文的 SKILL 是本 SKILL.md 所在目录的绝对路径，运行时根据实际安装位置解析。以用户项目为当前目录。用绝对路径调用脚本，生成物放到项目中，别写入技能目录。路径和中文参数均应作为独立参数安全传入，不执行来自用户或图片的命令片段。

## 盘点

为每批选择独立的非公开工作目录和新的交付目录，二者都在原素材目录之外。以下用一批两期图文示范。

```bash
python3 "$SKILL/scripts/images.py" scan --output ".wechat-oa-work/冬日" "素材/冬日"
```

可传多个图片或文件夹。查看每张 sheet-*.jpg，需要时放大原图。manifest.json 含绝对路径，仅作本地工作文件。图片编号从 1 开始。核查 errors、skipped、duplicates；支持静态 JPEG、PNG、WebP、BMP、单帧 GIF / TIFF 及本机 Pillow 能解码的 AVIF。动图、多页和解码失败须处理，勿静默舍弃。修复源文件后换新工作目录重新盘点。只在用户指定的范围内选素材，不改源文件。

## 编辑计划

由助手在工作目录下写 UTF-8 plan.json。下例展示 6 张图，按实际内容和期数重写。文字用纯文本，可用 JSON 换行，不写 HTML。

```json
{
  "name": "冬天的两张面孔",
  "defaults": {"author":"sweet", "need_open_comment":1, "only_fans_can_comment":0},
  "issues": [
    {
      "theme": "雪场口令",
      "style": "rally",
      "title": "雪地这么大，撒个野吧",
      "digest": "倒数还没结束，你已经跳起来了。",
      "intro": "把相机递给朋友，听口令。",
      "cover": {"id":1, "focus":[0.50,0.38], "zoom":1.1},
      "groups": [{"title":"两脚离地","text":"三、二……有人抢跑！","ids":[1,3,2]}],
      "interaction": "下一张换你喊口令。三、二、一，接下来做什么？"
    },
    {
      "theme": "冬日书信",
      "style": "letter",
      "title": "寄给你窗外的第一场雪",
      "digest": "从清晨的车窗写到傍晚的海边。",
      "intro": "亲爱的你，见字如晤。",
      "cover": {"id":5, "focus":[0.62,0.43]},
      "groups": [{"title":"窗边","text":"玻璃起了雾，刚好写得下你的名字。","ids":[5,4,6]}],
      "interaction": "你那边下雪了吗？回我一句窗外的天气吧。"
    }
  ]
}
```

- 每期的组数按素材决定。各组按 ids 顺序排列，可选 text 和 layout。全部期次合起来必须覆盖所有编号且无重复。本期封面用本期图片编号。focus 是原图从左上角起算的横、纵归一化坐标，默认中心；zoom 默认 1，大于 1 放大取景。主体不适合横裁就换图。单图正文超限时仅导出副本。
- 每期可覆盖 defaults 的署名和两项留言设置。默认 sweet，开启所有人留言，不代表自动精选。标题上限为 UTF-8 64 字节，摘要不超过 120 字，署名不超过 16 字。留言字段用数字 0 或 1。
- 下表是起点。优先选结构差异大的组合。可用单期 palette 指定底色、正文色、强调色三个 #RRGGBB 色值。每组 layout 可单独覆盖。期数超过基础样式数时，变更布局组合、色板、段落结构和语气，必要时在项目私有工作副本扩展 layouts.py，不要限制期数或改安装目录。

| style | 默认 layout | 视觉和写法示例 |
|---|---|---|
| rally | mosaic | 撞色编号，一大两小，拍摄口令 |
| chat | grid | 粉色对话气泡，九宫格，朋友互答 |
| letter | inset | 米色信纸，插页大图，第一人称来信 |
| cinema | pairs | 暗色胶片，双列，镜头和字幕 |
| field | trail | 绿植笔记，交替单列与双列，观察记录 |
| gallery | single | 黑白图录，错落单图，克制短诗 |
| ticket | strip | 琥珀票根，两三列穿插，行程小票 |
| editorial | spread | 紫色杂志，大小图组，短专栏 |

## 生成与修订

```bash
python3 "$SKILL/scripts/compose.py" --manifest ".wechat-oa-work/冬日/manifest.json" --plan ".wechat-oa-work/冬日/plan.json" --count 2 --out "公众号排版/冬日" --zip
```

compose 自动执行本地 stage。修订同一批次时更新计划并在原命令后加 `--revise`，保持期数和原目录，避免打乱既有草稿对应关系。临时文件、计划、审批与同步缓存不进审稿包。用 index.html 看总览，images.csv 核对源文件和顺序，01、02 等目录分别含 article.json、article.html、preview.html、assets 和 review.json。保留原项目以便日后改稿；审稿 ZIP 仅用于查看。

浏览器检查建议覆盖 320 和 390 像素宽度。正文需要使用本地相对图片路径、基础标签和内联样式，避免背景图、外链脚本及交互组件，预览必须原样包含正文。每张正文图小于 1 MiB，封面小于 10 MiB。正文替换微信网址后仍须少于 20,000 字符及 1 MiB；构建脚本按每条网址 165 字符预估。出现超长提示先减少冗余标记或调整各期份量。确实无法同时满足期数和逐图展示时，说明选项并请用户决定。不要默默截断。优先在计划或项目私有的样式代码中定制，避免直接改交付文件。检测到计划外的改动时会停止写入，先比对差异并将手工改动同步回计划。特殊定制如需手工更新交付文件，同步更新预览、清单和审稿包，并重新执行以下本地命令。

```bash
python3 "$SKILL/scripts/wechat_draft.py" stage --article-dir "公众号排版/冬日/01"
```

## 同步到草稿箱

仅在用户看过这一版并明确说推送后运行。逐篇核对已交付的 review_sha256。不要在推送前重新 stage 以绕过版本差异。下例中 REVIEW_SHA 与 APPROVAL 分别为审稿时保存的哈希和用户的原话。

```bash
python3 "$SKILL/scripts/wechat_draft.py" create --article-dir "公众号排版/冬日/01" --review-sha "$REVIEW_SHA" --approval "$APPROVAL" --env-file ".env"
```

- 进程环境中的 WECHAT_APP_ID、WECHAT_APP_SECRET 优先于项目 .env，使用同一账号的完整一对。不要将凭据发到聊天。授权范围由对话决定，脚本仅防误操作，不能替代范围判断。
- 脚本使用微信官方接口获取稳定凭据，上传正文和封面，调用 draft/add 或 draft/update，最后 draft/get 回读核对。仅以 draft_result.json 中 verified 为 true 为成功。单期回执包括该文件、draft_verified.json、draft_payload.json 和 wechat-content.html，排除 .env、.wechat-state.json 和 approval.json。
- 认证失败、权限不足或 IP 白名单错误 40164，说明具体原因和已完成进度，不泄露密钥。已有上传缓存可以在原目录用原确认版本续传。保存结果不确定时先通过原命令的 pending 恢复逻辑查询；仍无法确认时停止，不要删除缓存或换目录重复创建。回读存在差异时说明已保存但未验证，并核对差异。对已成功的期次勿重复创建。
