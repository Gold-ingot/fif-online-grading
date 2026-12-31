#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
install.py — fif-online-grading Skill 自动安装器（纯 Python 标准库，不需要 Git 或 Node）

设计给 Agent 直接执行：给一个 GitHub 地址（或本地已下载目录），把干净的 Skill 文件夹装进用户技能目录。
只复制 SKILL.md、references/、scripts/、assets/ 四项（不会把仓库的 packages/、README.md、install.py 或 .git 混进技能目录）。

常用方式：
  # 方式 1：指定目标“技能根目录”（最稳妥，推荐 Agent 按自身已知目录传入）
  python -B install.py --dest "<你的用户技能根目录>"            # 自动从 GitHub 下载安装

  # 方式 2：按宿主类型自动选择常见用户技能目录
  python -B install.py --host workbuddy                        # 自动判断 ~/.workbuddy/skills 或 ~/.codebuddy/skills
  python -B install.py --host dsh                              # ~/.dsh/skills 或 ~/.agents/skills
  python -B install.py --host agents                           # 共享目录 ~/.agents/skills（多 Agent 共用）
  python -B install.py --host doubao --dest "<...\\.user_skills>"  # 豆包建议直接由 Agent 传 --dest

  # 方式 3：从本地已下载/解压的仓库目录安装（不联网）
  python -B install.py --from-dir "<仓库根目录>" --dest "<目标技能根目录>"
