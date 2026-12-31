#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
render_review.py — 试卷原图与批注复查图通用渲染工具（全程本地离线，不访问网络）

四种模式：
1. 网格定位图（读坐标用）：
   python render_review.py --mode grid --img clean.jpg --out grid.jpg [--step 50]
2. 局部高清放大图（判定字错/笔误用，必须基于 1:1 原图）：
   python render_review.py --mode zoom --img clean.jpg --box 100,80,360,170 --scale 1.6 --out zoom.png
3. 干净原图拼图（手写文字逐份目检用）：
   python render_review.py --mode clean-sheets --input items.json --outdir ./clean_sheets
     items.json: {"items":[{"key":"1_学号","label":"可选说明","img":"路径","W":942,"H":367}, ...]}
4. 服务端真实批注回执图（按 loadMarked 返回的真实 x,y,w,h,content 画到底图上）：
   python render_review.py --mode srv-sheets --input srv_items.json --outdir ./srv_sheets
     srv_items.json: {"items":[{"key":"1_学号","label":"可选说明","img":"路径","W":942,"H":367,"markContent":"[...]"或数组,"score":3.5}, ...]}
     （也可直接把 loadMarked 返回对象放在每项 "srv" 字段里，本工具会自动提取 topicInfo.trace.markContent 与 totalScore）
