#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
make_wb_exprs.py — 为 WorkBuddy 内置浏览器的 CDP `Runtime.evaluate` 工具预生成无转义隐患的 expression JSON 文件

所有表达式均为纯 ASCII 的 IIFE（内部 base64 + TextDecoder 解码中文/JS），无顶层 return、无需 awaitPromise、同步毫秒级返回。
生成的 JSON 形如 {"method":"Runtime.evaluate","params":{"expression":"...","returnByValue":true}}：
- 宿主工具若接收 {method, params}：整体传入；
- 宿主工具若只收 expression/script 字符串：取文件里 params.expression 原样传入，绝不手工改写或转义。
"""
import argparse
import base64
import json
import os

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

DECODE_HELPER = (
    'function __b64d(b){'
    'var bin=atob(b);var arr=new Uint8Array(bin.length);'
    'for(var i=0;i<bin.length;i++)arr[i]=bin.charCodeAt(i);'
    'return new TextDecoder("utf-8").decode(arr);'
    '}'
)


def b64_utf8(obj_or_str):
    raw = obj_or_str.encode('utf-8') if isinstance(obj_or_str, str) else json.dumps(obj_or_str, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    return base64.b64encode(raw).decode('ascii')


def wrap_expr(inner_body):
    return '(function(){' + DECODE_HELPER + inner_body + '})()'


def write_call(path, expression):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    payload = {'method': 'Runtime.evaluate', 'params': {'expression': expression, 'returnByValue': True}}
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(payload, f, ensure_ascii=False)
    return {'path': path, 'chars': len(expression)}


def build_install_expr():
    with open(os.path.join(SKILL_DIR, 'scripts', 'page_batch_runner.js'), 'r', encoding='utf-8') as f:
        b64 = b64_utf8(f.read())
    return wrap_expr(
        'var b64="' + b64 + '";'
        'var ifrs=Array.from(document.querySelectorAll("iframe"));'
        'var fr=null;'
        'for(var i=0;i<ifrs.length;i++){'
        '  try{if(ifrs[i].contentWindow&&(ifrs[i].contentWindow.PersonalMarkingSingleton||(ifrs[i].contentDocument&&ifrs[i].contentDocument.querySelector("img.topic-img")))){fr=ifrs[i];break;}}catch(e){}'
        '}'
        'var targetWin=fr?fr.contentWindow:window;'
        'var targetDoc=fr?fr.contentDocument:document;'
        'if(!targetWin.__FIF_PG){'
        '  var s=targetDoc.createElement("script");s.textContent=__b64d(b64);'
        '  targetDoc.head.appendChild(s);s.remove();'
        '}'
        'var api=targetWin.__FIF_PG||window.top.__FIF_PG;'
        'return api?{ok:true,installed:true,env:api.checkEnv()}:{ok:false,installed:false,reason:"script did not expose __FIF_PG"};'
    )


def build_start_expr(items, overrides=None, online_keep=None):
    with open(os.path.join(SKILL_DIR, 'assets', 'default_templates.json'), 'r', encoding='utf-8') as f:
        tpls = json.load(f)
    p_b64 = b64_utf8({'items': items, 'overrides': overrides or {}, 'onlineKeep': online_keep or []})
    t_b64 = b64_utf8(tpls)
    return wrap_expr(
        'var p=JSON.parse(__b64d("' + p_b64 + '"));'
        'var tpls=JSON.parse(__b64d("' + t_b64 + '"));'
        'var api=window.top.__FIF_PG||window.__FIF_PG;'
        'if(!api)return {started:false,reason:"not_installed"};'
        'return api.startBatch(p.items,{tpls:tpls,overrides:p.overrides,onlineKeep:p.onlineKeep});'
    )


def build_open_expr(rec_id):
    b64 = b64_utf8(str(rec_id))
    return wrap_expr(
        'var rid=__b64d("' + b64 + '");'
        'var api=window.top.__FIF_PG||window.__FIF_PG;'
        'if(!api)return {started:false,reason:"not_installed"};'
        'return api.openPaperBg(rid);'
    )


def build_snapshot_expr(rec_ids):
    b64 = b64_utf8(rec_ids)
    return wrap_expr(
        'var ids=JSON.parse(__b64d("' + b64 + '"));'
        'var api=window.top.__FIF_PG||window.__FIF_PG;'
        'if(!api)return {started:false,reason:"not_installed"};'
        'return api.startSnapshot(ids);'
    )


def build_snap_chunk_expr(start_idx, count):
    return wrap_expr(
        'var api=window.top.__FIF_PG||window.__FIF_PG;'
        'if(!api)return {items:{},nextStart:' + str(start_idx) + '};'
        'return api.getSnapRange(' + str(start_idx) + ',' + str(count) + ');'
    )


def static_exprs():
    return {
        'install': build_install_expr(),
        'check_env': wrap_expr('var api=window.top.__FIF_PG||window.__FIF_PG;return api?api.checkEnv():{notInstalled:true};'),
        'poll_progress': wrap_expr('var api=window.top.__FIF_PG||window.__FIF_PG;return api?api.getProgress():{hasJob:false,notInstalled:true};'),
        'fetch_results': wrap_expr('var api=window.top.__FIF_PG||window.__FIF_PG;return api?api.getResults():{hasJob:false,results:[]};'),
        'poll_snapshot': wrap_expr('var api=window.top.__FIF_PG||window.__FIF_PG;return api?api.getSnapProgress():{hasJob:false};'),
    }


def read_json(p, default=None):
    if not p:
        return default
    with open(p, 'r', encoding='utf-8') as f:
        return json.load(f)


def main():
    ap = argparse.ArgumentParser(description='生成 WorkBuddy 内置浏览器 Runtime.evaluate 指令 JSON')
    ap.add_argument('mode', choices=['static', 'start', 'open', 'snapshot', 'snap-chunk'])
    ap.add_argument('--out', required=True, help='输出 JSON 文件路径（static 模式下为输出目录）')
    ap.add_argument('--items', help='start 模式：pushItems 数组 JSON（或含 pushItems/items 字段的对象）')
    ap.add_argument('--overrides', help='start 模式：教师授权改分白名单 JSON')
    ap.add_argument('--online-keep', help='start 模式：线上人工定稿保护清单 JSON（字符串数组）')
    ap.add_argument('--recid', help='open 模式：要打开的 recId')
    ap.add_argument('--recids', help='snapshot 模式：recId 字符串数组 JSON 文件路径')
    ap.add_argument('--recids-csv', help='snapshot 模式：逗号分隔 recId 字符串')
    ap.add_argument('--start', type=int, default=0, help='snap-chunk 模式：起始下标（默认 0）')
    ap.add_argument('--count', type=int, default=10, help='snap-chunk 模式：每次取份数（默认 10）')
    args = ap.parse_args()

    if args.mode == 'static':
        os.makedirs(args.out, exist_ok=True)
        info = {k: write_call(os.path.join(args.out, k + '.json'), v) for k, v in static_exprs().items()}
        print(json.dumps(info, ensure_ascii=False))
    elif args.mode == 'start':
        items_raw = read_json(args.items, [])
        items = (items_raw.get('pushItems') or items_raw.get('items') or []) if isinstance(items_raw, dict) else items_raw
        expr = build_start_expr(items, read_json(args.overrides, {}), read_json(args.online_keep, []))
        print(json.dumps(write_call(args.out, expr), ensure_ascii=False))
    elif args.mode == 'open':
        if not args.recid:
            raise ValueError('open 模式必须指定 --recid')
        print(json.dumps(write_call(args.out, build_open_expr(args.recid)), ensure_ascii=False))
    elif args.mode == 'snapshot':
        ids = list(read_json(args.recids, []))
        if args.recids_csv:
            ids += [x.strip() for x in args.recids_csv.split(',') if x.strip()]
        print(json.dumps(write_call(args.out, build_snapshot_expr(ids)), ensure_ascii=False))
    elif args.mode == 'snap-chunk':
        print(json.dumps(write_call(args.out, build_snap_chunk_expr(args.start, args.count)), ensure_ascii=False))


if __name__ == '__main__':
    main()