"""
import argparse
import datetime
import glob
import io
import json
import os
import re
import shutil
import sys
import tempfile
import urllib.request
import zipfile

SKILL_NAME = 'fif-online-grading'
INCLUDE_ITEMS = ('SKILL.md', 'references', 'scripts', 'assets')
DEFAULT_REPO = 'Gold-ingot/fif-online-grading'
DEFAULT_REF = 'main'


def norm_dest_root(dest):
    """允许传入技能根目录，也允许传入以 fif-online-grading 结尾的完整目录路径，均归一到技能根目录"""
    d = os.path.abspath(os.path.expanduser(dest))
    if os.path.basename(d.rstrip('/\\')) == SKILL_NAME:
        return os.path.dirname(d)
    return d


def detect_host_root(host):
    home = os.path.expanduser('~')
    local_app = os.environ.get('LOCALAPPDATA', '')

    if host == 'agents':
        return os.path.join(home, '.agents', 'skills')
    if host == 'workbuddy':
        wb_dir = os.path.join(home, '.workbuddy')
        cb_dir = os.path.join(home, '.codebuddy')
        # 桌面办公版 ~/.workbuddy 与 WorkBuddy Code ~/.codebuddy 的取舍
        if os.path.isdir(wb_dir) and not os.path.isdir(cb_dir):
            return os.path.join(wb_dir, 'skills')
        if os.path.isdir(cb_dir) and not os.path.isdir(wb_dir):
            return os.path.join(cb_dir, 'skills')
        if os.path.isdir(os.path.join(wb_dir, 'skills')):
            return os.path.join(wb_dir, 'skills')
        return os.path.join(wb_dir, 'skills')
    if host == 'dsh':
        dsh_home = os.environ.get('DSH_HOME') or os.path.join(home, '.dsh')
        if os.path.isdir(dsh_home):
            return os.path.join(dsh_home, 'skills')
        return os.path.join(home, '.agents', 'skills')
    if host == 'doubao':
        # 自动查找 Doubao Work 的 agent_mode/workspace/.user_skills（存在多个 profile 时由 Agent 显式传 --dest 最准）
        patterns = []
        if local_app:
            patterns.append(os.path.join(local_app, 'DoubaoWork', 'User Data', '*', '.doubaowork', 'agent_mode', 'workspace', '.user_skills'))
            patterns.append(os.path.join(local_app, 'DoubaoWork', 'User Data', '*', '*', '.doubaowork', 'agent_mode', 'workspace', '.user_skills'))
        found = []
        for pat in patterns:
            found.extend([p for p in glob.glob(pat) if os.path.isdir(p)])
        if len(found) == 1:
            return found[0]
        raise RuntimeError('未能唯一确定豆包工作 .user_skills 目录（检测到 ' + str(len(found)) + ' 个）。请让 Agent 传入它自己工作区的 --dest "<...>\\agent_mode\\workspace\\.user_skills"')
    raise RuntimeError(f'未知 host 类型: {host}')


def fetch_repo_zip(repo, ref):
    url = f'https://codeload.github.com/{repo}/zip/refs/heads/{ref}'
    if ref.startswith('v') or len(ref) >= 7:
        # tags 或 commit sha 也可走 archive 通用入口
        url = f'https://github.com/{repo}/archive/refs/tags/{ref}.zip'
    req = urllib.request.Request(url, headers={'User-Agent': 'fif-skill-installer/1.0'})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read()


def extract_from_zip_bytes(zip_bytes):
    """从仓库 zip 中抽出 Skill 四项内容到临时干净目录，返回该干净目录路径"""
    tmp_root = tempfile.mkdtemp(prefix='fif_skill_src_')
    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
            names = [n for n in zf.namelist() if not n.endswith('/')]
            # 找到根级或单层目录下的 SKILL.md
            skill_md_candidates = [n for n in names if n.count('/') <= 1 and n.endswith('SKILL.md')]
            if not skill_md_candidates:
                raise RuntimeError('下载的压缩包里未找到根级 SKILL.md')
            prefix = ''
            if '/' in skill_md_candidates[0]:
                prefix = skill_md_candidates[0].split('/', 1)[0] + '/'
            for n in names:
                if not n.startswith(prefix):
                    continue
                rel = n[len(prefix):]
                top = rel.split('/', 1)[0]
                if top not in INCLUDE_ITEMS:
                    continue
                dest_p = os.path.join(tmp_root, rel)
                os.makedirs(os.path.dirname(dest_p), exist_ok=True)
                with zf.open(n) as src, open(dest_p, 'wb') as dst:
                    shutil.copyfileobj(src, dst)
        for item in INCLUDE_ITEMS:
            if not os.path.exists(os.path.join(tmp_root, item)):
                raise RuntimeError(f'仓库中缺少必需内容: {item}')
        return tmp_root
    except Exception:
        shutil.rmtree(tmp_root, ignore_errors=True)
        raise


def extract_from_local_dir(local_dir):
    local_dir = os.path.abspath(local_dir)
    # 支持传仓库根目录，或误传外层包含 fif-online-grading 的目录
    if os.path.isfile(os.path.join(local_dir, 'SKILL.md')):
        src_dir = local_dir
    elif os.path.isfile(os.path.join(local_dir, SKILL_NAME, 'SKILL.md')):
        src_dir = os.path.join(local_dir, SKILL_NAME)
    else:
        raise RuntimeError(f'本地目录 {local_dir} 下未找到 SKILL.md')
    tmp_root = tempfile.mkdtemp(prefix='fif_skill_src_')
    for item in INCLUDE_ITEMS:
        s = os.path.join(src_dir, item)
        if not os.path.exists(s):
            raise RuntimeError(f'源目录缺少必需内容: {s}')
        d = os.path.join(tmp_root, item)
        if os.path.isdir(s):
            shutil.copytree(s, d)
        else:
            shutil.copy2(s, d)
    return tmp_root


def verify_skill_md(skill_dir):
    p = os.path.join(skill_dir, 'SKILL.md')
    with open(p, 'r', encoding='utf-8') as f:
        txt = f.read()
    m = re.match(r'^---\s*\n(.*?)\n---', txt, re.S)
    if not m:
        raise RuntimeError('SKILL.md 缺少 YAML frontmatter')
    fm = m.group(1)
    if 'name:' not in fm or 'description:' not in fm:
        raise RuntimeError('SKILL.md frontmatter 缺少 name 或 description')


def install_into(src_clean_dir, dest_root):
    os.makedirs(dest_root, exist_ok=True)
    target = os.path.join(dest_root, SKILL_NAME)
    backup = None
    if os.path.exists(target):
        stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
        backup = os.path.join(dest_root, f'{SKILL_NAME}.backup_{stamp}')
        shutil.move(target, backup)
    try:
        os.makedirs(target, exist_ok=True)
        for item in INCLUDE_ITEMS:
            s = os.path.join(src_clean_dir, item)
            d = os.path.join(target, item)
            if os.path.isdir(s):
                shutil.copytree(s, d)
            else:
                shutil.copy2(s, d)
        verify_skill_md(target)
    except Exception:
        if os.path.exists(target):
            shutil.rmtree(target, ignore_errors=True)
        if backup and os.path.exists(backup):
            shutil.move(backup, target)
        raise
    return target, backup


def count_files(d):
    n = 0
    for _, _, files in os.walk(d):
        n += len(files)
    return n


def main():
    ap = argparse.ArgumentParser(description='fif-online-grading Skill 自动安装脚本')
    ap.add_argument('--dest', help='目标用户技能根目录（例如 ~/.workbuddy/skills 或豆包 .user_skills 路径）')
    ap.add_argument('--host', default='auto', choices=['auto', 'doubao', 'workbuddy', 'dsh', 'agents'], help='按宿主类型自动选用户技能目录')
    ap.add_argument('--repo', default=DEFAULT_REPO, help='GitHub owner/repo（默认 Gold-ingot/fif-online-grading）')
    ap.add_argument('--ref', default=DEFAULT_REF, help='分支名，默认 main')
    ap.add_argument('--from-dir', help='使用本地已下载仓库目录安装（不联网下载）')
    ap.add_argument('--no-backup-note', action='store_true', help='仅在输出 JSON 中省略 backup 提示字段')
    args = ap.parse_args()

    try:
        if args.dest:
            dest_root = norm_dest_root(args.dest)
        else:
            host = 'workbuddy' if args.host == 'auto' else args.host
            dest_root = detect_host_root(host)

        if args.from_dir:
            src_dir = extract_from_local_dir(args.from_dir)
        else:
            zip_bytes = fetch_repo_zip(args.repo, args.ref)
            src_dir = extract_from_zip_bytes(zip_bytes)
        try:
            target, backup = install_into(src_dir, dest_root)
        finally:
            shutil.rmtree(src_dir, ignore_errors=True)

        out = {
            'ok': True,
            'installedPath': target,
            'fileCount': count_files(target),
            'destRoot': dest_root,
            'backupOfOldVersion': None if args.no_backup_note else backup,
            'trigger': '新开会话后输入“网上阅卷”或“考试评价一体化平台批阅”即可自动触发（WorkBuddy Code 也可输入 /fif-online-grading）',
            'hint': '若刚新建了 .user_skills / .codebuddy / .agents 目录而当前会话尚未看到技能，请新开一个会话再触发。'
        }
        print(json.dumps(out, ensure_ascii=False, indent=2))
    except Exception as e:
        print(json.dumps({'ok': False, 'error': str(e)}, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)


if __name__ == '__main__':
    main()
