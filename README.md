# wechat-oa · 微信公众号排版

给 Codex 一组图片或文件夹路径，再说要排几期。它会用完全部图片，分别设计主题、色调、版式和文案，每期以一小段互动收尾。**先看本地预览，确认后再说「推送」。**

![提供图片和期数，在本地审核并改稿，确认后推送到草稿箱](docs/workflow.svg)

## 怎么用

| 你在 Codex 里说 | 你会得到 |
| --- | --- |
| `把「素材/周末」里的图片排成 3 期公众号` | 三期图文、横版和方形封面、图片清单及审稿包 |
| `第 2 期换成单人特写，结尾再短一点` | 修改后的预览，等你重新审核 |
| `只推送第 2 期` 或 `全部推送` | 对应期次分别存入草稿箱，回读核对，**不会群发** |

也可以直接上传图片说「排版一期」。打开交付目录的 `index.html` 查看全部期次，点正文图片可放大。保留原项目，后续改稿再推送会更新对应草稿。

下面是用示例插画生成的手机预览。从左至右依次是晨跑口令、海边来信和星空电影。

![三种不同的配色、图片组合和结尾互动](docs/preview.jpg)

## 安装到另一台电脑

先安装 Codex 和 Python 3.10 或更高版本。可以直接把下面这句话发给新电脑上的 Codex。

> 请从 https://github.com/tong0665/wechat-oa 安装 wechat-oa 技能，装好依赖并用示例图片验证本地排版，无需连接微信。

**手动安装**可[下载 ZIP](https://github.com/tong0665/wechat-oa/archive/refs/heads/main.zip) 并解压，在含 `install.py` 的文件夹打开终端。也可以用 Git 获取项目。

```bash
git clone https://github.com/tong0665/wechat-oa.git
cd wechat-oa
```

**macOS / Linux**

```bash
python3 -m pip install -r requirements.txt
python3 install.py
```

**Windows（PowerShell）**

```powershell
py -3 -m pip install -r requirements.txt
py -3 install.py
```

默认装到 `~/.codex/skills/wechat-oa`，也支持 `CODEX_HOME`。如果系统限制 pip 安装，让 Codex 创建独立的 Python 虚拟环境，安装 Pillow 并用该环境的解释器运行技能脚本。

安装后重启 Codex，打开新会话，上传几张图并输入 `$wechat-oa 排版一期`。看到本地预览就可以开始使用了。

## 首次推送前

仅排版和审稿无需公众号密钥。推送时需使用有素材和草稿接口权限的公众号。已有配置可直接复用。换电脑时，将 [.env.example](.env.example) 复制为**图片项目根目录**下的 `.env`，在本机填入对应值，也可使用同名环境变量。

```dotenv
WECHAT_APP_ID=
WECHAT_APP_SECRET=
```

请勿把密钥发到聊天或提交到 GitHub。若微信返回 `40164`，请核对公众号后台的 IP 白名单。需要了解版式参数和审核流程时，参见[排版与命令](references/layout.md)。
