// fif-online-grading 浏览器 REPL 桥（在 omni_device_use 的持久 REPL 中加载执行）
// 加载方式（在 omni_device_use code 中）：
//   globalThis.__PG_SKILL_DIR = '<skill目录绝对路径>';
//   eval(fsMod.readFileSync(globalThis.__PG_SKILL_DIR + '/scripts/bridge_repl.js', 'utf8'));
// 说明：本文件只通过 IIFE 修改 globalThis.pg，不在 REPL 外层声明任何 let/const/var。
(function () {
  globalThis.pg = globalThis.pg || {};
  var pg = globalThis.pg;
  pg.skillDir = globalThis.__PG_SKILL_DIR || pg.skillDir || null;
  if (!pg.fs) {
    try { pg.fs = require('fs'); } catch (e) { pg.fs = globalThis.fsMod || null; }
  }
  if (!pg.tpls && pg.fs && pg.skillDir) {
    try {
      var tp = String(pg.skillDir).replace(/\\/g, '/') + '/assets/default_templates.json';
      pg.tpls = JSON.parse(pg.fs.readFileSync(tp, 'utf8'));
    } catch (e) { pg.tpls = pg.tpls || {}; }
  }
  pg.setTab = function (t) { pg.tab = t; return !!pg.tab; };
  try {
    if (!pg.tab && typeof tab !== 'undefined' && tab) pg.tab = tab;
  } catch (e) {}

  // 在阅卷 iframe（含 PersonalMarkingSingleton 或 img.topic-img 的 iframe；若无则顶层 document）主世界执行函数
  // fnBody: 普通 JS function 源码（内部可用页面全局如 PersonalMarkingSingleton, CommonUtil, Request, basePath）
  pg.mwRun = async function (fnBody, args, timeoutMs) {
    var t = pg.tab;
    if (!t) throw new Error('pg.tab 未绑定：请先 pg.setTab(阅卷标签页)');
    args = args || [];
    timeoutMs = timeoutMs || 25000;
    var attr = 'data-pg-resp-' + Math.random().toString(36).slice(2, 10);
    var src = fnBody.toString();
    var argsJson = JSON.stringify(args);
    var sText = '(function(){ try { var __args = ' + argsJson + '; var __out = (async function(){ var __f = ' + src + '; return await __f.apply(null, __args); })(); Promise.resolve(__out).then(function(r){ document.documentElement.setAttribute(' + JSON.stringify(attr) + ', JSON.stringify({ok:true, val:(r===undefined?null:r)})); }).catch(function(e){ document.documentElement.setAttribute(' + JSON.stringify(attr) + ', JSON.stringify({ok:false, err:String(e && e.stack || e)})); }); } catch(e) { document.documentElement.setAttribute(' + JSON.stringify(attr) + ', JSON.stringify({ok:false, err:String(e && e.stack || e)})); } })();';

    var injected = await t.evaluate('return (function(){' +
      'var ifrs = Array.from(document.querySelectorAll("iframe"));' +
      'var fr = null;' +
      'for (var i=0;i<ifrs.length;i++) {' +
      '  try { if (ifrs[i].contentWindow && (ifrs[i].contentWindow.PersonalMarkingSingleton || (ifrs[i].contentDocument && ifrs[i].contentDocument.querySelector("img.topic-img")))) { fr = ifrs[i]; break; } } catch(e){}' +
      '}' +
      'var targetDoc = fr ? fr.contentDocument : document;' +
      'var s = targetDoc.createElement("script");' +
      's.textContent = ' + JSON.stringify(sText) + ';' +
      'targetDoc.head.appendChild(s); s.remove();' +
      'return fr ? (fr.id || "iframe-marking") : "top-document";' +
    '})();');

    var start = Date.now();
    while (Date.now() - start < timeoutMs) {
      await t.waitForTimeout(200);
      var raw = await t.evaluate('return (function(){' +
        'var topV = document.documentElement.getAttribute(' + JSON.stringify(attr) + ');' +
        'if (topV !== null) { document.documentElement.removeAttribute(' + JSON.stringify(attr) + '); return topV; }' +
        'var ifrs = Array.from(document.querySelectorAll("iframe"));' +
        'for (var i=0;i<ifrs.length;i++) {' +
        '  try { var v = ifrs[i].contentDocument.documentElement.getAttribute(' + JSON.stringify(attr) + '); if (v !== null) { ifrs[i].contentDocument.documentElement.removeAttribute(' + JSON.stringify(attr) + '); return v; } } catch(e){}' +
        '}' +
        'return null;' +
      '})();');
      if (raw !== null) {
        var parsed = JSON.parse(raw);
        if (parsed.ok) return parsed.val;
        throw new Error('iframe执行异常: ' + parsed.err);
      }
    }
    throw new Error('pg.mwRun timeout (' + timeoutMs + 'ms, target=' + injected + ')');
  };

  // 在阅卷 iframe 主世界同步/异步执行代码字符串（主体需显式 return）
  pg.eval = async function (code, timeoutMs) {
    var r = await pg.mwRun(function (body) {
      try { return new Function(body)(); }
      catch (e) { return { __err: String((e && e.stack) || e) }; }
    }, [code], timeoutMs || 25000);
    if (r && typeof r === 'object' && r.__err) throw new Error('页面脚本报错: ' + r.__err);
    return r;
  };

  // 只读服务端拉取某份题的批注与分数（recId 必须来自任务列表或 topicInfo.item.id，切勿用 trace.id）
  pg.loadMarked = async function (recId, timeoutMs) {
    return await pg.mwRun(function (rid, innerTmo) {
      return Promise.race([
        new Promise(function (resolve, reject) {
          try {
            var pms = window.PersonalMarkingSingleton || {};
            var mpid = pms.markingPaperId ||
              (window.CommonUtil && CommonUtil.loadMarkingData && CommonUtil.loadMarkingData.markingPaperId) ||
              (typeof window.markingPaperId !== 'undefined' ? window.markingPaperId : null);
            var base = (typeof window.basePath !== 'undefined') ? window.basePath : '/marking';
            var url = base.replace(/\/$/, '') + '/marking/personal/loadMarked/';
            if (window.Request && typeof Request.sendPostRequest === 'function') {
              Request.sendPostRequest(url, {
                markingPaperId: mpid, id: rid,
                isArbitration: (typeof window.isArbitration !== 'undefined' ? window.isArbitration : false)
              }, function (result) {
                try { resolve(typeof result === 'string' ? JSON.parse(result) : result); }
                catch (e) { reject(e); }
              });
            } else {
              reject(new Error('Request.sendPostRequest 不可用'));
            }
          } catch (e) { reject(e); }
        }),
        new Promise(function (_, rej) { setTimeout(function () { rej(new Error('loadMarked 内部请求超时')); }, innerTmo); })
      ]);
    }, [recId, (timeoutMs || 14000) - 2000], (timeoutMs || 14000) + 5000);
  };

  // 按 recId 打开指定试卷（重阅模式回评通道）并等待题图与 topicInfo 就绪
  pg.openPaper = async function (recId, timeoutMs) {
    timeoutMs = timeoutMs || 22000;
    var r = await pg.mwRun(function (rid, tmo) {
      return new Promise(function (resolve, reject) {
        try {
          PersonalMarkingSingleton.canSave = true;
          CommonUtil.isRemark = true; CommonUtil.currentRemarkId = rid;
          CommonUtil.isContinueRemark = true; CommonUtil.isRepulseMarking = false;
          CommonUtil.RemarkingBack(PersonalMarkingSingleton.markingPaperId, rid, null);
        } catch (e) { reject(e); return; }
        var t0 = Date.now();
        var timer = setInterval(function () {
          var ok = false, info = {};
          try {
            var ti = PersonalMarkingSingleton.topicInfo;
            var idNow = ti && ti.item ? ti.item.id : null;
            var im = Array.from(document.querySelectorAll('img.topic-img')).filter(function (i) { return i.getBoundingClientRect().width > 200; })[0];
            ok = (idNow === rid && im && im.complete && im.naturalWidth > 0);
            info = { idNow: idNow, hasIm: !!im, complete: im ? im.complete : false, W: im ? im.naturalWidth : 0, H: im ? im.naturalHeight : 0 };
          } catch (e) { info.err = String(e); }
          if (ok || Date.now() - t0 > tmo) { clearInterval(timer); resolve({ matched: ok, info: info }); }
        }, 300);
      });
    }, [recId, timeoutMs], timeoutMs + 10000);
    if (!r.matched) throw new Error('openPaper 未匹配到目标卷 ' + recId + ': ' + JSON.stringify(r.info));
    await pg.mwRun(function () { return new Promise(function (res) { setTimeout(function () { res(1); }, 450); }); }, [], 8000);
    return r;
  };

  // 只读环境自检：确认当前页是否处于阅卷环境、当前卷 recId、自然尺寸、右侧打分面板左缘
  pg.checkEnv = async function () {
    return await pg.mwRun(function () {
      var pms = (typeof PersonalMarkingSingleton !== 'undefined') ? PersonalMarkingSingleton : null;
      var ti = pms && pms.topicInfo;
      var im = Array.from(document.querySelectorAll('img.topic-img')).filter(function (i) { return i.getBoundingClientRect().width > 200; })[0];
      var ts = document.querySelector('input[name="topicTxt"]');
      var saveBtn = document.querySelector('#bnt_save');
      var anns = Array.from(document.querySelectorAll('[name="annotation"]'));
      return {
        hasPMS: !!pms,
        hasCommonUtil: typeof CommonUtil !== 'undefined',
        recId: ti && ti.item ? ti.item.id : null,
        uc: ti && ti.item ? (ti.item.userCode || null) : null,
        name: ti && ti.item ? (ti.item.userName || null) : null,
        topicNum: ti && ti.item ? ti.item.topicNum : null,
        W: im ? im.naturalWidth : 0, H: im ? im.naturalHeight : 0,
        topicScore: ts ? ts.value : null,
        hasSaveBtn: !!saveBtn,
        annCount: anns.length,
        markingPaperId: pms ? pms.markingPaperId : null
      };
    }, [], 20000);
  };

  // 安装页面内自跑批处理模块 page_batch_runner.js（非阻塞任务模型，最小化/后台标签均可连续跑，零截图）
  pg.installPageRunner = async function () {
    if (!pg.fs) throw new Error('pg.fs 不可用');
    var p = String(pg.skillDir).replace(/\\/g, '/') + '/scripts/page_batch_runner.js';
    var src = pg.fs.readFileSync(p, 'utf8');
    return await pg.mwRun(function (code) {
      var s = document.createElement('script');
      s.textContent = code;
      document.head.appendChild(s);
      s.remove();
      return { installed: !!window.__FIF_PG, env: window.__FIF_PG ? window.__FIF_PG.checkEnv() : null };
    }, [src], 25000);
  };

  pg.startBatchRunner = async function (items, opts) {
    return await pg.mwRun(function (arg) {
      return window.__FIF_PG.startBatch(arg.items, arg.opts || {});
    }, [{ items: items, opts: opts || {} }], 20000);
  };

  pg.getBatchProgress = async function () {
    return await pg.mwRun(function () { return window.__FIF_PG.getProgress(); }, [], 15000);
  };

  pg.getBatchResults = async function () {
    return await pg.mwRun(function () { return window.__FIF_PG.getResults(); }, [], 20000);
  };
})();
