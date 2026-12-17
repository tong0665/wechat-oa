"""Install this local skill in the current user's Codex skills directory."""
import os
from pathlib import Path
import shutil
import sys


def main():
    source = Path(__file__).resolve().parent
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser()
    dest = home / "skills" / "wechat-oa"
    if source == dest.resolve():
        print("wechat-oa 已在技能目录中。")
        return 0
    if dest.exists() or dest.is_symlink():
        print(f"已存在 {dest}，保留原安装。请先备份并移走旧版。", file=sys.stderr)
        return 1
    files = ["SKILL.md", "agents/openai.yaml", "requirements.txt", ".env.example",
             "references/layout.md", "scripts/images.py", "scripts/compose.py",
             "scripts/layouts.py", "scripts/wechat_draft.py"]
    if any(not (source / p).is_file() or (source / p).is_symlink() for p in files):
        raise SystemExit("技能包文件不完整，请解压整个目录再运行。")
    dest.mkdir(parents=True)
    for path in files:
        (dest / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / path, dest / path)
    print(f"已安装到 {dest}。在 Codex 新会话中输入 $wechat-oa 即可使用。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
