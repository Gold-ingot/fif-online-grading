#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
audit_rules.py — 对服务端回读快照做通用批注/分数机器审计（本地离线运行）

设计原则：把“确定的硬错误”（ERROR）与“基于距离/关键词的提示项”（WARN）分开，避免误报引发无谓返工。

输入 JSON：
{
  "items": [
    {
      "key": "2_学号", "q": 2, "uc": "学号", "name": "可选", "recId": "...",
      "expectScore": 3.5,          // 可选：初评或期望分；不传则只审内部一致性，不审与初评差异
      "srv": { ... loadMarked 返回 JSON ... }   // 或直接给 "totalScore" 与 "markContent"
    }
  ],
  "overrides": {                   // 可选：老师授权的改分白名单 { "<key>": 2.5 } 或 { "<key>": {"score": 2.5, "reason": "..."} }
    "2_20240001": 2.5
  },
  "onlineKeep": ["1_xxx"],         // 可选：线上人工定稿保护卷 key 列表（仍审 spotSum 闭合，但不报 expectScore 差异）
  "allowedFullSpots": ["+1.5"],    // 可选：评分标准允许作为满分的带小数值（不填则所有带小数分值挂在全对√上会给 WARN 提示供核对）
  "maxPairDist": 220               // 可选：图标与短评最大允许配对距离（自然像素，默认 220）
}

命令行：
  python audit_rules.py --input srv_all.json --out audit_report.json --md audit_report.md
  python audit_rules.py --self-test
