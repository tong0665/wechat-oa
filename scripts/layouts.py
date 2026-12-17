"""Inline WeChat article layouts. All user copy is plain text, escaped by render()."""
from html import escape
import re

# 纸色、文字、强调色、图片排列
STYLES = {
    "rally": ("#f5f9ff", "#123583", "#d9f34e", "mosaic"),
    "chat": ("#fff0f1", "#872244", "#b92250", "grid"),
    "letter": ("#faf5e8", "#27453d", "#98452f", "inset"),
    "cinema": ("#181419", "#ffebcd", "#ff8867", "pairs"),
    "field": ("#eef4de", "#193d31", "#387141", "trail"),
    "gallery": ("#ffffff", "#262225", "#645459", "single"),
    "ticket": ("#fff2d7", "#812716", "#a53721", "strip"),
    "editorial": ("#f1edff", "#252049", "#603ab3", "spread"),
}
LAYOUTS = {s[3] for s in STYLES.values()}


def text(value):
    return escape(value.strip()).replace("\n", "<br/>")


def palette(issue):
    colors = issue.get("palette", list(STYLES[issue["style"]][:3]))
    if not isinstance(colors, list) or len(colors) != 3 or not all(
            isinstance(c, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", c) for c in colors):
        raise ValueError("palette 需要 3 个 #RRGGBB 色值，依次为底色、文字、强调色。")
    return tuple(c.lower() for c in colors)


def img(photo, css):
    return f'<img src="{photo["file"]}" style="{css}"/>'


def mosaic(photos, flip):
    """Set both columns to the same height without cropping any image."""
    a, b, big = photos if flip else (photos[1], photos[2], photos[0])
    small = round(98 / (1 + big["ratio"] * (1/a["ratio"] + 1/b["ratio"] + .05)), 2)
    lead = img(big, f'width:{98-small:.2f}%;vertical-align:middle')
    side = "right" if flip else "left"
    pair = (f'<section style="display:inline-block;vertical-align:middle;width:{small}%;margin-{side}:1.8%">'
            + img(a, 'display:block;width:100%;margin-bottom:5%')
            + img(b, 'display:block;width:100%') + '</section>')
    return '<section style="margin:1%">' + (pair + lead if flip else lead + pair) + '</section>'


def gallery(photos, mode, group):
    # A line break within a row can wrap its last photo in mobile clients.
    parts = ['<section style="font-size:0;line-height:0;text-align:center">']
    if mode == "mosaic" and len(photos) >= 3:
        parts.append(mosaic(photos[:3], group % 2 == 0))
        photos = photos[3:]
    cycle = {
        "grid": [3], "pairs": [2], "single": [1], "inset": [1, 2, 2, 2],
        "mosaic": [2], "trail": [2, 1, 2], "strip": [3, 2], "spread": [1, 3, 2],
    }[mode]
    gap = {"pairs": .5, "inset": 1.2, "strip": .8, "grid": .8}.get(mode, 1)
    line = 0
    while photos:
        n = min(cycle[line % len(cycle)], len(photos))
        if n == 3 and len(photos) == 4:
            n = 2
        row, photos = photos[:n], photos[n:]
        if n == 1:
            width = {"single": 98 if line % 2 == 0 else 80, "inset": 82,
                     "trail": 73, "grid": 76}.get(mode, 98)
            parts.append(img(row[0], f"width:{width}%;margin:1%"))
        else:
            total = sum(r["ratio"] for r in row)
            for r in row:
                width = round((99.7 - n * 2 * gap) * r["ratio"] / total, 1)
                margin = str(gap).lstrip("0")
                parts.append(img(r, f"width:{width:g}%;margin:{margin}%"))
        line += 1
    return "".join(parts) + "</section>"


def render(issue, groups):
    style = issue["style"]
    bg, ink, accent = palette(issue)
    intro, end = text(issue["intro"]), text(issue["interaction"])
    font = 'Georgia,Songti SC,SimSun,serif' if style in {'letter', 'gallery'} else 'sans-serif'
    edge = f'border-left:4px dashed {accent};border-right:4px dashed {accent};' if style == "cinema" else ""
    align = "left" if style in {"letter", "field", "editorial", "rally"} else "center"
    chunks = [f'<section style="{edge}background:{bg};color:{ink};padding:4% 2%;'
              f'font:15px/1.85 {font};text-align:{align}">']
    if style == "rally":
        chunks.append(f'<p style="margin:0;background:{ink};color:{bg};padding:15px"><strong>{intro}</strong></p>')
    elif style == "ticket":
        chunks.append(f'<p style="margin:0;border:2px dashed {accent};padding:15px">{intro}</p>')
    elif style == "editorial":
        chunks.append(f'<p style="margin:0 3%;font-size:21px;font-weight:bold;color:{accent}">{intro}</p>')
    else:
        chunks.append(f'<p style="margin:9px 5% 18px;font-size:16px">{intro}</p>')
    for i, (g, images) in enumerate(zip(issue["groups"], groups), 1):
        title, note = text(g["title"]), text(g.get("text", ""))
        after = ("<br/>" + note) if note else ""
        if style == "rally":
            caption = (f'<strong style="font-size:18px"><em style="background:{accent}">　{i:02}　</em>'
                       f'　{title}</strong>{after}')
        elif style == "chat":
            side, color, paper = ("left", ink, bg) if i % 2 else ("right", bg, accent)
            border = f"border:1px solid {accent};" if i % 2 else ""
            caption = (f'<section style="text-align:{side}"><span style="{border}display:inline-block;'
                       f'background:{paper};color:{color};border-radius:15px;padding:6px 10px">'
                       f'{title}{after}</span></section>')
        elif style == "letter":
            caption = f'<span style="color:{accent};letter-spacing:2px">—　{title}</span>{after}'
        elif style == "cinema":
            caption = (f'<section style="text-align:left;border-top:1px solid {accent};padding-top:7px">'
                       f'<strong style="color:{accent};letter-spacing:1px">▸　{title}</strong>{after}</section>')
        elif style == "field":
            caption = (f'<section style="padding-left:13px;border-left:3px solid {accent}">'
                       f'<strong style="color:{accent}">{i:02}　{title}</strong>{after}</section>')
        elif style == "gallery":
            caption = f'<em style="font:italic 26px Georgia;color:{accent}">{i:02}</em><br/>{title}{after}'
        elif style == "ticket":
            caption = (f'<section style="border-top:1px dashed {accent};padding-top:12px">'
                       f'<strong style="letter-spacing:2px">№ {i:02}　{title}</strong>{after}</section>')
        else:
            caption = (f'<strong style="color:{accent};font:italic bold 28px Georgia">{i:02}</strong>'
                       f'　<strong style="font-size:18px">{title}</strong>{after}')
        chunks.append(f'<section id="g{i}" style="margin:22px 3% 10px">{caption}</section>')
        chunks.append(gallery(images, g.get("layout", STYLES[style][3]), i))
    if style == 'rally':
        decor = f'background:{ink};color:{bg};padding:15px'
    elif style == 'chat':
        decor = f'border-top:2px dashed {accent};padding-top:14px'
    elif style == 'field':
        decor = f'border-left:3px solid {accent};padding-left:14px'
    else:
        decor = f'color:{accent};padding-top:14px;border-top:1px solid {accent}'
    chunks.append(f'<section id="interaction" style="margin:25px 3% 8px;{decor}">{end}</section></section>')
    return "".join(chunks)


BASE = """
*{box-sizing:border-box}html{scroll-padding-top:12px;-webkit-text-size-adjust:100%}
body{margin:0;background:#f5f5f0;color:#213532;font:15px/1.7 system-ui,'PingFang SC','Microsoft YaHei',sans-serif}
a{color:inherit;text-decoration:none}a:hover,a:focus-visible{text-decoration:underline;text-underline-offset:4px}
h1,h2{margin:0;line-height:1.4;text-wrap:balance}small{font-size:13px}
"""


def page(title, style, body):
    return ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{escape(title)}</title><style>{BASE}{style}</style></head><body>{body}</body></html>')


def comments(meta):
    if not meta["need_open_comment"]:
        return "关闭留言"
    return "仅粉丝可留言" if meta["only_fans_can_comment"] else "允许所有人留言"


def preview(issue, groups, number, meta, article):
    css = """
main{max-width:860px;padding:30px 16px;margin:auto;display:grid;grid-template-columns:minmax(0,414px) minmax(0,330px);gap:46px;justify-content:center}
article{background:white;min-width:0;padding:24px 17px;color:#18201f}h1{font-size:22px}
article header p{display:flex;align-items:center;justify-content:space-between;color:#576d8c;margin:8px 0 20px}
article img{cursor:zoom-in}aside{position:sticky;top:20px;align-self:start;max-height:94vh;overflow:auto;padding:0 5px}
aside header,aside footer{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}
aside header{border-bottom:1px solid #b0bfbb;margin-bottom:18px;padding-bottom:12px}
aside p{font-size:14px;margin:6px 0 18px}aside h2{font-size:16px;margin-top:19px}
.covers{display:grid;grid-template-columns:2.35fr 1fr;gap:10px;font-size:12px}
.covers img{width:100%;display:block;margin-bottom:5px}nav{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:0 12px;margin:5px 0 14px}
nav a{font-size:14px;border-bottom:1px solid #becdc8;padding:8px 0;overflow-wrap:anywhere}aside footer{margin:16px 0;font-size:13px}
dialog{padding:0;border:0;background:#131d1c;color:#fff;max-width:96vw;max-height:94vh}
dialog::backdrop{background:#101817da}dialog img{display:block;max-width:94vw;max-height:76vh;object-fit:contain;margin:auto}
dialog div{display:flex;justify-content:space-between;align-items:center;gap:6px;padding:8px;font-size:13px}button{background:transparent;border:0;color:white;padding:10px 5px;cursor:pointer}
@media(max-width:820px){main{max-width:480px;padding:0;display:block}aside{position:static;max-height:none;padding:24px 17px}h1{font-size:21px}}
"""
    links = "".join(f'<a href="#g{i}">{i:02}　{text(g["title"])}</a>' for i, g in enumerate(issue["groups"], 1))
    who = escape(meta["author"] or "未署名")
    count = sum(map(len, groups))
    body = f'''<main><article id="top"><header><h1>{escape(meta["title"])}</h1>
<p>{who}<small><a href="#details">封面与目录</a>　<a href="#interaction">文末互动 ↓</a></small></p></header>
{article}
</article>
<aside id="details"><header><a href="../index.html">← 全部图文</a><b>第 {number:02} 期</b></header>
<div class="covers"><a href="{meta['cover']}"><img src="{meta['cover']}" alt="横版封面">横版 · 2.35 ∶ 1</a>
<a href="{meta['cover_square']}"><img src="{meta['cover_square']}" alt="方形封面">方形 · 1 ∶ 1</a></div>
<h2>摘要</h2><p>{escape(meta["digest"])}</p>
<h2>{text(issue['theme'])}　·　{count} 张</h2><nav>{links}</nav>
<a href="#interaction">查看文末互动 ↓</a>　<a href="article.html">正文 HTML</a>
<footer><span>{who} · {comments(meta)}</span><a href="#top">回到开头 ↑</a></footer></aside></main>'''
    body += """
<dialog aria-label="查看正文图片"><img alt="放大预览"><div><button>上一张</button><span></span><button>下一张</button><button>关闭</button></div></dialog>
<script>
const photos=[...document.querySelectorAll('article img')], modal=document.querySelector('dialog');
let current=0;
function show(i) {
 current=(i+photos.length)%photos.length;
 modal.querySelector('img').src=photos[current].src;
 modal.querySelector('span').textContent=(current+1)+' / '+photos.length;
 if (!modal.open) modal.showModal();
}
photos.forEach((p,i)=>{p.tabIndex=0;p.setAttribute('aria-label','查看第'+(i+1)+'张');p.onclick=()=>show(i);p.onkeydown=e=>{if(e.key==='Enter')show(i)}});
const [back,next,closePhoto]=modal.querySelectorAll('button');
back.onclick=()=>show(current-1);next.onclick=()=>show(current+1);closePhoto.onclick=()=>modal.close();
modal.onkeydown=e=>{if(e.key==='ArrowLeft')back.click();if(e.key==='ArrowRight')next.click()};
modal.onclick=e=>{if(e.target===modal)modal.close()};
</script>"""
    return page(meta['title'], css, body)


def index(plan, counts):
    css = """
main{max-width:1060px;padding:32px;margin:auto}header,footer,small{display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap}
header{border-bottom:1px solid #9eafa9;padding:0 0 16px;margin-bottom:26px}h1{font-size:34px}
section{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:24px}
article{background:var(--bg);color:var(--ink);display:flex;flex-direction:column;overflow-wrap:anywhere}
article img{width:100%;display:block}article>div{padding:17px 20px;flex:1;display:flex;flex-direction:column}
h2{font-size:21px;margin:9px 0}p{font-size:14px;flex:1;margin:0 0 16px}footer{border-top:1px solid currentColor;padding-top:12px;font-size:14px}
.bottom{margin:22px 0 0;display:block;font-size:14px}article:only-child{grid-column:1/-1;max-width:580px;margin:auto}
@media(max-width:760px){main{max-width:540px;padding:22px 16px}section{grid-template-columns:1fr}h1{font-size:28px}h2{font-size:19px}article>div{padding:14px}}
"""
    title = plan.get("name", "公众号图文预览")
    h = [f'<main><header><h1>{text(title)}</h1><span>共 {len(counts)} 期　·　{sum(counts)} 张图片</span></header><section>']
    for i, (issue, n) in enumerate(zip(plan["issues"], counts), 1):
        bg, ink, _ = palette(issue)
        url = f'{i:02}/preview.html'
        h.append(f'''<article style="--bg:{bg};--ink:{ink}"><a href="{url}"><img src="{i:02}/assets/cover-wide.jpg" alt="{escape(issue['theme'])}"></a>
<div><small><span>第 {i:02} 期　/　{text(issue['theme'])}</span><span>{n} 张</span></small>
<h2><a href="{url}">{escape(issue["title"])}</a></h2><p>{escape(issue["digest"])}</p>
<footer><a href="{url}"><b>查看排版 ↗</b></a><a href="{url}#interaction">文末互动 ↓</a><a href="{i:02}/article.html">正文 HTML</a></footer></div></article>''')
    h.append('</section><a class="bottom" href="images.csv" download>下载图片清单 ↓</a></main>')
    return page(title, css, "".join(h))
