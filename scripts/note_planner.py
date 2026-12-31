#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
note_planner.py — 通用短评净白位置求解与模拟预览渲染工具（不依赖任何固定题号/本地缓存）

输入 JSON 结构：
{
  "items": [
    {
      "key": "2_学号", "q": 2, "uc": "学号", "name": "可选", "recId": "可选",
      "img": "1:1干净手写原图路径(无红标)", "W": 942, "H": 367,   // W/H 省略时自动从图片读取
      "panelX": 968,                                              // 可选：右侧打分面板左缘自然坐标，限制短评右缘不越界
      "score": 2.5,                                               // 该题目标总分（用于闭合校验，必须与 plan 的 spot 之和一致）
      "plan": [
        {"type": "rightfd", "spot": "+1", "note": "概念定义准确", "x": 100, "y": 40},
        {"type": "halffd",  "spot": "+1.5", "note": "要点答对，缺必要条件", "x": 220, "y": 130},
        {"type": "wrongfd", "spot": "", "note": "因果关系写反", "x": 300, "y": 210}
      ]
    }
  ]
}

命令行：
  python note_planner.py --input plan.json --out solved.json --preview-dir ./prev [--note-w 216] [--note-h 30] [--max-down 32] [--oth-margin 7]
  python note_planner.py --self-test