"""
import argparse
import json
import math
from collections import Counter

POSITIVE_WORDS = ('正确', '答对', '无误', '准确', '完整', '得当')
NEGATION_WORDS = ('不', '未', '错', '误', '缺', '少', '漏', '反', '混', '差', '偏离', '失', '非', '欠')
SEVERE_NEG_ON_RIGHT = ('错误', '答错', '扣分', '写反', '完全不对', '概念混淆')


def note_units(s):
    return sum(1.0 if ord(ch) > 255 else 0.55 for ch in str(s or ''))


def r_dist(a, b):
    dx = max(0, b[0] - a[2], a[0] - b[2])
    dy = max(0, b[1] - a[3], a[1] - b[3])
    return math.hypot(dx, dy)


def extract_payload(it):
    srv = it.get('srv') or it
    if 'topicInfo' in srv:
        ti = srv.get('topicInfo') or {}
        trace = ti.get('trace') or {}
        total = trace.get('totalScore')
        mc_raw = trace.get('markContent') or '[]'
        ms = ti.get('markingScores') or []
    else:
        total = srv.get('totalScore', it.get('totalScore'))
        mc_raw = srv.get('markContent', it.get('markContent', '[]'))
        ms = srv.get('markingScores', [])
    mc = json.loads(mc_raw) if isinstance(mc_raw, str) else (mc_raw or [])
    return (float(total) if total is not None and total != '' else None), mc, ms


def hungarian_min_cost(cost):
    """纯 Python 匈牙利算法，求方阵最小总代价指派，返回 (row, col) 索引对列表"""
    n = len(cost)
    if n == 0:
        return []
    u = [0.0] * (n + 1)
    v = [0.0] * (n + 1)
    p = [0] * (n + 1)
    way = [0] * (n + 1)
    for i in range(1, n + 1):
        p[0] = i
        j0 = 0
        minv = [1e18] * (n + 1)
        used = [False] * (n + 1)
        while True:
            used[j0] = True
            i0 = p[j0]
            delta = 1e18
            j1 = 0
            for j in range(1, n + 1):
                if not used[j]:
                    cur = cost[i0 - 1][j - 1] - u[i0] - v[j]
                    if cur < minv[j]:
                        minv[j] = cur
                        way[j] = j0
                    if minv[j] < delta:
                        delta = minv[j]
                        j1 = j
            for j in range(n + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while True:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
            if j0 == 0:
                break
    out = []
    for j in range(1, n + 1):
        if p[j] != 0:
            out.append((p[j] - 1, j - 1))
    return out


def audit(input_data, strict=False):
    items = input_data.get('items', input_data if isinstance(input_data, list) else [])
    overrides = dict(input_data.get('overrides') or {})
    online_keep = set(input_data.get('onlineKeep') or [])
    # 命令行外部 overrides 由 main 合并进 input_data

    issue_list = []
    stats = Counter()

    for it in items:
        key = it.get('key') or f"{it.get('q', '')}_{it.get('uc', '')}"
        W = float(it.get('W') or 942)
        H = float(it.get('H') or 367)
        total, mc, ms = extract_payload(it)
        stats['totalItems'] += 1

        def add(level, code, msg):
            stats[code] += 1
            if level == 'ERROR':
                stats['errors'] += 1
            else:
                stats['warns'] += 1
            issue_list.append({'key': key, 'level': level, 'code': code, 'msg': msg})

        icons, spots, notes = [], [], []
        for m in mc:
            t = m.get('type')
            x = float(m.get('x') or 0) * W / 100.0
            y = float(m.get('y') or 0) * H / 100.0
            # 字段名严格是 w, h（不是 width, height）
            # 字段名严格是 w, h（不是 width, height），存储值为相对宽高的百分比数值
            w = (float(m['w']) * W / 100.0) if m.get('w') not in (None, '') else (49.0 if t in ('rightfd', 'halffd', 'wrongfd') else 216.0)
            h = (float(m['h']) * H / 100.0) if m.get('h') not in (None, '') else (43.5 if t in ('rightfd', 'halffd', 'wrongfd') else 30.0)
            rect = (x, y, x + w, y + h)
            if t in ('rightfd', 'halffd', 'wrongfd'):
                icons.append({'type': t, 'x': x, 'y': y, 'rect': (x, y, x + 49, y + 44), 'raw': m})
            elif t == 'spotMark':
                spots.append({'content': str(m.get('content', '') or '').strip(), 'x': x, 'y': y, 'rect': (x, y, x + 52, y + 36), 'raw': m})
            elif t == 'edit':
                notes.append({'content': str(m.get('content', '') or ''), 'x': x, 'y': y, 'w': w, 'rect': (x, y, x + 216, y + 30), 'raw': m})

        # 1. 分值闭合（硬规则 ERROR）
        sm_sum = 0.0
        for s in spots:
            try:
                sm_sum += float(s['content'].replace('+', '').strip())
            except Exception:
                add('ERROR', 'spot_not_number', f"无法解析分值 spot 文本: {s['content']}")
        if total is not None and abs(sm_sum - total) > 1e-6:
            add('ERROR', 'spotSum_mismatch', f'spot分值合计({sm_sum}) != totalScore({total})')

        role_sum = sum(float(r.get('score', 0) or 0) for r in ms) if ms else None
        if total is not None and role_sum is not None and abs(role_sum - total) > 1e-6:
            add('WARN', 'roleScore_sum_diff', f'markingScores 合计({role_sum}) 与 trace.totalScore({total}) 不同（如双评/仲裁请人工确认）')

        # 2. 分数期望与白名单核对
        if key in online_keep:
            pass  # 线上人工定稿保护，不比对初评分
        else:
            ov = overrides.get(key)
            ov_score = None
            if isinstance(ov, dict):
                ov_score = ov.get('score')
            elif ov is not None:
                ov_score = ov
            if ov_score is not None and total is not None and abs(float(ov_score) - total) > 1e-6:
                add('ERROR', 'override_score_diff', f'授权改分为 {ov_score}，但服务端实际为 {total}')
            elif ov_score is None and it.get('expectScore') is not None and total is not None and abs(float(it['expectScore']) - total) > 1e-6:
                add('ERROR', 'unauthorized_score_diff', f'服务端分({total})偏离期望/初评分({it["expectScore"]})且无授权白名单')

        # 3. 图标与分值配对
        # 建立每个 spot 最近的图标归属
        spot_owner = {}
        for si, s in enumerate(spots):
            best_i, best_d = -1, 1e9
            for ii, ic in enumerate(icons):
                d = math.hypot(ic['x'] - s['x'], ic['y'] - s['y'])
                if d < best_d:
                    best_d, best_i = d, ii
            spot_owner[si] = best_i
            if best_i >= 0 and icons[best_i]['type'] == 'wrongfd' and best_d < 110:
                add('WARN', 'spot_near_wrongfd', f"分值 {s['content']} 紧邻 wrongfd(×)，确认是否为该 × 误挂分值")

        for ii, ic in enumerate(icons):
            my_spots = [s for si, s in enumerate(spots) if spot_owner.get(si) == ii and math.hypot(ic['x'] - s['x'], ic['y'] - s['y']) < 115]
            if ic['type'] == 'wrongfd' and my_spots:
                add('WARN', 'wrongfd_has_spot', 'wrongfd(×) 右侧带有分值节点，建议复核')
            if ic['type'] == 'rightfd' and my_spots:
                allowed_fs = [str(x) if str(x).startswith('+') else '+' + str(x) for x in (it.get('allowedFullSpots') or input_data.get('allowedFullSpots') or [])]
                for s in my_spots:
                    if '.' in s['content'] and s['content'] not in allowed_fs:
                        # 带小数的分值挂在全对√上：是提示项（因为有的采分点满分本身含 0.5），严格模式下升为 ERROR
                        lvl = 'ERROR' if strict else 'WARN'
                        add(lvl, 'rightfd_fractional_spot', f"全对√ 配带小数值 {s['content']}，请对照采分点满分确认是否属于部分分误打全对")

        # 4. 短评存在性、归属距离与语义
        # 先做“图标 ↔ 短评”全局最优一对一最小距离指派（匈牙利算法，避免贪心抢占邻组短评）
        # 允许最大配对距离默认 220px，可由 input 的 maxPairDist 覆盖
        max_pair_d = float(input_data.get('maxPairDist') or 220)
        n_i, n_n = len(icons), len(notes)
        size = n_i + n_n
        pairs_ij = []
        used_i, used_n = set(), set()
        if n_i and n_n:
            inf_c = 1e7
            dummy_c = max_pair_d  # 每个虚拟节点代价 = max_pair_d，成对虚拟节点代价 2*max_pair_d 高于任何合法真实配对
            mat = [[0.0] * size for _ in range(size)]
            for i in range(size):
                for j in range(size):
                    is_ri = i < n_i
                    is_rn = j < n_n
                    if is_ri and is_rn:
                        d = r_dist(icons[i]['rect'], notes[j]['rect'])
                        mat[i][j] = d if d <= max_pair_d else inf_c
                    elif is_ri and not is_rn:
                        mat[i][j] = dummy_c if (j - n_n) == i else inf_c
                    elif not is_ri and is_rn:
                        mat[i][j] = dummy_c if (i - n_i) == (j % max(1, n_n)) and (i - n_i) < n_n else dummy_c
                    else:
                        mat[i][j] = 0.0
            for r_i, c_j in hungarian_min_cost(mat):
                if r_i < n_i and c_j < n_n and mat[r_i][c_j] < inf_c:
                    pairs_ij.append((r_i, c_j, mat[r_i][c_j]))
                    used_i.add(r_i)
                    used_n.add(c_j)

        for ni, n in enumerate(notes):
            if not n['content'].strip():
                add('WARN', 'empty_note', f"存在空白短评框 ({n['x']:.0f},{n['y']:.0f})")
            if note_units(n['content']) > 16:
                add('WARN', 'note_too_long', f"短评 {note_units(n['content']):.1f} 汉字当量，超过16有截断风险: {n['content']}")
            # 按平台重载默认宽度 216px 检查右缘是否超出卷面宽度
            if n['x'] + 216 > W:
                add('WARN', 'note_right_overrun', f"短评按默认宽216px右缘 {n['x']+216:.0f} 超出卷面宽 {W:.0f}: {n['content']}")
            if ni not in used_n:
                add('WARN', 'orphan_note', f"短评“{n['content']}”在 {max_pair_d:.0f}px 内找不到可配对的图标，可能多余或远挂")

        for ii, ic in enumerate(icons):
            if ii not in used_i:
                add('WARN', 'icon_without_note', f"{ic['type']} ({ic['x']:.0f},{ic['y']:.0f}) 在 {max_pair_d:.0f}px 内未配对到短评，确认是否缺短评")

        for ii, ni, best_d in pairs_ij:
            ic, best_n = icons[ii], notes[ni]
            # 只有存在“尚未配对到任何短评的其他图标”比本图标离这条短评更近时，才是真归属歧义
            closer_unpaired = False
            for jj, oc in enumerate(icons):
                if jj == ii or jj in used_i:
                    continue
                if r_dist(oc['rect'], best_n['rect']) < best_d - 5:
                    closer_unpaired = True
                    break
            if closer_unpaired:
                add('WARN', 'note_owner_ambiguous', f"短评“{best_n['content']}”附近存在未配对的图标离它更近，归属可能错位")

            # 语义一致性提示（先剔除“无误/不错”等含否定字样的正向短语，避免“误”字误命中）
            txt = best_n['content']
            cleaned = txt
            for phrase in ('无误', '不错', '无遗漏', '没有错误', '毫无错误', '不漏', '不缺'):
                cleaned = cleaned.replace(phrase, '')
            if best_d < 130:
                if ic['type'] == 'wrongfd':
                    has_pos = any(w in txt for w in POSITIVE_WORDS)
                    has_neg = any(w in cleaned for w in NEGATION_WORDS)
                    if has_pos and not has_neg:
                        add('WARN', 'wrongfd_positive_note', f"× 旁短评看似纯肯定语句: “{txt}”，请确认是否挂错图标")
                elif ic['type'] == 'rightfd':
                    if any(w in cleaned for w in SEVERE_NEG_ON_RIGHT):
                        add('WARN', 'rightfd_negative_note', f"√ 旁短评含明显扣分词: “{txt}”，请确认是否应打半对")

    summary = {k: v for k, v in sorted(stats.items())}
    return {
        'ok': summary.get('errors', 0) == 0,
        'summary': summary,
        'issues': issue_list
    }


def write_md(report, md_path):
    s = report['summary']
    lines = [
        '# 阅卷全量机器审计报告',
        '',
        f"- 总体结论：{'通过（无 ERROR）' if report['ok'] else '存在 ERROR 需处理'}",
        f"- 审计试卷数：{s.get('totalItems', 0)}",
        f"- ERROR 数：{s.get('errors', 0)}；WARN 提示数：{s.get('warns', 0)}",
        '',
        '## 分类计数',
        ''
    ]
    for k, v in sorted(s.items()):
        if k not in ('totalItems', 'errors', 'warns'):
            lines.append(f'- `{k}`: {v}')
    lines += ['', '## 明细（ERROR 在前，WARN 在后）', '']
    ordered = sorted(report['issues'], key=lambda x: (0 if x['level'] == 'ERROR' else 1, x['key']))
    for it in ordered[:600]:
        lines.append(f"- [{it['level']}] `{it['key']}` `{it['code']}`：{it['msg']}")
    if len(ordered) > 600:
        lines.append(f'- ...（其余 {len(ordered) - 600} 条见 JSON）')
    with open(md_path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines))


def self_test():
    def mk_srv(total, marks):
        return {'topicInfo': {'trace': {'totalScore': total, 'markContent': json.dumps(marks)}, 'markingScores': [{'role': 'marking1', 'score': total}]}}

    good_marks = [
        {'type': 'rightfd', 'x': 20, 'y': 10, 'w': 5.29, 'h': 11, 'content': ''},
        {'type': 'spotMark', 'x': 26, 'y': 9, 'w': 6, 'h': 12, 'content': '+2'},
        {'type': 'edit', 'x': 33, 'y': 10, 'w': 22, 'h': 8, 'content': '概念定义准确'},
        {'type': 'halffd', 'x': 20, 'y': 50, 'w': 5.29, 'h': 11, 'content': ''},
        {'type': 'spotMark', 'x': 26, 'y': 49, 'w': 6, 'h': 12, 'content': '+1.5'},
        {'type': 'edit', 'x': 36, 'y': 50, 'w': 22, 'h': 8, 'content': '要点答对，缺必要条件'}
    ]
    # good case
    r1 = audit({'items': [{'key': '1_001', 'expectScore': 3.5, 'srv': mk_srv(3.5, good_marks)}]})
    assert r1['ok'], f'good case should pass: {r1}'

    # bad case 1: unauthorized score diff + spotSum mismatch
    bad1 = json.loads(json.dumps(good_marks))
    r2 = audit({'items': [{'key': '1_002', 'expectScore': 3.5, 'srv': mk_srv(4.5, bad1)}]})
    codes2 = {i['code'] for i in r2['issues']}
    assert 'unauthorized_score_diff' in codes2 and 'spotSum_mismatch' in codes2

    # bad case 3: wrongfd with positive note
    bad3 = [
        {'type': 'wrongfd', 'x': 20, 'y': 20, 'w': 5.29, 'h': 11, 'content': ''},
        {'type': 'edit', 'x': 28, 'y': 20, 'w': 22, 'h': 8, 'content': '公式正确无误'}
    ]
    r3 = audit({'items': [{'key': '1_003', 'srv': mk_srv(0, bad3)}]})
    assert any(i['code'] == 'wrongfd_positive_note' for i in r3['issues'])

    # override allows score diff
    r4 = audit({'items': [{'key': '1_002', 'expectScore': 3.5, 'srv': mk_srv(4.5, good_marks)}], 'overrides': {'1_002': 4.5}})
    # smSum is 3.5 != 4.5 so spotSum error remains, unauthorized_score_diff gone
    codes4 = {i['code'] for i in r4['issues']}
    assert 'unauthorized_score_diff' not in codes4 and 'override_score_diff' not in codes4
    print('SELF-TEST PASSED')


def main():
    ap = argparse.ArgumentParser(description='阅卷服务端快照规则审计')
    ap.add_argument('--input', help='输入 JSON 路径')
    ap.add_argument('--overrides', help='可选：score_overrides.json 路径（外部合并）')
    ap.add_argument('--out', help='输出 JSON 报告路径')
    ap.add_argument('--md', help='输出 Markdown 报告路径')
    ap.add_argument('--strict', action='store_true', help='严格模式：将全对√配小数分值直接判为 ERROR')
    ap.add_argument('--self-test', action='store_true')
    args = ap.parse_args()
    if args.self_test:
        self_test()
        return
    if not args.input:
        ap.error('必须提供 --input 或 --self-test')
    with open(args.input, 'r', encoding='utf-8') as f:
        data = json.load(f)
    if args.overrides:
        with open(args.overrides, 'r', encoding='utf-8') as f:
            ext_ov = json.load(f)
        merged = dict(data.get('overrides') or {})
        merged.update(ext_ov)
        data['overrides'] = merged
    rep = audit(data, strict=args.strict)
    if args.out:
        with open(args.out, 'w', encoding='utf-8') as f:
            json.dump(rep, f, ensure_ascii=False, indent=2)
    if args.md:
        write_md(rep, args.md)
    print(json.dumps({'ok': rep['ok'], 'summary': rep['summary']}, ensure_ascii=False))


if __name__ == '__main__':
    main()