"""
import argparse
import json
import math
import os

from PIL import Image, ImageDraw, ImageFont


def load_font(size, bold=False):
    windir = os.environ.get('WINDIR', r'C:\Windows')
    fdir = os.path.join(windir, 'Fonts')
    cand = ([os.path.join(fdir, 'arialbd.ttf')] if bold else []) + [os.path.join(fdir, 'msyh.ttc'), os.path.join(fdir, 'simhei.ttf')]
    for p in cand:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    return ImageFont.load_default()


def make_grid_image(img_path, step=50):
    im = Image.open(img_path).convert('RGB')
    w, h = im.size
    dr = ImageDraw.Draw(im)
    font = load_font(11)
    for x in range(0, w, step):
        color = (255, 150, 60) if x % 100 == 0 else (170, 205, 255)
        dr.line([(x, 0), (x, h)], fill=color, width=1)
        if x % 100 == 0:
            dr.text((x + 1, 1), str(x), font=font, fill=(210, 90, 0))
    for y in range(0, h, step):
        color = (255, 150, 60) if y % 100 == 0 else (170, 205, 255)
        dr.line([(0, y), (w, y)], fill=color, width=1)
        if y % 100 == 0:
            dr.text((1, y + 1), str(y), font=font, fill=(210, 90, 0))
    return im


def draw_mark_on_image(im, mc_raw, note_box_w=216, note_box_h=30):
    W, H = im.size
    arr = json.loads(mc_raw) if isinstance(mc_raw, str) else (mc_raw or [])
    dr = ImageDraw.Draw(im)
    font_spot = load_font(22, bold=True)
    font_note = load_font(13)
    red = (222, 40, 45)

    # 先画短评底框再画字，避免遮挡图标绘制（最后画图标与 spot）
    for m in arr:
        t = m.get('type')
        if t != 'edit':
            continue
        x = float(m.get('x', 0)) * W / 100.0
        y = float(m.get('y', 0)) * H / 100.0
        w_saved = float(m.get('w', 0) or 0) * W / 100.0
        bw = note_box_w if (w_saved <= 0 or w_saved > 270 or w_saved < 190) else w_saved
        dr.rectangle([x, y, x + bw, y + note_box_h], fill=(255, 244, 246), outline=(215, 145, 155))
        txt = str(m.get('content', '') or '')
        dr.text((x + 4, y + 5), txt, font=font_note, fill=(192, 38, 48))

    for m in arr:
        t = m.get('type')
        if t not in ('rightfd', 'halffd', 'wrongfd'):
            continue
        x = float(m.get('x', 0)) * W / 100.0
        y = float(m.get('y', 0)) * H / 100.0
        if t == 'rightfd':
            dr.line([(x + 5, y + 22), (x + 17, y + 36), (x + 38, y + 6)], fill=red, width=6)
        elif t == 'halffd':
            dr.line([(x + 4, y + 22), (x + 15, y + 36), (x + 36, y + 8)], fill=red, width=5)
            dr.line([(x + 10, y + 6), (x + 35, y + 6)], fill=red, width=4)
        else:
            dr.line([(x + 6, y + 6), (x + 38, y + 38)], fill=red, width=6)
            dr.line([(x + 38, y + 6), (x + 6, y + 38)], fill=red, width=6)

    for m in arr:
        if m.get('type') != 'spotMark':
            continue
        x = float(m.get('x', 0)) * W / 100.0
        y = float(m.get('y', 0)) * H / 100.0
        dr.text((x + 2, y + 8), str(m.get('content', '') or ''), font=font_spot, fill=red)
    return im


def make_contact_sheets(items, outdir, draw_srv=False, cols=2, rows=3, per_sheet=None):
    os.makedirs(outdir, exist_ok=True)
    per = per_sheet or (cols * rows)
    prefix = 'srv_' if draw_srv else 'clean_'
    for f in os.listdir(outdir):
        if f.startswith(prefix) and f.endswith('.jpg'):
            try:
                os.remove(os.path.join(outdir, f))
            except OSError:
                pass
    font_t = load_font(14)
    cell_w, cell_h = 710, 346
    canvas_w, canvas_h = cols * cell_w + 20, rows * cell_h + 20
    paths = []
    for si in range(0, len(items), per):
        chunk = items[si:si + per]
        canvas = Image.new('RGB', (canvas_w, canvas_h), (232, 235, 242))
        dr = ImageDraw.Draw(canvas)
        for k, it in enumerate(chunk):
            im = Image.open(it['img']).convert('RGB')
            W, H = int(it.get('W') or im.size[0]), int(it.get('H') or im.size[1])
            im = im.resize((W, H))
            mc = None
            score = it.get('score')
            if draw_srv:
                if it.get('markContent') is not None:
                    mc = it['markContent']
                elif it.get('srv'):
                    ti = it['srv'].get('topicInfo', {})
                    mc = ti.get('trace', {}).get('markContent', '[]')
                    score = ti.get('trace', {}).get('totalScore', score)
                im = draw_mark_on_image(im, mc or '[]')
            sc = min((cell_w - 16) / W, (cell_h - 30) / H)
            im2 = im.resize((max(1, int(W * sc)), max(1, int(H * sc))))
            ox = (k % cols) * cell_w + 10
            oy = (k // cols) * cell_h + 24
            canvas.paste(im2, (ox, oy))
            title = f"{it.get('key', '')} {it.get('label', it.get('name', ''))}" + (f"  score={score}" if draw_srv and score is not None else '')
            dr.text((ox, oy - 19), title, font=font_t, fill=(25, 25, 25))
        outp = os.path.join(outdir, f'{prefix}{si // per + 1:02d}.jpg')
        canvas.save(outp, quality=90)
        paths.append(outp)
    return paths


def main():
    ap = argparse.ArgumentParser(description='原图网格/局部放大/干净拼图/服务端回执图渲染')
    ap.add_argument('--mode', required=False, choices=['grid', 'zoom', 'clean-sheets', 'srv-sheets'])
    ap.add_argument('--img', help='单张图片路径（grid / zoom 用）')
    ap.add_argument('--box', help='裁剪框 x0,y0,x1,y1（zoom 用，原图自然像素）')
    ap.add_argument('--scale', type=float, default=1.6, help='放大倍数（zoom 用，默认 1.6）')
    ap.add_argument('--step', type=int, default=50, help='网格间距（grid / zoom 用）')
    ap.add_argument('--grid', action='store_true', help='zoom 图上叠加网格')
    ap.add_argument('--out', help='输出图片路径')
    ap.add_argument('--input', help='items JSON 路径（clean-sheets / srv-sheets 用）')
    ap.add_argument('--outdir', help='拼图输出目录')
    ap.add_argument('--cols', type=int, default=2)
    ap.add_argument('--rows', type=int, default=3)
    ap.add_argument('--self-test', action='store_true')
    args = ap.parse_args()

    if args.self_test:
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            im_p = os.path.join(td, 'c.png')
            Image.new('RGB', (942, 367), 'white').save(im_p)
            g = make_grid_image(im_p)
            assert g.size == (942, 367)
            mc = json.dumps([
                {'type': 'rightfd', 'x': 10, 'y': 10, 'w': 5.29, 'h': 11, 'content': ''},
                {'type': 'spotMark', 'x': 16, 'y': 9, 'w': 6, 'h': 12, 'content': '+1.5'},
                {'type': 'edit', 'x': 24, 'y': 12, 'w': 22.7, 'h': 8.6, 'content': '概念定义准确'}
            ])
            im2 = draw_mark_on_image(Image.open(im_p).convert('RGB'), mc)
            assert im2.size == (942, 367)
            ps = make_contact_sheets([{'key': 't1', 'img': im_p, 'markContent': mc, 'score': 1.5}], os.path.join(td, 'out'), draw_srv=True)
            assert len(ps) == 1 and os.path.exists(ps[0])
        print('SELF-TEST PASSED')
        return
    if not args.mode:
        ap.error('必须提供 --mode 或 --self-test')

    if args.mode == 'grid':
        im = make_grid_image(args.img, args.step)
        im.save(args.out)
        print(json.dumps({'out': args.out, 'size': im.size}, ensure_ascii=False))
    elif args.mode == 'zoom':
        im = Image.open(args.img).convert('RGB')
        box = [int(float(v)) for v in args.box.split(',')]
        crop = im.crop(box)
        nw, nh = int(crop.width * args.scale), int(crop.height * args.scale)
        big = crop.resize((nw, nh), Image.Resampling.LANCZOS)
        if args.grid:
            # 在放大图边框标注原图坐标范围
            big = make_grid_image_from_pil(big, box[0], box[1], args.scale, args.step)
        big.save(args.out)
        print(json.dumps({'out': args.out, 'size': big.size}, ensure_ascii=False))
    else:
        with open(args.input, 'r', encoding='utf-8') as f:
            data = json.load(f)
        items = data.get('items', data if isinstance(data, list) else [])
        paths = make_contact_sheets(items, args.outdir, draw_srv=(args.mode == 'srv-sheets'), cols=args.cols, rows=args.rows)
        print(json.dumps({'count': len(paths), 'paths': paths}, ensure_ascii=False))


def make_grid_image_from_pil(big, x0, y0, scale, step):
    dr = ImageDraw.Draw(big)
    font = load_font(11)
    W, H = big.size
    gx = int(math.floor(x0 / step) * step)
    while gx <= x0 + W / scale:
        px = (gx - x0) * scale
        if 0 <= px < W and gx % 20 == 0:
            dr.line([(px, 0), (px, H)], fill=(170, 205, 255), width=1)
            if gx % 50 == 0:
                dr.text((px + 2, 2), str(gx), font=font, fill=(210, 90, 0))
        gx += 10
    gy = int(math.floor(y0 / step) * step)
    while gy <= y0 + H / scale:
        py = (gy - y0) * scale
        if 0 <= py < H and gy % 20 == 0:
            dr.line([(0, py), (W, py)], fill=(170, 205, 255), width=1)
            if gy % 50 == 0:
                dr.text((2, py + 2), str(gy), font=font, fill=(210, 90, 0))
        gy += 10
    return big


if __name__ == '__main__':
    main()
