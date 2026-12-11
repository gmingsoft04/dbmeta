"""oss_publish — 把内部仓库发布为干净的开源仓库。

用法:
  python scripts/oss_publish.py check            # 导出 + 排除 + 敏感扫描, 不推送
  python scripts/oss_publish.py push --remote git@github.com:ORG/dbmeta.git [--org ORG]

设计要点:
- 只发布 git HEAD 已提交内容 (git archive), 未提交的本地文件永不外泄
- 发布树是**全新单提交历史**, 不携带内部仓库任何历史 (历史里曾有误提交文件被清除,
  干净历史是最低风险的公开方式)
- 内网专用文件 (Jenkinsfile* / OSS_LAUNCH.md) 不发布; 公开侧 CI 由 .github/workflows 承担
- 推送前强制扫描: 公司域名 / 内网 IP / 主机名 / CI 凭证引用 必须为零, 有命中即中止
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

# 不随开源仓库发布的文件 (内网 CI / 内部运行手册)
EXCLUDE = {
    "Jenkinsfile",
    "Jenkinsfile.probe",
    "Jenkinsfile.dind-probe",
    "OSS_LAUNCH.md",
}

# 发布树中必须为零的模式 (命中即中止)
FORBIDDEN: list[tuple[str, re.Pattern[str]]] = [
    ("公司域名", re.compile(r"blueskyisp\.com")),
    ("内网网段", re.compile(r"\b192\.168\.6\.")),
    ("公网IP", re.compile(r"\b120\.79\.\d+\.\d+\b")),
    ("云主机名", re.compile(r"\bizwz9[a-z0-9]+")),
    ("CI凭证引用", re.compile(r"credentialsId|GIT_TOKEN|REG_PASS|DB_CRED_ID")),
    ("内部镜像源", re.compile(r"mirrors\.cloud\.aliyuncs\.com")),
]


def run(cmd: list[str], cwd: Path | None = None) -> str:
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f"命令失败: {' '.join(cmd)}\n{r.stdout}\n{r.stderr}")
    return r.stdout


def export_tree(dest: Path) -> str:
    """git archive 导出 HEAD 已提交内容到 dest, 返回 HEAD 短哈希。"""
    head = run(["git", "rev-parse", "--short", "HEAD"], cwd=REPO).strip()
    archive = dest / "_archive.tgz"
    run(["git", "archive", "--format=tar.gz", f"--output={archive}", "HEAD"], cwd=REPO)
    src = dest / "src"
    src.mkdir()
    with tarfile.open(archive) as tf:
        tf.extractall(src, filter="data")
    archive.unlink()
    for name in EXCLUDE:
        for p in [src / name, *src.glob(f"**/{name}")]:
            if p.is_file():
                p.unlink()
                print(f"  排除 {name}")
    return head


def scan(tree: Path) -> int:
    """敏感模式扫描, 返回命中数 (0 = 通过)。跳过本脚本自身 (模式串会自匹配)。"""
    hits = 0
    self_path = Path(__file__).name
    for p in sorted(tree.rglob("*")):
        if not p.is_file() or p.name == self_path:
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="strict")
        except (UnicodeDecodeError, OSError):
            continue
        for name, pat in FORBIDDEN:
            for m in pat.finditer(text):
                line = text[: m.start()].count("\n") + 1
                print(f"  ✗ {p.relative_to(tree)}:{line} [{name}] {m.group(0)[:40]}")
                hits += 1
    return hits


def apply_org(tree: Path, org: str) -> None:
    """把占位组织名替换为实际 GitHub org (pyproject urls / mkdocs site_url)。"""
    if org == "dbmeta-oss":
        return
    for p in [tree / "pyproject.toml", tree / "mkdocs.yml", tree / "README.md"]:
        if p.is_file():
            t = p.read_text(encoding="utf-8").replace("dbmeta-oss", org)
            p.write_text(t, encoding="utf-8", newline="\n")
    print(f"  组织名替换 -> {org}")


def main() -> None:
    ap = argparse.ArgumentParser(description="发布干净的开源仓库")
    ap.add_argument("mode", choices=["check", "push"], nargs="?", default="check")
    ap.add_argument("--remote", help="推送目标 git 远端 (push 模式必填)")
    ap.add_argument("--org", default="dbmeta-oss", help="GitHub 组织名 (替换占位 dbmeta-oss)")
    ap.add_argument("--author-name", default="dbmeta-release", help="发布提交的作者名")
    ap.add_argument(
        "--author-email", default="dbmeta-oss@users.noreply.github.com", help="发布提交的作者邮箱"
    )
    args = ap.parse_args()

    work = Path(tempfile.mkdtemp(prefix="oss_publish_"))
    try:
        head = export_tree(work)
        tree = work / "src"
        apply_org(tree, args.org)
        print(f"已导出 HEAD {head} -> {tree}")
        hits = scan(tree)
        if hits:
            raise SystemExit(f"敏感扫描命中 {hits} 处, 中止发布。请先在内部仓库修复。")
        print("敏感扫描通过 (0 命中)")
        print(f"文件数: {sum(1 for _ in tree.rglob('*') if _.is_file())}")

        if args.mode == "check":
            print("\ncheck 通过。正式发布: python scripts/oss_publish.py push --remote <url>")
            return

        if not args.remote:
            raise SystemExit("push 模式需要 --remote")
        run(["git", "init", "-b", "main"], cwd=tree)
        run(["git", "add", "-A"], cwd=tree)
        # 公开历史用中性身份, 避免把内部邮箱带进开源仓库 (可用 --author-* 覆盖)
        ident = ["-c", f"user.name={args.author_name}", "-c", f"user.email={args.author_email}"]
        run(
            ["git", *ident, "commit", "-m", f"dbmeta open-source release (from internal {head})"],
            cwd=tree,
        )
        run(["git", "remote", "add", "origin", args.remote], cwd=tree)
        run(["git", "push", "--force", "origin", "main"], cwd=tree)
        print(f"\n已发布到 {args.remote} (单提交历史, HEAD 来源 {head})")
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
