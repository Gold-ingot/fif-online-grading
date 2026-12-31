#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
cdp_grader.py — 跨平台（WorkBuddy / DeepSeek Harness / 任意能跑 Python 的终端 Agent）网上阅卷批处理驱动器

通过 Chrome DevTools Protocol 直接驱动本地阅卷专用浏览器，不依赖任何 Agent 自带的浏览器工具、不移动真实鼠标键盘。
所有等待与轮询都在 Python 进程里执行，不受最小化窗口或后台标签页降频影响。

子命令：
  ensure-browser : 启动/复用阅卷专用浏览器（带防后台降频参数和持久登录 profile）
  check          : 只读自检当前阅卷页面连接与批注状态
  open           : 打开指定 recId 试卷（--recid）
  snapshot       : 只读批量拉取服务端 loadMarked 保存为 JSON（--recids 或 --recids-file）
  push-batch     : 无人值守整批推送（含幂等跳过、线上定稿保护、授权改分白名单、逐条落盘日志）

自测：
  python -B cdp_grader.py --self-test
"""
import argparse
import http.server
import json
import math
import os
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cdp_client import CDPClient, ensure_browser, is_debug_port_alive, list_pages  # noqa: E402


def norm_txt(s):
    return str('' if s is None else s).replace('＞', '>').replace('＜', '<').strip()


def note_units(s):
    return sum(1.0 if ord(c) > 255 else 0.55 for c in str(s or ''))


def spot_val(s):
    return float(str(s).replace('+', '').strip() or 0)


def read_json_file(path, default=None):
    if not path or not os.path.exists(path):
        return default
    with open(path, 'r', encoding='utf-8') as f:
        return json.load(f)


class GraderBridge:
    def __init__(self, port=9222, url_match='fiftest', timeout=40):
        self.port = port
        self.url_match = url_match
        self.timeout = timeout
        self.page = None
        self.page_id = None
        self._connect_page()

    def _connect_page(self, force_new=False):
        pages = list_pages(self.port)
        if not pages:
            raise RuntimeError(f'调试端口 {self.port} 上没有可用页面目标')
        chosen = None
        if self.url_match:
            for p in pages:
                if self.url_match in (p.get('url') or ''):
                    chosen = p
                    break
        if chosen is None:
            for p in pages:
                if 'fiftest' in (p.get('url') or ''):
                    chosen = p
                    break
        if chosen is None:
            chosen = pages[0]
        if force_new or self.page is None or self.page_id != chosen['id']:
            if self.page is not None:
                self.page.close()
            self.page = CDPClient(chosen['webSocketDebuggerUrl'], timeout=self.timeout)
            self.page_id = chosen['id']
            self.page.call('Page.enable')
            self.page.call('Runtime.enable')
        return self.page

    def eval_top(self, code, timeout=None):
        tmo = timeout or self.timeout
        try:
            res = self.page.call('Runtime.evaluate', {
                'expression': code,
                'returnByValue': True,
                'awaitPromise': True
            }, timeout=tmo)
        except Exception:
            self._connect_page(force_new=True)
            res = self.page.call('Runtime.evaluate', {
                'expression': code,
                'returnByValue': True,
                'awaitPromise': True
            }, timeout=tmo)
        if res.get('exceptionDetails'):
            raise RuntimeError('页面顶层脚本异常: ' + json.dumps(res['exceptionDetails'], ensure_ascii=False)[:400])
        r = res.get('result', {})
        if r.get('subtype') == 'error':
            raise RuntimeError('页面返回错误: ' + str(r.get('description')))
        return r.get('value')

    def mw_run(self, fn_body, args=None, timeout=28):
        """在阅卷 iframe 主世界执行函数，所有超时与轮询计时均用 Python 侧时钟（不受后台节流影响）"""
        args = args or []
        tmo = timeout or self.timeout
        attr = 'data-cdp-resp-' + ''.join(ch for ch in hex(int(time.time() * 1e6)) if ch.isalnum())[-8:] + str(int(time.time() * 1000) % 1000)
        src = fn_body if isinstance(fn_body, str) else fn_body
        args_json = json.dumps(args, ensure_ascii=False)
        s_text = (
            '(function(){ try { var __args = ' + args_json + ';'
            'var __out = (async function(){ var __f = ' + src + '; return await __f.apply(null, __args); })();'
            'Promise.resolve(__out).then(function(r){ document.documentElement.setAttribute(' + json.dumps(attr) + ', JSON.stringify({ok:true, val:(r===undefined?null:r)})); })'
            '.catch(function(e){ document.documentElement.setAttribute(' + json.dumps(attr) + ', JSON.stringify({ok:false, err:String(e && e.stack || e)})); });'
            '} catch(e) { document.documentElement.setAttribute(' + json.dumps(attr) + ', JSON.stringify({ok:false, err:String(e && e.stack || e)})); } })();'
        )
        inject_code = (
            '(function(){'
            'var ifrs = Array.from(document.querySelectorAll("iframe"));'
            'var fr = null;'
            'for (var i=0;i<ifrs.length;i++) {'
            '  try { if (ifrs[i].contentWindow && (ifrs[i].contentWindow.PersonalMarkingSingleton || (ifrs[i].contentDocument && ifrs[i].contentDocument.querySelector("img.topic-img")))) { fr = ifrs[i]; break; } } catch(e){}'
            '}'
            'var targetDoc = fr ? fr.contentDocument : document;'
            'var s = targetDoc.createElement("script");'
            's.textContent = ' + json.dumps(s_text) + ';'
            'targetDoc.head.appendChild(s); s.remove();'
            'return fr ? (fr.id || "iframe") : "top";'
            '})()'
        )
        target_label = self.eval_top(inject_code)
        deadline = time.time() + tmo
        poll_code = (
            '(function(){'
            'var topV = document.documentElement.getAttribute(' + json.dumps(attr) + ');'
            'if (topV !== null) { document.documentElement.removeAttribute(' + json.dumps(attr) + '); return topV; }'
            'var ifrs = Array.from(document.querySelectorAll("iframe"));'
            'for (var i=0;i<ifrs.length;i++) {'
            '  try { var v = ifrs[i].contentDocument.documentElement.getAttribute(' + json.dumps(attr) + '); if (v !== null) { ifrs[i].contentDocument.documentElement.removeAttribute(' + json.dumps(attr) + '); return v; } } catch(e){}'
            '}'
            'return null;'
            '})()'
        )
        while time.time() < deadline:
            raw = self.eval_top(poll_code)
            if raw is not None:
                parsed = json.loads(raw)
                if parsed.get('ok'):
                    return parsed.get('val')
                raise RuntimeError(f'iframe 内执行异常(target={target_label}): {parsed.get("err")}')
            time.sleep(0.18)  # Python 侧睡眠，不用页面定时器
        raise TimeoutError(f'mw_run 超时({tmo}s, target={target_label})')

    def check_env(self):
        return self.mw_run('''function(){
          var pms = (typeof PersonalMarkingSingleton !== 'undefined') ? PersonalMarkingSingleton : null;
          var ti = pms && pms.topicInfo;
          var im = Array.from(document.querySelectorAll('img.topic-img')).filter(function(i){ return i.getBoundingClientRect().width > 200; })[0];
          var ts = document.querySelector('input[name="topicTxt"]');
          return {
            hasPMS: !!pms,
            hasCommonUtil: typeof CommonUtil !== 'undefined',
            recId: ti && ti.item ? ti.item.id : null,
            W: im ? im.naturalWidth : 0, H: im ? im.naturalHeight : 0,
            topicScore: ts ? ts.value : null,
            hasSaveBtn: !!document.querySelector('#bnt_save'),
            annCount: document.querySelectorAll('[name="annotation"]').length
          };
        }''', [], 20)

    def load_marked(self, rec_id, timeout=22):
        r = self.mw_run('''function(rid){
          return new Promise(function(resolve, reject){
            try {
              var pms = window.PersonalMarkingSingleton || {};
              var mpid = pms.markingPaperId || (window.CommonUtil && CommonUtil.loadMarkingData && CommonUtil.loadMarkingData.markingPaperId);
              var base = (typeof window.basePath !== 'undefined') ? window.basePath : '/marking';
              var url = base.replace(/\\/$/, '') + '/marking/personal/loadMarked/';
              Request.sendPostRequest(url, { markingPaperId: mpid, id: rid, isArbitration: (typeof window.isArbitration !== 'undefined' ? window.isArbitration : false) }, function(res){
                try { resolve(typeof res === 'string' ? JSON.parse(res) : res); } catch(e) { reject(e); }
              });
            } catch(e) { reject(e); }
          });
        }''', [rec_id], timeout)
        return r

    def open_paper(self, rec_id, timeout=22):
        # 只发起打开动作（页面内不用 setInterval 计时），由 Python 轮询状态
        self.mw_run('''function(rid){
          PersonalMarkingSingleton.canSave = true;
          CommonUtil.isRemark = true; CommonUtil.currentRemarkId = rid;
          CommonUtil.isContinueRemark = true; CommonUtil.isRepulseMarking = false;
          CommonUtil.RemarkingBack(PersonalMarkingSingleton.markingPaperId, rid, null);
          return true;
        }''', [rec_id], 20)
        t0 = time.time()
        last = None
        while time.time() - t0 < timeout:
            last = self.mw_run('''function(rid){
              var ti = PersonalMarkingSingleton.topicInfo;
              var idNow = ti && ti.item ? ti.item.id : null;
              var im = Array.from(document.querySelectorAll('img.topic-img')).filter(function(i){ return i.getBoundingClientRect().width > 200; })[0];
              return { idNow: idNow, ok: (idNow === rid && im && im.complete && im.naturalWidth > 0), W: im ? im.naturalWidth : 0, H: im ? im.naturalHeight : 0 };
            }''', [rec_id], 10)
            if last and last.get('ok'):
                time.sleep(0.45)  # Python 侧静置等待回显稳定
                return last
            time.sleep(0.3)
        raise RuntimeError(f'open_paper 未在 {timeout}s 内加载目标卷 {rec_id}: {last}')

    def parse_mc(self, mc_raw, W, H):
        arr = json.loads(mc_raw or '[]') if isinstance(mc_raw, str) else (mc_raw or [])
        return [{
            't': m.get('type'),
            'c': m.get('content') if m.get('content') is not None else '',
            'x': float(m.get('x') or 0) * W / 100.0,
            'y': float(m.get('y') or 0) * H / 100.0,
            'w': float(m.get('w') or 0) * W / 100.0,
            'h': float(m.get('h') or 0) * H / 100.0,
        } for m in arr]

    def push_build_only(self, item, tpls):
        plan = item.get('plan') or []
        max_u = item.get('maxNoteUnits') or 17
        for i, g in enumerate(plan):
            t = g.get('type')
            if t not in ('rightfd', 'halffd', 'wrongfd'):
                raise ValueError(f'plan[{i}] 非法 type={t}')
            if t == 'wrongfd' and g.get('spot'):
                raise ValueError(f'plan[{i}] wrongfd 不应配 spot 分值: {g["spot"]}')
            if t in ('rightfd', 'halffd') and not g.get('spot'):
                raise ValueError(f'plan[{i}] 得分图标必须配实得分值 spot')
            if g.get('note') and not g.get('notePos'):
                raise ValueError(f'plan[{i}] 有 note 但缺 notePos')
            if g.get('note') and note_units(g['note']) > max_u:
                raise ValueError(f'plan[{i}] 短评超长: {g["note"]}')

        op = self.open_paper(item['recId'], item.get('openTimeoutMs', 22000) / 1000.0)
        pre = self.mw_run('''function(arg){
          var curTi = PersonalMarkingSingleton.topicInfo;
          var curId = curTi && curTi.item ? curTi.item.id : null;
          if (curId !== arg.recId) return { fatal: '构建前当前卷不匹配: ' + curId };
          var im = Array.from(document.querySelectorAll('img.topic-img')).filter(function(i){ return i.getBoundingClientRect().width > 200; })[0];
          if (!im) return { fatal: '无可见 img.topic-img' };
          var p = im.parentElement;
          var W = arg.itemW || im.naturalWidth, H = arg.itemH || im.naturalHeight;
          var tScoreEl = document.querySelector('input[name="topicTxt"]');
          var beforeTopicScore = tScoreEl ? tScoreEl.value : null;
          Array.from(p.querySelectorAll('[name="annotation"]')).forEach(function(el){ el.remove(); });
          function setPos(el, xPx, yPx) {
            el.style.left = (xPx / W * 100).toFixed(3) + '%';
            el.style.top = (yPx / H * 100).toFixed(3) + '%';
          }
          arg.plan.forEach(function(g){
            var wrap = document.createElement('div'); wrap.innerHTML = arg.tpls[g.type];
            var el = wrap.firstElementChild;
            el.removeAttribute('id');
            el.setAttribute('annotationtype', g.type); el.setAttribute('name', 'annotation');
            el.className = 'marked ' + g.type + ' ui-draggable';
            el.style.width = '5.29%'; el.style.height = ((43.5 / H) * 100).toFixed(3) + '%';
            setPos(el, g.x, g.y); p.appendChild(el);
            if (g.spot) {
              var sw = document.createElement('div'); sw.innerHTML = arg.tpls.spotMark;
              var sel = sw.firstElementChild;
              sel.removeAttribute('id'); sel.setAttribute('annotationtype', 'spotMark'); sel.setAttribute('name', 'annotation');
              sel.className = 'plus_mark'; sel.style.width = ''; sel.style.height = '';
              var span = sel.querySelector('span'); if (span) span.textContent = g.spot;
              var off = (String(g.spot).length > 2 ? 52 : 48);
              setPos(sel, g.x + off, g.y - 5); p.appendChild(sel);
            }
            if (g.note) {
              var ew = document.createElement('div'); ew.innerHTML = arg.tpls.edit;
              var eel = ew.firstElementChild;
              eel.removeAttribute('id'); eel.setAttribute('annotationtype', 'edit'); eel.setAttribute('name', 'annotation');
              eel.className = 'txt_input_box'; eel.style.width = ''; eel.style.height = '8.6%';
              eel.removeAttribute('data-width'); eel.setAttribute('data-height', '8.60');
              var inp = eel.querySelector('input[name="annotationTxt"]');
              inp.value = g.note; inp.setAttribute('value', g.note);
              setPos(eel, g.notePos[0], g.notePos[1]); p.appendChild(eel);
            }
          });
          var serParsed = JSON.parse(CommonUtil.saveTopicMark().markSaveJosn);
          var overflow = Array.from(p.querySelectorAll('input[name="annotationTxt"]')).filter(function(inp){ return inp.scrollWidth > inp.clientWidth + 1; }).map(function(inp){ return inp.value; });
          return { beforeTopicScore: beforeTopicScore, ser: serParsed.map(function(m){ return { t: m.type, c: m.content, x: Number(m.x), y: Number(m.y), w: Number(m.w) }; }), overflow: overflow };
        }''', [{'recId': item['recId'], 'plan': plan, 'tpls': tpls, 'itemW': item.get('W') or 0, 'itemH': item.get('H') or 0}], 30)

        if pre.get('fatal'):
            raise RuntimeError(pre['fatal'])
        W = int(item.get('W') or op['W'])
        H = int(item.get('H') or op['H'])
        sm_sum, spots, counts = 0.0, [], {}
        for a in pre['ser']:
            counts[a['t']] = counts.get(a['t'], 0) + 1
            if a['t'] == 'spotMark':
                spots.append(str(a['c']).strip())
                try:
                    sm_sum += spot_val(a['c'])
                except Exception:
                    pass
        notes = [{'txt': p['note'], 'x': p['notePos'][0], 'y': p['notePos'][1]} for p in plan if p.get('note')]
        icons = [{'t': p['type'], 'x': p['x'], 'y': p['y']} for p in plan]
        pre_problems = []
        score_target = float(item['score'])
        if abs(sm_sum - score_target) > 1e-6:
            pre_problems.append(f'序列化 spotSum({sm_sum}) != 目标分({score_target})')
        if counts.get('edit', 0) != len(notes):
            pre_problems.append(f'短评节点数({counts.get("edit", 0)}) != 方案短评数({len(notes)})')
        for ov in pre['overflow']:
            pre_problems.append('短评溢出截断: ' + str(ov))
        for n in notes:
            found = any(
                s['t'] == 'edit' and norm_txt(s['c']) == norm_txt(n['txt']) and math.hypot(s['x'] * W / 100 - n['x'], s['y'] * H / 100 - n['y']) < 4
                for s in pre['ser']
            )
            if not found:
                pre_problems.append('序列化短评坐标不匹配: ' + str(n['txt']))

        return {
            'W': W, 'H': H, 'preScore': pre['beforeTopicScore'], 'smSum': sm_sum, 'spots': spots, 'counts': counts,
            'expect': {'score': score_target, 'spotSum': score_target, 'spots': spots, 'counts': counts, 'notes': notes, 'icons': icons},
            'overflow': pre['overflow'], 'preProblems': pre_problems
        }

    def save_verify(self, rec_id, expect, W, H):
        cur_id = self.mw_run('function(){ return PersonalMarkingSingleton.topicInfo && PersonalMarkingSingleton.topicInfo.item ? PersonalMarkingSingleton.topicInfo.item.id : null; }')
        if cur_id != rec_id:
            raise RuntimeError(f'保存前当前卷 ID 不匹配: {cur_id} != {rec_id}')

        self.mw_run('''function(rid){
          PersonalMarkingSingleton.canSave = true;
          CommonUtil.isRemark = true; CommonUtil.currentRemarkId = rid;
          CommonUtil.isContinueRemark = true; CommonUtil.isRepulseMarking = false;
          document.querySelector('#bnt_save').click();
          return 1;
        }''', [rec_id], 15)

        # 弹窗轮询在 Python 侧 sleep，不受浏览器后台节流影响
        dialogs = []
        for k in range(8):
            time.sleep(0.75)
            d = self.mw_run('''function(){
              var layers = Array.from(document.querySelectorAll('.layui-layer')).filter(function(x){ return x.offsetParent !== null || x.style.display !== 'none'; });
              var out = [];
              layers.forEach(function(ly){
                var content = ly.querySelector('.layui-layer-content');
                var msg = content ? content.textContent.trim() : ly.textContent.trim().slice(0, 120);
                var btns = Array.from(ly.querySelectorAll('.layui-layer-btn a, button')).filter(function(x){ return x.style.display !== 'none'; });
                var clicked = [];
                btns.forEach(function(b){ var t = (b.textContent || '').trim(); if (t === '继续重阅') { b.click(); clicked.push(t); } });
                out.push({ msg: msg, clicked: clicked, btns: btns.map(function(b){ return (b.textContent || '').trim(); }) });
              });
              return out;
            }''', [], 15)
            for item_d in (d or []):
                if item_d not in dialogs:
                    dialogs.append(item_d)
            if k >= 3 and not d:
                break

        time.sleep(1.2)
        srv = self.load_marked(rec_id)
        ti = (srv or {}).get('topicInfo') or {}
        trace_score = (ti.get('trace') or {}).get('totalScore')
        trace_total = float(trace_score) if trace_score not in (None, '') else float('nan')
        role_scores = [{'role': s.get('role'), 'score': float(s.get('score'))} for s in (ti.get('markingScores') or []) if s.get('score') is not None]
        role_sum = sum(s['score'] for s in role_scores)
        mc = self.parse_mc((ti.get('trace') or {}).get('markContent') or '[]', W, H)

        counts, sm_sum, spots_srv = {}, 0.0, []
        for m in mc:
            counts[m['t']] = counts.get(m['t'], 0) + 1
            if m['t'] == 'spotMark':
                spots_srv.append(str(m['c']).strip())
                sm_sum += spot_val(m['c'])

        problems = []
        cmp_score = role_sum if math.isnan(trace_total) else trace_total
        exp_score = float(expect['score'])
        if abs(cmp_score - exp_score) > 1e-6:
            problems.append(f'服务端总分({cmp_score}) != 预期({exp_score})')
        if abs(role_sum - exp_score) > 1e-6:
            problems.append(f'markingScores合计({role_sum}) != 预期({exp_score})')
        if abs(sm_sum - expect['spotSum']) > 1e-6:
            problems.append(f"spotSum({sm_sum}) != 预期({expect['spotSum']})")
        if sorted(spots_srv) != sorted(expect['spots']):
            problems.append(f'spots 不一致: 线上={spots_srv} 方案={expect["spots"]}')
        for t in ('rightfd', 'halffd', 'wrongfd', 'spotMark', 'edit'):
            if (counts.get(t) or 0) != (expect['counts'].get(t) or 0):
                problems.append(f"图标数 {t}: 线上={counts.get(t, 0)} 方案={expect['counts'].get(t, 0)}")

        edits = [m for m in mc if m['t'] == 'edit']
        used_e = set()
        for n in expect['notes']:
            best_i, best_d = -1, 1e9
            for i, ed in enumerate(edits):
                if i in used_e or norm_txt(ed['c']) != norm_txt(n['txt']):
                    continue
                dd = math.hypot(ed['x'] - n['x'], ed['y'] - n['y'])
                if dd < best_d:
                    best_d, best_i = dd, i
            if best_i < 0:
                problems.append('缺短评: ' + str(n['txt']))
            else:
                used_e.add(best_i)
                if best_d > 10:
                    problems.append(f"短评位置偏差 {best_d:.1f}px: {n['txt']}")

        used_i = set()
        for ic in expect.get('icons', []):
            pool = [m for m in mc if m['t'] == ic['t']]
            best_key, best_d = None, 1e9
            for m in pool:
                key = (m['t'], round(m['x'], 1), round(m['y'], 1))
                if key in used_i:
                    continue
                dd = math.hypot(m['x'] - ic['x'], m['y'] - ic['y'])
                if dd < best_d:
                    best_d, best_key = dd, key
            if best_key is None or best_d > 12:
                problems.append(f"图标位置偏差过大: {ic['t']} d={best_d if best_key else 'missing'}")
            else:
                used_i.add(best_key)

        return {'ok': not problems, 'problems': problems, 'totalScore': cmp_score, 'smSum': sm_sum, 'dialogs': dialogs[-4:]}

    def push_one(self, item, tpls, allow_score_change=False, force_set_score=False):
        b = self.push_build_only(item, tpls)
        if b['preProblems']:
            return {'recId': item['recId'], 'uc': item.get('uc'), 'ok': False, 'stage': 'pre-save-build-check', 'problems': b['preProblems']}

        try:
            pre_num = float(b['preScore'])
            score_changed = abs(pre_num - float(item['score'])) > 1e-6
        except Exception:
            score_changed = True

        if score_changed and not allow_score_change:
            return {
                'recId': item['recId'], 'uc': item.get('uc'), 'ok': False,
                'stage': 'blocked-unauthorized-score-change', 'preScore': b['preScore'], 'targetScore': item['score'],
                'problems': ['目标分与当前页分数不同且未获授权（allow_score_change=False），已拦截未保存']
            }

        if score_changed or force_set_score:
            self.mw_run('''function(arg){
              var curTi = PersonalMarkingSingleton.topicInfo;
              if (!curTi || !curTi.item || curTi.item.id !== arg.recId) throw new Error('改分前当前卷已切换');
              var ts = document.querySelector('input[name="topicTxt"]');
              if (!ts) throw new Error('找不到分数框 input[name=topicTxt]');
              ts.value = arg.scoreStr; ts.setAttribute('value', arg.scoreStr);
              return ts.value;
            }''', [{'recId': item['recId'], 'scoreStr': str(item['score'])}], 15)
            chk = self.mw_run('''function(){
              return Array.from(document.querySelectorAll('[name="annotation"]')).filter(function(e){ return e.getAttribute('annotationtype')==='spotMark'; }).map(function(e){ return (e.textContent||'').trim(); });
            }''')
            if len(chk) != len(b['spots']):
                return {'recId': item['recId'], 'ok': False, 'stage': 'spotMark-cleared-after-score-set', 'problems': [f'改分后 spotMark 数量异常 {len(chk)} != {len(b["spots"])}']}

        sv = self.save_verify(item['recId'], b['expect'], b['W'], b['H'])
        sv.update({'recId': item['recId'], 'uc': item.get('uc'), 'name': item.get('name'), 'scoreChanged': score_changed})
        return sv

    def capture_screenshot(self, out_path):
        import base64
        self.page.call('Page.bringToFront')
        res = self.page.call('Page.captureScreenshot', {'format': 'png'}, timeout=30)
        data = base64.b64decode(res.get('data') or '')
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        with open(out_path, 'wb') as f:
            f.write(data)
        return out_path

    def close(self):
        if self.page:
            self.page.close()


def normalize_overrides(raw):
    """把 score_overrides.json 的多种 key 形式（recId / q_uc / uc）和数值或 {score: x} 统一解析成校验表"""
    out = {}
    if isinstance(raw, dict):
        for k, v in raw.items():
            if isinstance(v, dict):
                sc = v.get('score')
            else:
                sc = v
            if sc is not None:
                out[str(k)] = float(sc)
    return out


def match_override(item, ov_map):
    q, uc, rec_id = item.get('q'), item.get('uc'), item.get('recId')
    cands = [rec_id, f"{q}_{uc}" if q is not None and uc else None, str(uc) if uc is not None else None, item.get('key')]
    for c in cands:
        if c and str(c) in ov_map:
            return ov_map[str(c)]
    return None


def match_in_list(item, lst):
    s = {str(x) for x in (lst or [])}
    for c in [item.get('recId'), item.get('key'), f"{item.get('q')}_{item.get('uc')}", str(item.get('uc') or '')]:
        if c and str(c) in s:
            return True
    return False


def already_done_on_server(br, item):
    """幂等判断：服务端分数、spotSum 与图标数量/短评数量均已等于目标时才跳过"""
    try:
        srv = br.load_marked(item['recId'])
        ti = (srv or {}).get('topicInfo') or {}
        ts = (ti.get('trace') or {}).get('totalScore')
        if ts is None or abs(float(ts) - float(item['score'])) > 1e-6:
            return False
        plan = item.get('plan') or []
        W, H = item.get('W') or 942, item.get('H') or 367
        mc = br.parse_mc((ti.get('trace') or {}).get('markContent') or '[]', W, H)
        cnt = {}
        sm_sum = 0.0
        for m in mc:
            cnt[m['t']] = cnt.get(m['t'], 0) + 1
            if m['t'] == 'spotMark':
                sm_sum += spot_val(m['c'])
        if abs(sm_sum - float(item['score'])) > 1e-6:
            return False
        exp_cnt = {}
        for p in plan:
            exp_cnt[p['type']] = exp_cnt.get(p['type'], 0) + 1
            if p.get('spot'):
                exp_cnt['spotMark'] = exp_cnt.get('spotMark', 0) + 1
            if p.get('note'):
                exp_cnt['edit'] = exp_cnt.get('edit', 0) + 1
        for t in set(list(cnt.keys()) + list(exp_cnt.keys())):
            if cnt.get(t, 0) != exp_cnt.get(t, 0):
                return False
        return True
    except Exception:
        return False


def run_push_batch(br, items, tpls, log_path, overrides=None, online_keep=None):
    ov_map = normalize_overrides(overrides)
    online_keep = online_keep or []
    summary = {'total': len(items), 'ok': 0, 'skippedAlready': 0, 'skippedKeep': 0, 'failed': 0, 'failures': []}

    os.makedirs(os.path.dirname(os.path.abspath(log_path)), exist_ok=True)
    with open(log_path, 'a', encoding='utf-8') as log_f:
        def write_log(rec):
            log_f.write(json.dumps(rec, ensure_ascii=False) + '\n')
            log_f.flush()
            try:
                os.fsync(log_f.fileno())
            except OSError:
                pass

        for i, it in enumerate(items):
            key = it.get('key') or f"{it.get('q')}_{it.get('uc')}"
            if match_in_list(it, online_keep):
                rec = {'idx': i, 'key': key, 'recId': it.get('recId'), 'ok': True, 'skippedKeep': True}
                write_log(rec)
                summary['skippedKeep'] += 1
                summary['ok'] += 1
                print(f'[{i + 1}/{len(items)}] {key} 跳过线上定稿保护卷', flush=True)
                continue

            if already_done_on_server(br, it):
                rec = {'idx': i, 'key': key, 'recId': it.get('recId'), 'ok': True, 'skippedAlready': True}
                write_log(rec)
                summary['skippedAlready'] += 1
                summary['ok'] += 1
                print(f'[{i + 1}/{len(items)}] {key} 服务端已是目标状态，幂等跳过', flush=True)
                continue

            ov_score = match_override(it, ov_map)
            allow_sc = ov_score is not None
            if allow_sc and abs(ov_score - float(it['score'])) > 1e-6:
                rec = {
                    'idx': i, 'key': key, 'recId': it.get('recId'), 'ok': False, 'stage': 'override-mismatch',
                    'problems': [f'白名单批准分({ov_score})与方案目标分({it["score"]})不一致，已拦截']
                }
                write_log(rec)
                summary['failed'] += 1
                summary['failures'].append(rec)
                print(f'[{i + 1}/{len(items)}] {key} 拦截：白名单分与方案分不一致', flush=True)
                continue

            res = None
            for attempt in (1, 2):
                try:
                    res = br.push_one(it, tpls, allow_score_change=allow_sc)
                    if res.get('ok'):
                        break
                    # 若是明确业务拦截（如未授权改分）则不重试
                    if res.get('stage') in ('blocked-unauthorized-score-change', 'pre-save-build-check', 'override-mismatch'):
                        break
                except Exception as e:
                    res = {'recId': it.get('recId'), 'uc': it.get('uc'), 'ok': False, 'stage': 'exception', 'problems': [str(e)]}
                # 重试前再做幂等检查：可能上次超时其实已落库
                if already_done_on_server(br, it):
                    res = {'recId': it.get('recId'), 'uc': it.get('uc'), 'ok': True, 'recoveredAfterTimeout': True}
                    break
                if attempt == 1:
                    time.sleep(3.0)

            rec_out = dict(res or {'ok': False, 'problems': ['未知结果']})
            rec_out.update({'idx': i, 'key': key})
            write_log(rec_out)
            if rec_out.get('ok'):
                summary['ok'] += 1
            else:
                summary['failed'] += 1
                summary['failures'].append(rec_out)
            print(f"[{i + 1}/{len(items)}] {key} ok={rec_out.get('ok')} score={rec_out.get('totalScore', '')} problems={rec_out.get('problems')}", flush=True)

    with open(log_path + '.summary.json', 'w', encoding='utf-8') as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    return summary


# ============================ 离线自测（自带模拟阅卷 iframe，绝不访问真实网站） ============================

MOCK_IFRAME = r'''<!doctype html><html><head><meta charset="utf-8"><style>
.marked { position:absolute; display:block; }
</style></head><body>
<div id="wrap" style="position:relative;width:942px;height:367px;">
  <img class="topic-img" src="data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7" width="942" height="367" style="width:942px;height:367px;" />
</div>
<div id="ratingPlate"><input type="text" name="topicTxt" id="topicTxt" value="3.5" /></div>
<button id="bnt_save" type="button">保存</button>
<div id="layerHost"></div>
<script>
window.PAPERS = window.parent.PAPERS;
window.SERVER_DB = window.parent.SERVER_DB;
window.markingPaperId = 'mock-mpid';
window.basePath = '/mock';
var TPLS = window.parent.TPLS;
var currentPlan = window.parent.INIT_PLAN;
window.PersonalMarkingSingleton = {
  markingPaperId: 'mock-mpid', canSave: true,
  topicInfo: { item: { id: window.parent.CUR_REC_ID } }
};
function renderPaper(recId) {
  var p = document.querySelector('img.topic-img').parentElement;
  Array.from(p.querySelectorAll('[name="annotation"]')).forEach(function(e){ e.remove(); });
  var db = window.SERVER_DB[recId];
  document.getElementById('topicTxt').value = String(db.totalScore);
  (db.marks || []).forEach(function(m){ appendNodeFromRaw(p, m); });
  PersonalMarkingSingleton.topicInfo = { item: { id: recId } };
}
function appendNodeFromRaw(p, m) {
  var wrap = document.createElement('div');
  wrap.innerHTML = TPLS[m.type];
  var el = wrap.firstElementChild;
  el.style.left = m.x + '%'; el.style.top = m.y + '%';
  el.style.width = (m.w || '') + '%'; el.style.height = (m.h || '') + '%';
  if (m.type === 'edit') {
    var inp = el.querySelector('input[name="annotationTxt"]');
    inp.value = m.content || ''; inp.setAttribute('value', m.content || '');
  } else if (m.type === 'spotMark') {
    var sp = el.querySelector('span'); if (sp) sp.textContent = m.content || '';
  }
  p.appendChild(el);
}
// 复刻平台陷阱：分数框触发 keyup/change 会清空 spotMark 节点！
var ts = document.getElementById('topicTxt');
ts.addEventListener('keyup', function(){ document.querySelectorAll('[annotationtype="spotMark"]').forEach(function(e){ e.remove(); }); });
ts.addEventListener('change', function(){ document.querySelectorAll('[annotationtype="spotMark"]').forEach(function(e){ e.remove(); }); });

window.CommonUtil = {
  loadMarkingData: { markingPaperId: 'mock-mpid' },
  isRemark: true, isContinueRemark: true, isRepulseMarking: false,
  RemarkingBack: function(mpid, rid) {
    setTimeout(function(){ renderPaper(rid); }, 120);
  },
  saveTopicMark: function() {
    var out = [];
    document.querySelectorAll('#wrap [name="annotation"]').forEach(function(el){
      var t = el.getAttribute('annotationtype');
      var x = parseFloat(el.style.left || '0'), y = parseFloat(el.style.top || '0');
      var w = parseFloat(el.style.width || (t === 'edit' ? '22.75' : '5.29'));
      var h = parseFloat(el.style.height || '8.6');
      var c = '';
      if (t === 'edit') { var inp = el.querySelector('input[name="annotationTxt"]'); c = inp ? inp.value : ''; }
      if (t === 'spotMark') { var sp = el.querySelector('span'); c = sp ? sp.textContent : ''; }
      out.push({ type: t, content: c, x: x, y: y, w: w, h: h });
    });
    window.__lastSaved = out;
    return { markSaveJosn: JSON.stringify(out) };
  }
};
window.Request = {
  sendPostRequest: function(url, params, cb) {
    setTimeout(function(){
      var db = window.SERVER_DB[params.id];
      cb({ topicInfo: { trace: { totalScore: db ? db.totalScore : 0, markContent: JSON.stringify(db ? db.marks : []) }, markingScores: [{ role: 'marking1', score: db ? db.totalScore : 0 }] } });
    }, 80);
  }
};
document.getElementById('bnt_save').addEventListener('click', function(){
  // 模拟平台弹出“是否继续重阅？”对话框：只有点“继续重阅”才真正写入数据库
  var host = document.getElementById('layerHost');
  var ly = document.createElement('div');
  ly.className = 'layui-layer'; ly.style.position = 'fixed'; ly.style.left = '100px'; ly.style.top = '100px';
  ly.style.zIndex = 9999; ly.style.background = '#fff'; ly.style.border = '1px solid #333';
  ly.innerHTML = '<div class="layui-layer-content">是否继续重阅？</div><div class="layui-layer-btn"><a class="b-continue">继续重阅</a></div>';
  host.appendChild(ly);
  ly.querySelector('.b-continue').addEventListener('click', function(){
    CommonUtil.saveTopicMark();
    var rid = PersonalMarkingSingleton.topicInfo.item.id;
    var score = parseFloat(document.getElementById('topicTxt').value);
    window.SERVER_DB[rid] = { totalScore: score, marks: JSON.parse(JSON.stringify(window.__lastSaved || [])) };
    ly.remove();
  });
});
renderPaper(window.parent.CUR_REC_ID);
</script></body></html>
'''

MOCK_TOP = r'''<!doctype html><html><head><meta charset="utf-8"><title>mock-grading</title></head>
<body style="margin:0"><iframe id="myIframe" src="/mock_iframe.html" style="width:1200px;height:700px;"></iframe>
<script>
window.PAPERS = {};
window.SERVER_DB = __DB__;
window.INIT_PLAN = [];
window.CUR_REC_ID = '__FIRST__';
window.TPLS = __TPLS__;
</script></body></html>
'''


def run_self_test():
    tpls = read_json_file(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'assets', 'default_templates.json'))
    plan1 = [
        {'type': 'rightfd', 'spot': '+2', 'note': '概念定义准确', 'x': 500, 'y': 30, 'notePos': [610, 30]},
        {'type': 'halffd', 'spot': '+1.5', 'note': '要点答对，缺条件', 'x': 300, 'y': 180, 'notePos': [420, 180]},
    ]
    plan2 = [
        {'type': 'rightfd', 'spot': '+1', 'note': '公式代入正确', 'x': 200, 'y': 40, 'notePos': [320, 40]},
        {'type': 'halffd', 'spot': '+1', 'note': '关键字写错减半', 'x': 420, 'y': 140, 'notePos': [540, 140]},
        {'type': 'wrongfd', 'spot': '', 'note': '因果逻辑写反', 'x': 200, 'y': 250, 'notePos': [320, 250]},
    ]
    plan25 = [
        {'type': 'rightfd', 'spot': '+1', 'note': '公式代入正确', 'x': 200, 'y': 40, 'notePos': [320, 40]},
        {'type': 'halffd', 'spot': '+1.5', 'note': '关键字写错减半', 'x': 420, 'y': 140, 'notePos': [540, 140]},
        {'type': 'wrongfd', 'spot': '', 'note': '因果逻辑写反', 'x': 200, 'y': 250, 'notePos': [320, 250]},
    ]

    def mc_pct_from_plan(plan):
        # 预置初始服务端数据（位置与 plan 相同以便测试“保留/重建”幂等）
        out = []
        W, H = 942, 367
        for g in plan:
            out.append({'type': g['type'], 'content': '', 'x': round(g['x'] / W * 100, 3), 'y': round(g['y'] / H * 100, 3), 'w': 5.29, 'h': round(43.5 / H * 100, 3)})
            if g.get('spot'):
                off = 52 if len(g['spot']) > 2 else 48
                out.append({'type': 'spotMark', 'content': g['spot'], 'x': round((g['x'] + off) / W * 100, 3), 'y': round((g['y'] - 5) / H * 100, 3), 'w': 6, 'h': 12})
            if g.get('note'):
                out.append({'type': 'edit', 'content': g['note'], 'x': round(g['notePos'][0] / W * 100, 3), 'y': round(g['notePos'][1] / H * 100, 3), 'w': 22.75, 'h': 8.6})
        return out

    db = {
        'r001': {'totalScore': 3.5, 'marks': mc_pct_from_plan(plan1)},
        'r002': {'totalScore': 3.5, 'marks': mc_pct_from_plan([{'type': 'wrongfd', 'note': '错', 'x': 100, 'y': 50, 'notePos': [220, 50]}])},
        'r003': {'totalScore': 2.0, 'marks': []},
    }
    # r002 初始是一个完全不符的旧批注，分值也为 3.5 但结构不同，用于测非幂等重建

    with tempfile.TemporaryDirectory() as td:
        top_html = MOCK_TOP.replace('__DB__', json.dumps(db)).replace('__FIRST__', 'r001').replace('__TPLS__', json.dumps(tpls, ensure_ascii=False))
        open(os.path.join(td, 'mock_top.html'), 'w', encoding='utf-8').write(top_html)
        open(os.path.join(td, 'mock_iframe.html'), 'w', encoding='utf-8').write(MOCK_IFRAME)

        class QuietHandler(http.server.SimpleHTTPRequestHandler):
            def log_message(self, fmt, *a):
                pass
            def __init__(self, *a, **kw):
                super().__init__(*a, directory=td, **kw)

        httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 0), QuietHandler)
        http_port = httpd.server_address[1]
        threading.Thread(target=httpd.serve_forever, daemon=True).start()

        cdp_port = 19333
        prof = os.path.join(td, 'chrome_prof')
        binfo = ensure_browser(port=cdp_port, profile_dir=prof, url=f'http://127.0.0.1:{http_port}/mock_top.html', extra_flags=None, reuse=False)
        assert binfo.get('launched'), f'自测浏览器未启动: {binfo}'
        try:
            br = GraderBridge(port=cdp_port, url_match='mock_top', timeout=25)
            time.sleep(1.2)
            env = br.check_env()
            assert env['hasPMS'] and env['hasCommonUtil'], f'check_env 异常: {env}'
            print('SELF-TEST 1 check_env ok:', env['recId'], env['topicScore'])

            # 测试 2：分数不变推送（应自动点“继续重阅”并回读通过）
            item1 = {'key': '1_r001', 'uc': 'r001', 'recId': 'r001', 'W': 942, 'H': 367, 'score': 3.5, 'plan': plan1}
            r2 = br.push_one(item1, tpls)
            assert r2['ok'], f'分数不变推送失败: {r2}'
            print('SELF-TEST 2 unchanged-score push ok')

            # 测试 3：未授权改分必须被拦截，服务端仍是 3.5
            bad_item = {'key': '2_r001', 'uc': 'r001', 'recId': 'r001', 'W': 942, 'H': 367, 'score': 2.5, 'plan': plan25}
            r3 = br.push_one(bad_item, tpls, allow_score_change=False)
            assert not r3['ok'] and r3.get('stage') == 'blocked-unauthorized-score-change', f'未授权改分未拦截: {r3}'
            srv_r3 = br.load_marked('r001')
            assert float(srv_r3['topicInfo']['trace']['totalScore']) == 3.5, '未授权改分却改了服务端分数!'
            print('SELF-TEST 3 unauthorized score-change blocked ok')

            # 测试 4：授权改分两步法成功（分数框 keyup/change 陷阱存在下仍保住 spotMark）
            r4 = br.push_one(bad_item, tpls, allow_score_change=True)
            assert r4['ok'], f'授权改分失败（可能 spotMark 被清空）: {r4}'
            srv_r4 = br.load_marked('r001')
            assert float(srv_r4['topicInfo']['trace']['totalScore']) == 2.5
            print('SELF-TEST 4 authorized two-step score-change ok, score =', srv_r4['topicInfo']['trace']['totalScore'])

            # 测试 5：最小化浏览器窗口后继续批处理（CDP Browser.setWindowBounds windowState=minimized）
            pages = list_pages(cdp_port)
            cdp_browser = CDPClient(http_json_raw(cdp_port, '/json/version')['webSocketDebuggerUrl'], timeout=20)
            win_info = cdp_browser.call('Browser.getWindowForTarget', {'targetId': br.page_id})
            cdp_browser.call('Browser.setWindowBounds', {'windowId': win_info['windowId'], 'bounds': {'windowState': 'minimized'}})
            time.sleep(0.8)

            # 测试 6：批量 push-batch（r001 已经是 2.5 目标 → 幂等跳过；r003 需要授权改分 2.0 → 正常推）
            batch_items = [
                {'key': 'b_r001', 'q': 1, 'uc': 'r001', 'recId': 'r001', 'W': 942, 'H': 367, 'score': 2.5, 'plan': plan25},
                {'key': 'b_r003', 'q': 1, 'uc': 'r003', 'recId': 'r003', 'W': 942, 'H': 367, 'score': 2.0, 'plan': plan2},
            ]
            log_p = os.path.join(td, 'batch_log.jsonl')
            summary = run_push_batch(br, batch_items, tpls, log_p, overrides={'r003': 2.0}, online_keep=[])
            cdp_browser.close()
            assert summary['ok'] == 2 and summary['failed'] == 0 and summary['skippedAlready'] == 1, f'最小化批量测试失败: {summary}'
            lines = open(log_p, encoding='utf-8').read().strip().splitlines()
            assert len(lines) == 2
            print('SELF-TEST 5 & 6 minimized-window push-batch ok:', summary)
            br.close()
        finally:
            try:
                if binfo.get('pid'):
                    import subprocess as sp
                    sp.run(['taskkill', '/PID', str(binfo['pid']), '/T', '/F'], capture_output=True)
            except Exception:
                pass
            httpd.shutdown()

    print('ALL CDP SELF-TESTS PASSED (包含未授权改分拦截、两步改分防清空、最小化窗口批量不中断)')


def http_json_raw(port, path):
    import urllib.request
    with urllib.request.urlopen(f'http://127.0.0.1:{port}{path}', timeout=5) as r:
        return json.loads(r.read().decode('utf-8'))


def main():
    ap = argparse.ArgumentParser(description='跨平台 CDP 网上阅卷批处理驱动器')
    ap.add_argument('cmd', nargs='?', choices=['ensure-browser', 'check', 'open', 'snapshot', 'push-batch', 'screenshot'])
    ap.add_argument('--port', type=int, default=9222, help='浏览器远程调试端口（默认 9222）')
    ap.add_argument('--url', default='https://fif.nmu.edu.cn/static/fiftest/datacenter/index.html#/nestedPages', help='ensure-browser 打开的初始网址')
    ap.add_argument('--profile-dir', help='专用浏览器配置目录（用于保存阅卷登录态）')
    ap.add_argument('--prefer', default='chrome', choices=['chrome', 'edge'], help='优先启动的浏览器品牌')
    ap.add_argument('--match', default='fiftest', help='匹配阅卷标签页 URL 的子串')
    ap.add_argument('--recid', help='open 命令的目标 recId')
    ap.add_argument('--recids', help='逗号分隔的 recId 列表（snapshot 用）')
    ap.add_argument('--recids-file', help='recId 列表 JSON 文件路径（字符串数组）')
    ap.add_argument('--items', help='push-batch 待推送 item 数组 JSON 文件路径')
    ap.add_argument('--log', default='push_batch_log.jsonl', help='push-batch 逐条 JSONL 日志路径')
    ap.add_argument('--overrides', help='教师授权改分白名单 JSON 文件（score_overrides.json）')
    ap.add_argument('--online-keep', help='线上人工定稿保护清单 JSON 文件（key 数组）')
    ap.add_argument('--out', help='screenshot 输出 PNG 路径')
    ap.add_argument('--self-test', action='store_true')
    args = ap.parse_args()

    if args.self_test:
        run_self_test()
        return
    if not args.cmd:
        ap.error('请提供子命令或 --self-test')

    if args.cmd == 'ensure-browser':
        info = ensure_browser(port=args.port, profile_dir=args.profile_dir, url=args.url, prefer=args.prefer, reuse=True)
        print(json.dumps(info, ensure_ascii=False))
        return

    br = GraderBridge(port=args.port, url_match=args.match)
    try:
        if args.cmd == 'check':
            env = br.check_env()
            pages = [{'id': p['id'], 'url': p.get('url'), 'title': p.get('title')} for p in list_pages(args.port)]
            print(json.dumps({'ok': env.get('hasPMS') and env.get('hasSaveBtn'), 'env': env, 'pages': pages}, ensure_ascii=False, indent=2))
        elif args.cmd == 'open':
            if not args.recid:
                raise ValueError('open 命令需要 --recid')
            print(json.dumps(br.open_paper(args.recid), ensure_ascii=False))
        elif args.cmd == 'screenshot':
            if args.recid:
                br.open_paper(args.recid)
            outp = args.out or 'screenshot.png'
            print(json.dumps({'out': br.capture_screenshot(outp)}, ensure_ascii=False))
        elif args.cmd == 'snapshot':
            ids = []
            if args.recids:
                ids += [x.strip() for x in args.recids.split(',') if x.strip()]
            if args.recids_file:
                ids += read_json_file(args.recids_file, [])
            snap = {}
            for rid in ids:
                snap[rid] = br.load_marked(rid)
            out_p = args.log if args.log != 'push_batch_log.jsonl' else 'srv_snapshot.json'
            with open(out_p, 'w', encoding='utf-8') as f:
                json.dump(snap, f, ensure_ascii=False, indent=2)
            print(json.dumps({'count': len(snap), 'out': out_p}, ensure_ascii=False))
        elif args.cmd == 'push-batch':
            items = read_json_file(args.items, [])
            if isinstance(items, dict) and 'pushItems' in items:
                items = items['pushItems']
            elif isinstance(items, dict) and 'items' in items:
                items = items['items']
            tpls = read_json_file(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'assets', 'default_templates.json'), {})
            ov = read_json_file(args.overrides, {})
            keep = read_json_file(args.online_keep, [])
            summary = run_push_batch(br, items, tpls, args.log, overrides=ov, online_keep=keep)
            print('BATCH_SUMMARY: ' + json.dumps(summary, ensure_ascii=False))
            sys.exit(0 if summary['failed'] == 0 else 2)
    finally:
        br.close()


if __name__ == '__main__':
    main()