"""
import argparse
import json
import math
import os
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFont


def note_units(s):
    return sum(1.0 if ord(ch) > 255 else 0.55 for ch in str(s or ''))


def load_font(size, bold=False):
    windir = os.environ.get('WINDIR', r'C:\Windows')
    fonts_dir = os.path.join(windir, 'Fonts')
    candidates = []
    if bold:
        candidates += [os.path.join(fonts_dir, 'arialbd.ttf'), os.path.join(fonts_dir, 'msyhbd.ttc')]
    candidates += [os.path.join(fonts_dir, 'msyh.ttc'), os.path.join(fonts_dir, 'simhei.ttf')]
    for p in candidates:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    return ImageFont.load_default()


def r_overlap(a, b, gap=3):
    return (a[0] < b[2] + gap and a[2] + gap > b[0] and a[1] < b[3] + gap and a[3] + gap > b[1])


def r_dist(a, b):
    dx = max(0, b[0] - a[2], a[0] - b[2])
    dy = max(0, b[1] - a[3], a[1] - b[3])
    return math.hypot(dx, dy)


class InkMap:
    def __init__(self):
        self.cache = {}

    def get_dark(self, img_path):
        rp = os.path.abspath(img_path)
        if rp not in self.cache:
            g = np.array(Image.open(rp).convert('L'))
            self.cache[rp] = (g < 165)
        return self.cache[rp]


def solve_item_notes(plans, icon_coords, dark, W, H, note_w=216, note_h=30, max_d_own=32, oth_margin=7, panel_x=None, outer_w=258, outer_h=35):
    """为每条计划求解短评左上角自然像素坐标，返回 (out_list, err_str, metrics_list)"""
    limit_x = (panel_x - 8) if panel_x else (W - 2)
    icons, geoms = [], []
    for i, (ix, iy) in enumerate(icon_coords):
        pl = plans[i]
        ic_w = 112 if pl.get('spot') else 50
        ix = float(max(4, min(float(ix), limit_x - ic_w)))
        iy = float(max(4, min(float(iy), H - 48)))
        icons.append((ix, iy))

    for i, (ix, iy) in enumerate(icons):
        ic = (ix, iy, ix + 49, iy + 44)
        sp = None
        s = plans[i].get('spot')
        if s:
            off = 52 if len(str(s)) > 2 else 48
            spw = 62 if len(str(s)) > 2 else 38
            sp = (ix + off, iy - 5, ix + off + spw, iy + 47)
        geoms.append((ic, sp))

    def build_cands(max_down, margin):
        all_cands = []
        for i, p in enumerate(plans):
            ic_a, sp_a = geoms[i]
            gx0 = ic_a[0]
            gx1 = sp_a[2] if sp_a else ic_a[2]
            ix, iy = icons[i]
            cands = []
            seeds = []
            # R: 右侧同行紧邻
            for dx in range(4, 20, 4):
                for dy in range(-26, 34, 4):
                    seeds.append((gx1 + dx, iy + dy, 0))
            # L: 左侧紧邻（次优先）
            for dx in range(4, 24, 4):
                for dy in range(-20, 24, 4):
                    seeds.append((ix - note_w - dx, iy + dy, 4))
            # U/D: 上下窄净白处
            for gap_y in range(4, 26, 4):
                ny_u = int(ic_a[1]) - note_h - gap_y
                ny_d = int(ic_a[3]) + gap_y
                for nx in range(max(2, int(gx0) - 70), min(int(limit_x) - note_w, int(gx1) - 20) + 1, 6):
                    seeds.append((nx, ny_u, 2))
                    seeds.append((nx, ny_d, 1))
            seen = set()
            for nx, ny, m_pen in seeds:
                nx, ny = round(nx), round(ny)
                if (nx, ny) in seen:
                    continue
                seen.add((nx, ny))
                nb = (nx, ny, nx + note_w, ny + note_h)
                if nb[0] < 1 or nb[1] < 1 or nb[2] > limit_x or nb[3] > H - 1:
                    continue
                # 外框不与任何图标组重叠
                bad = False
                for ic_b, sp_b in geoms:
                    if r_overlap(nb, ic_b, 2) or (sp_b and r_overlap(nb, sp_b, 2)):
                        bad = True
                        break
                if bad:
                    continue
                d_own = min(r_dist(nb, ic_a), r_dist(nb, sp_a) if sp_a else 9999)
                if d_own > max_down:
                    continue
                d_oth = 9999
                for j, (ic_b, sp_b) in enumerate(geoms):
                    if j == i:
                        continue
                    d_oth = min(d_oth, r_dist(nb, ic_b), r_dist(nb, sp_b) if sp_b else 9999)
                if d_oth < max(11, d_own + margin):
                    continue
                # 文字本体墨迹率（而非整个大框，减少因邻字在框尾导致的过度排斥，同时保证字不压笔画）
                tw = min(note_w, int(note_units(p.get('note', '')) * 13) + 10)
                ink_frac = float(dark[ny:ny + note_h, nx:nx + tw].mean()) if (ny >= 0 and nx + tw <= dark.shape[1]) else 1.0
                # 同时把外框墨迹率作为次要权重，避免长框压字
                frame_ink = float(dark[ny:ny + note_h, nx:nx + note_w].mean())
                sc = ink_frac * 780 + frame_ink * 180 + d_own * 2.4 + m_pen
                cands.append((sc, nb))
            cands.sort(key=lambda t: t[0])
            diverse = []
            for c in cands:
                if all(abs(c[1][0] - d[1][0]) > 14 or abs(c[1][1] - d[1][1]) > 10 for d in diverse):
                    diverse.append(c)
                if len(diverse) >= 70:
                    break
            all_cands.append(diverse)
            if not diverse:
                return None
        return all_cands

    max_down, margin = max_d_own, oth_margin
    for attempt in range(3):
        all_cands = build_cands(max_down, margin)
        if all_cands is None:
            max_down += 10
            margin = max(4, margin - 2)
            continue
        order = sorted(range(len(plans)), key=lambda i: len(all_cands[i]))
        best = [1e18, None]
        chosen = [None] * len(plans)

        # 限制搜索步数避免极端拥挤卷长时间回溯
        budget = [200000]

        def dfs(k, cost):
            if cost >= best[0] or budget[0] <= 0:
                return
            budget[0] -= 1
            if k == len(order):
                best[0] = cost
                best[1] = list(chosen)
                return
            i = order[k]
            for sc, nb in all_cands[i]:
                ok = True
                for j in range(len(plans)):
                    if chosen[j] is not None and r_overlap(nb, chosen[j], 3):
                        ok = False
                        break
                if ok:
                    chosen[i] = nb
                    dfs(k + 1, cost + sc)
                    chosen[i] = None
                    if budget[0] <= 0:
                        return

        dfs(0, 0.0)
        if best[1] is not None:
            break
        max_down += 10
        margin = max(4, margin - 2)

    if best[1] is None:
        return None, '未找到满足“不重叠且紧贴本组”的联合短评位置（候选区过挤，需调整图标锚点或人工指定 notePos）', []

    out, metrics, warns = [], [], []
    for i, p in enumerate(plans):
        x, y = icons[i]
        nb = best[1][i]
        nx, ny = float(nb[0]), float(nb[1])
        sp_a = geoms[i][1]
        ic_a = geoms[i][0]
        d_own = min(r_dist(nb, ic_a), r_dist(nb, sp_a) if sp_a else 9999)
        d_oth = min([min(r_dist(nb, b[0]), r_dist(nb, b[1]) if b[1] else 9999) for j, b in enumerate(geoms) if j != i] or [9999])
        tw = int(note_units(p.get('note', '')) * 13) + 8
        metrics.append({'i': i, 'dOwn': round(d_own, 1), 'dOth': round(d_oth, 1), 'textPx': tw})

        item_w = []
        if p.get('type') == 'wrongfd' and p.get('spot'):
            item_w.append('wrongfd 不应配 spot')
        if p.get('type') in ('rightfd', 'halffd') and not p.get('spot'):
            item_w.append('得分图标缺 spot')
        if p.get('type') == 'wrongfd' and p.get('note') and not p.get('spot'):
            pass  # wrongfd + note 正常
        u = note_units(p.get('note', ''))
        if not p.get('note'):
            item_w.append('缺少短评')
        elif u > 16:
            item_w.append(f'短评偏长({u:.1f}汉字当量)，有截断风险')
        if tw > note_w:
            item_w.append(f'文字估算宽 {tw}px 超过内框宽 {note_w}px')
        if d_oth < max(11, d_own + oth_margin):
            item_w.append(f'宽松解归属间距变小: dOwn={d_own:.0f}, dOth={d_oth:.0f}，请目检预览')
        # 计算平台重载默认宽 outer_w 外框是否压邻组图标
        outer_nb = (nx, ny, nx + outer_w, ny + outer_h)
        for j, (ic_b, sp_b) in enumerate(geoms):
            if j == i:
                continue
            if r_overlap(outer_nb, ic_b, 1) or (sp_b and r_overlap(outer_nb, sp_b, 1)):
                item_w.append(f'按平台重载默认宽({outer_w}px)外框可能与第{j+1}组图标/分值重叠，请目检')
                break
        if item_w:
            warns.append({'i': i, 'note': p.get('note'), 'warnings': item_w})

        out.append({
            'type': p['type'],
            'spot': p.get('spot') or '',
            'note': p.get('note') or '',
            'x': x, 'y': y,
            'notePos': [nx, ny]
        })
    return out, None, {'metrics': metrics, 'warnings': warns}


def draw_icon(draw, x, y, t):
    red = (222, 40, 45)
    if t == 'rightfd':
        draw.line([(x + 5, y + 22), (x + 17, y + 36), (x + 38, y + 6)], fill=red, width=6)
    elif t == 'halffd':
        # 半对符号：上方短横 + 勾（与平台 halffd 语义一致）
        draw.line([(x + 4, y + 22), (x + 15, y + 36), (x + 36, y + 8)], fill=red, width=5)
        draw.line([(x + 10, y + 6), (x + 35, y + 6)], fill=red, width=4)
    elif t == 'wrongfd':
        draw.line([(x + 6, y + 6), (x + 38, y + 38)], fill=red, width=6)
        draw.line([(x + 38, y + 6), (x + 6, y + 38)], fill=red, width=6)


def render_solved_previews(items_meta, solved_map, outdir, per_sheet=6, note_w=216, note_h=30):
    os.makedirs(outdir, exist_ok=True)
    for f in os.listdir(outdir):
        if f.startswith('prev_') and f.endswith('.jpg'):
            try:
                os.remove(os.path.join(outdir, f))
            except OSError:
                pass
    font_note = load_font(13)
    font_spot = load_font(22, bold=True)
    font_title = load_font(14)
    keys = [it['key'] for it in items_meta]
    meta_by_key = {it['key']: it for it in items_meta}
    paths = []
    for si in range(0, len(keys), per_sheet):
        chunk = keys[si:si + per_sheet]
        canvas = Image.new('RGB', (1440, 1080), (232, 235, 242))
        dr = ImageDraw.Draw(canvas)
        for k, key in enumerate(chunk):
            it = meta_by_key[key]
            W, H = int(it['W']), int(it['H'])
            im = Image.open(it['img']).convert('RGB')
            im = im.resize((W, H)) if im.size != (W, H) else im
            bdr = ImageDraw.Draw(im)
            solved = solved_map[key]
            for p in solved:
                x, y = p['x'], p['y']
                draw_icon(bdr, x, y, p['type'])
                if p.get('spot'):
                    sx = x + (52 if len(str(p['spot'])) > 2 else 48)
                    # 与平台一致：spot 外框顶为 y-5，文字绘制在其下方约 8px 处
                    bdr.text((sx + 2, y + 3), p['spot'], font=font_spot, fill=(222, 40, 45))
                nx, ny = p['notePos']
                bdr.rectangle([nx, ny, nx + note_w, ny + note_h], fill=(255, 244, 246), outline=(210, 135, 145))
                bdr.text((nx + 4, ny + 5), p.get('note', ''), font=font_note, fill=(195, 40, 50))
            cols = 2 if per_sheet != 1 else 1
            rows = int(math.ceil(per_sheet / cols))
            cell_w = 720 if cols == 2 else 1420
            cell_h = int(1050 / rows)
            sc = min((cell_w - 20) / W, (cell_h - 34) / H)
            im2 = im.resize((max(1, int(W * sc)), max(1, int(H * sc))))
            ox = (k % cols) * cell_w + 8
            oy = (k // cols) * cell_h + 24
            canvas.paste(im2, (ox, oy))
            title = f"{key} {it.get('name', '')}  score={it.get('score', '')}"
            dr.text((ox, oy - 19), title, font=font_title, fill=(25, 25, 25))
        outp = os.path.join(outdir, f'prev_{si // per_sheet + 1:02d}.jpg')
        canvas.save(outp, quality=90)
        paths.append(outp)
    return paths


def run(input_path, out_path, preview_dir, args):
    with open(input_path, 'r', encoding='utf-8') as f:
        data = json.load(f)
    raw_items = data.get('items', data if isinstance(data, list) else [])
    ink = InkMap()
    meta_list, solved_map = [], {}
    all_warnings, errors = [], []

    for idx, it in enumerate(raw_items):
        key = it.get('key') or f"{it.get('q', idx)}_{it.get('uc', idx)}"
        img_p = it['img']
        with Image.open(img_p) as im0:
            W, H = int(it.get('W') or im0.size[0]), int(it.get('H') or im0.size[1])
        plan = it.get('plan', [])
        meta = {'key': key, 'name': it.get('name', ''), 'img': img_p, 'W': W, 'H': H, 'score': it.get('score')}
        meta_list.append(meta)

        # 校验分值闭合
        spot_sum = sum(float(str(p['spot']).replace('+', '')) for p in plan if p.get('spot'))
        if it.get('score') is not None and abs(spot_sum - float(it['score'])) > 1e-6:
            errors.append({'key': key, 'error': f'spot合计({spot_sum}) != score({it["score"]})'})

        if args.keep_existing_pos and all(p.get('notePos') for p in plan):
            out = [{'type': p['type'], 'spot': p.get('spot') or '', 'note': p.get('note') or '', 'x': p['x'], 'y': p['y'], 'notePos': list(p['notePos'])} for p in plan]
            solved_map[key] = out
            continue

        dark = ink.get_dark(img_p)
        icon_coords = [(p['x'], p['y']) for p in plan]
        solved, err, info = solve_item_notes(
            plan, icon_coords, dark, W, H,
            note_w=args.note_w, note_h=args.note_h,
            max_d_own=args.max_down, oth_margin=args.oth_margin,
            panel_x=it.get('panelX')
        )
        if err:
            errors.append({'key': key, 'error': err})
            solved_map[key] = [{**p, 'notePos': list(p.get('notePos') or [p['x'] + 110, p['y']])} for p in plan]
        else:
            solved_map[key] = solved
            if info and info.get('warnings'):
                all_warnings.append({'key': key, 'warnings': info['warnings']})

    previews = render_solved_previews(meta_list, solved_map, preview_dir, per_sheet=args.per_sheet, note_w=args.note_w, note_h=args.note_h)

    push_items = []
    by_key = {it.get('key') or f"{it.get('q')}_{it.get('uc')}": it for it in raw_items}
    for meta in meta_list:
        k = meta['key']
        src = by_key[k]
        push_items.append({
            'key': k, 'q': src.get('q'), 'uc': src.get('uc'), 'name': src.get('name'),
            'recId': src.get('recId'), 'W': meta['W'], 'H': meta['H'],
            'score': src.get('score'), 'plan': solved_map[k]
        })

    result = {
        'ok': len(errors) == 0,
        'itemCount': len(meta_list),
        'errors': errors,
        'warnings': all_warnings,
        'previews': previews,
        'pushItems': push_items
    }
    if out_path:
        with open(out_path, 'w', encoding='utf-8') as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
    return result


def self_test():
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        img_p = os.path.join(td, 'clean_test.png')
        im = Image.new('RGB', (942, 367), 'white')
        dr = ImageDraw.Draw(im)
        # 模拟几行手写字墨迹
        for row_y in (30, 80, 135, 190, 250):
            dr.rectangle([20, row_y, 600, row_y + 22], fill=(40, 40, 40))
        im.save(img_p)
        payload = {
            'items': [{
                'key': '1_TEST', 'q': 1, 'uc': 'TEST', 'img': img_p, 'score': 2.5,
                'plan': [
                    {'type': 'rightfd', 'spot': '+1', 'note': '概念判断正确', 'x': 610, 'y': 24},
                    {'type': 'halffd', 'spot': '+1.5', 'note': '要点答对，缺关键条件', 'x': 610, 'y': 126},
                    {'type': 'wrongfd', 'spot': '', 'note': '因果逻辑写反', 'x': 610, 'y': 244}
                ]
            }]
        }
        in_p = os.path.join(td, 'in.json')
        with open(in_p, 'w', encoding='utf-8') as f:
            json.dump(payload, f, ensure_ascii=False)
        out_p = os.path.join(td, 'out.json')
        res = run(in_p, out_p, os.path.join(td, 'prev'), argparse.Namespace(
            keep_existing_pos=False, note_w=216, note_h=30, max_down=32, oth_margin=7, per_sheet=6
        ))
        assert res['ok'], f'self-test failed: {res["errors"]}'
        assert len(res['pushItems'][0]['plan']) == 3
        assert all(os.path.exists(p) for p in res['previews'])
        print('SELF-TEST PASSED:', json.dumps({'pushItems': len(res['pushItems']), 'previews': len(res['previews'])}, ensure_ascii=False))


def main():
    ap = argparse.ArgumentParser(description='短评净白位置求解与预览渲染')
    ap.add_argument('--input', help='输入 JSON 路径')
    ap.add_argument('--out', help='输出 JSON 路径')
    ap.add_argument('--preview-dir', default='./note_previews', help='预览图输出目录')
    ap.add_argument('--note-w', type=int, default=216)
    ap.add_argument('--note-h', type=int, default=30)
    ap.add_argument('--max-down', type=float, default=32)
    ap.add_argument('--oth-margin', type=float, default=7)
    ap.add_argument('--per-sheet', type=int, default=6)
    ap.add_argument('--keep-existing-pos', action='store_true', help='保留 plan 中已有的 notePos 仅做审计与预览')
    ap.add_argument('--self-test', action='store_true')
    args = ap.parse_args()
    if args.self_test:
        self_test()
        return
    if not args.input:
        ap.error('必须提供 --input 或 --self-test')
    res = run(args.input, args.out, args.preview_dir, args)
    print(json.dumps({
        'ok': res['ok'], 'itemCount': res['itemCount'],
        'errorCount': len(res['errors']), 'warnItemCount': len(res['warnings']),
        'previews': res['previews'], 'out': args.out
    }, ensure_ascii=False))
    if not res['ok']:
        print(json.dumps(res['errors'], ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
