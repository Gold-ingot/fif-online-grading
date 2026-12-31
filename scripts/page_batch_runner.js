// page_batch_runner.js — 在阅卷 iframe 主世界运行的批处理库（豆包与 WorkBuddy 内置浏览器共用同一份代码）
// 设计原则：
// 1. 所有批卷逻辑（翻卷、构建原生批注、saveTopicMark 序列化、改分两步法、保存与“继续重阅”弹窗、loadMarked 回读核验）都在页面内执行。
// 2. startBatch 为“非阻塞启动”：调用后立即返回 { started: true }，整批在页面后台异步循环执行，不受单次 Runtime.evaluate 超时限制。
// 3. 状态挂在 window.top.__FIF_BATCH，接口挂在 window.top.__FIF_PG：外层只需简单的顶层 Runtime.evaluate 就能启动、查进度和取结果。
// 4. 全过程绝不调用任何截图接口（兼容 WorkBuddy 窗口最小化时截图受限的限制）。
(function () {
  var topWin = window;
  try { if (window.top) topWin = window.top; } catch (e) {}
  if (topWin.__FIF_PG && topWin.__FIF_PG.version) return; // 已安装则幂等跳过

  function delay(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }
  function normTxt(s) { return String(s == null ? '' : s).replace(/＞/g, '>').replace(/＜/g, '<').trim(); }
  function noteUnits(s) { var u = 0, str = String(s || ''); for (var i = 0; i < str.length; i++) u += (str.charCodeAt(i) > 255 ? 1 : 0.55); return u; }
  function visImg() {
    return Array.from(document.querySelectorAll('img.topic-img')).filter(function (i) { return i.getBoundingClientRect().width > 200; })[0];
  }

  function loadMarked(recId, timeoutMs) {
    var tmo = timeoutMs || 12000;
    return Promise.race([
      new Promise(function (resolve, reject) {
        try {
          var pms = window.PersonalMarkingSingleton || {};
          var mpid = pms.markingPaperId || (window.CommonUtil && CommonUtil.loadMarkingData && CommonUtil.loadMarkingData.markingPaperId);
          var base = (typeof window.basePath !== 'undefined') ? window.basePath : '/marking';
          var url = base.replace(/\/$/, '') + '/marking/personal/loadMarked/';
          Request.sendPostRequest(url, { markingPaperId: mpid, id: recId, isArbitration: (typeof window.isArbitration !== 'undefined' ? window.isArbitration : false) }, function (res) {
            try { resolve(typeof res === 'string' ? JSON.parse(res) : res); } catch (e) { reject(e); }
          });
        } catch (e) { reject(e); }
      }),
      new Promise(function (_, rej) { setTimeout(function () { rej(new Error('loadMarked 内部超时')); }, tmo); })
    ]);
  }

  function openPaperAsync(recId, timeoutMs) {
    var tmo = timeoutMs || 25000;
    try {
      PersonalMarkingSingleton.canSave = true;
      CommonUtil.isRemark = true; CommonUtil.currentRemarkId = recId;
      CommonUtil.isContinueRemark = true; CommonUtil.isRepulseMarking = false;
      CommonUtil.RemarkingBack(PersonalMarkingSingleton.markingPaperId, recId, null);
    } catch (e) { return Promise.reject(e); }

    var t0 = Date.now();
    return new Promise(function (resolve, reject) {
      function tick() {
        var ok = false, info = {};
        try {
          var ti = PersonalMarkingSingleton.topicInfo;
          var idNow = ti && ti.item ? ti.item.id : null;
          var im = visImg();
          ok = (idNow === recId && im && im.complete && im.naturalWidth > 0);
          info = { idNow: idNow, hasIm: !!im, complete: im ? im.complete : false, W: im ? im.naturalWidth : 0, H: im ? im.naturalHeight : 0 };
        } catch (e) { info.err = String(e); }
        if (ok) {
          // 后台标签 setTimeout 可能被降至 1s，此处只是多等一拍，不影响正确性
          setTimeout(function () { resolve(info); }, 500);
        } else if (Date.now() - t0 > tmo) {
          reject(new Error('openPaper 超时未就绪 ' + recId + ': ' + JSON.stringify(info)));
        } else {
          setTimeout(tick, 350);
        }
      }
      tick();
    });
  }

  function pushBuildOnlyAsync(item, tpls) {
    var plan = item.plan || [], maxU = item.maxNoteUnits || 17;
    plan.forEach(function (g, i) {
      if (['rightfd', 'halffd', 'wrongfd'].indexOf(g.type) < 0) throw new Error('plan[' + i + '] 非法 type=' + g.type);
      if (g.type === 'wrongfd' && g.spot) throw new Error('plan[' + i + '] wrongfd 不应配 spot: ' + g.spot);
      if ((g.type === 'rightfd' || g.type === 'halffd') && !g.spot) throw new Error('plan[' + i + '] 得分图标必须配 spot');
      if (g.note && (!g.notePos || !Array.isArray(g.notePos))) throw new Error('plan[' + i + '] 有 note 但缺 notePos');
      if (g.note && noteUnits(g.note) > maxU) throw new Error('plan[' + i + '] 短评超长(' + noteUnits(g.note).toFixed(1) + '当量): ' + g.note);
    });

    return openPaperAsync(item.recId, item.openTimeoutMs || 26000).then(function (opInfo) {
      var curTi = PersonalMarkingSingleton.topicInfo;
      var curId = curTi && curTi.item ? curTi.item.id : null;
      if (curId !== item.recId) throw new Error('构建前 topicInfo.id 与目标不一致: ' + curId);
      var im = visImg();
      if (!im) throw new Error('无可见 img.topic-img');
      var p = im.parentElement;
      var W = item.W || im.naturalWidth, H = item.H || im.naturalHeight;
      var tScoreEl = document.querySelector('input[name="topicTxt"]');
      var beforeTopicScore = tScoreEl ? tScoreEl.value : null;

      Array.from(p.querySelectorAll('[name="annotation"]')).forEach(function (el) { el.remove(); });
      function setPos(el, xPx, yPx) {
        el.style.left = (xPx / W * 100).toFixed(3) + '%';
        el.style.top = (yPx / H * 100).toFixed(3) + '%';
      }

      plan.forEach(function (g) {
        var wrap = document.createElement('div'); wrap.innerHTML = tpls[g.type];
        var el = wrap.firstElementChild;
        el.removeAttribute('id');
        el.setAttribute('annotationtype', g.type); el.setAttribute('name', 'annotation');
        el.className = 'marked ' + g.type + ' ui-draggable';
        el.style.width = '5.29%'; el.style.height = ((43.5 / H) * 100).toFixed(3) + '%';
        setPos(el, g.x, g.y); p.appendChild(el);

        if (g.spot) {
          var sw = document.createElement('div'); sw.innerHTML = tpls.spotMark;
          var sel = sw.firstElementChild;
          sel.removeAttribute('id'); sel.setAttribute('annotationtype', 'spotMark'); sel.setAttribute('name', 'annotation');
          sel.className = 'plus_mark'; sel.style.width = ''; sel.style.height = '';
          var span = sel.querySelector('span'); if (span) span.textContent = g.spot;
          var off = (String(g.spot).length > 2 ? 52 : 48);
          setPos(sel, g.x + off, g.y - 5); p.appendChild(sel);
        }

        if (g.note) {
          var ew = document.createElement('div'); ew.innerHTML = tpls.edit;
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
      var overflow = Array.from(p.querySelectorAll('input[name="annotationTxt"]'))
        .filter(function (inp) { return inp.scrollWidth > inp.clientWidth + 1; }).map(function (inp) { return inp.value; });

      var smSum = 0, spots = [], counts = {};
      serParsed.forEach(function (a) {
        var t = a.type;
        counts[t] = (counts[t] || 0) + 1;
        if (t === 'spotMark') { spots.push(String(a.content).trim()); smSum += Number(String(a.content).replace('+', '')) || 0; }
      });
      var notes = plan.filter(function (g) { return g.note; }).map(function (g) { return { txt: g.note, x: g.notePos[0], y: g.notePos[1] }; });
      var icons = plan.map(function (g) { return { t: g.type, x: g.x, y: g.y }; });

      var preProblems = [];
      if (Math.abs(smSum - Number(item.score)) > 1e-6) preProblems.push('序列化 spotSum(' + smSum + ') != 目标分(' + item.score + ')');
      if ((counts.edit || 0) !== notes.length) preProblems.push('短评节点数与方案不符');
      overflow.forEach(function (t) { preProblems.push('短评溢出截断: ' + t); });
      notes.forEach(function (n) {
        var found = serParsed.some(function (s) {
          return s.type === 'edit' && normTxt(s.content) === normTxt(n.txt) && Math.hypot(Number(s.x) * W / 100 - n.x, Number(s.y) * H / 100 - n.y) < 4;
        });
        if (!found) preProblems.push('序列化短评坐标不匹配: ' + n.txt);
      });

      return {
        W: W, H: H, preScore: beforeTopicScore, smSum: smSum, spots: spots, counts: counts,
        expect: { score: Number(item.score), spotSum: Number(item.score), spots: spots, counts: counts, notes: notes, icons: icons },
        overflow: overflow, preProblems: preProblems
      };
    });
  }

  function saveVerifyAsync(recId, expect, W, H) {
    var curId = PersonalMarkingSingleton.topicInfo && PersonalMarkingSingleton.topicInfo.item ? PersonalMarkingSingleton.topicInfo.item.id : null;
    if (curId !== recId) return Promise.reject(new Error('保存前当前卷不匹配: ' + curId));

    PersonalMarkingSingleton.canSave = true;
    CommonUtil.isRemark = true; CommonUtil.currentRemarkId = recId;
    CommonUtil.isContinueRemark = true; CommonUtil.isRepulseMarking = false;
    document.querySelector('#bnt_save').click();

    var dialogs = [];
    var chain = Promise.resolve();
    for (var k = 0; k < 8; k++) {
      (function (kk) {
        chain = chain.then(function () {
          return delay(750).then(function () {
            var layers = Array.from(document.querySelectorAll('.layui-layer')).filter(function (x) { return x.offsetParent !== null || (x.getBoundingClientRect && x.getBoundingClientRect().width > 0); });
            var foundVisible = 0;
            layers.forEach(function (ly) {
              if (ly.offsetParent === null && (!ly.getBoundingClientRect || ly.getBoundingClientRect().width === 0)) return;
              foundVisible++;
              var content = ly.querySelector('.layui-layer-content');
              var msg = content ? content.textContent.trim() : ly.textContent.trim().slice(0, 120);
              var btns = Array.from(ly.querySelectorAll('.layui-layer-btn a, button')).filter(function (b) { return b.getBoundingClientRect().width > 0; });
              var clicked = [];
              btns.forEach(function (b) { var t = (b.textContent || '').trim(); if (t === '继续重阅') { b.click(); clicked.push(t); } });
              var entry = { msg: msg, clicked: clicked };
              if (!dialogs.some(function (d) { return d.msg === entry.msg && d.clicked.join(',') === entry.clicked.join(','); })) dialogs.push(entry);
            });
            return foundVisible;
          });
        });
      })(k);
    }

    return chain.then(function () {
      return delay(1200);
    }).then(function () {
      return loadMarked(recId);
    }).then(function (srv) {
      var ti = (srv && srv.topicInfo) || {};
      var traceTotal = Number(ti.trace && ti.trace.totalScore);
      var roleSum = (ti.markingScores || []).reduce(function (a, s) { return a + (Number(s.score) || 0); }, 0);
      var mcRaw = JSON.parse((ti.trace && ti.trace.markContent) || '[]');
      var mc = mcRaw.map(function (m) {
        return {
          t: m.type, c: m.content == null ? '' : m.content,
          x: Number(m.x || 0) * W / 100, y: Number(m.y || 0) * H / 100,
          w: Number(m.w || 0) * W / 100, h: Number(m.h || 0) * H / 100
        };
      });
      var counts = {}, smSum = 0, spotsSrv = [];
      mc.forEach(function (m) {
        counts[m.t] = (counts[m.t] || 0) + 1;
        if (m.t === 'spotMark') { spotsSrv.push(String(m.c).trim()); smSum += Number(String(m.c).replace('+', '')) || 0; }
      });

      var problems = [];
      var cmpScore = isNaN(traceTotal) ? roleSum : traceTotal;
      if (Math.abs(cmpScore - expect.score) > 1e-6) problems.push('服务端总分(' + cmpScore + ') != 预期(' + expect.score + ')');
      if (Math.abs(roleSum - expect.score) > 1e-6) problems.push('markingScores合计(' + roleSum + ') != 预期(' + expect.score + ')');
      if (Math.abs(smSum - expect.spotSum) > 1e-6) problems.push('spotSum(' + smSum + ') != 预期(' + expect.spotSum + ')');
      if (JSON.stringify(spotsSrv.slice().sort()) !== JSON.stringify(expect.spots.slice().sort())) problems.push('spots 不一致');
      ['rightfd', 'halffd', 'wrongfd', 'spotMark', 'edit'].forEach(function (t) {
        if ((counts[t] || 0) !== (expect.counts[t] || 0)) problems.push('图标数 ' + t + ': 线上=' + (counts[t] || 0) + ' 方案=' + (expect.counts[t] || 0));
      });

      var edits = mc.filter(function (m) { return m.t === 'edit'; }), usedE = {};
      expect.notes.forEach(function (n) {
        var bestI = -1, bestD = 1e9;
        for (var i = 0; i < edits.length; i++) {
          if (usedE[i] || normTxt(edits[i].c) !== normTxt(n.txt)) continue;
          var d = Math.hypot(edits[i].x - n.x, edits[i].y - n.y);
          if (d < bestD) { bestD = d; bestI = i; }
        }
        if (bestI < 0) problems.push('缺短评: ' + n.txt);
        else { usedE[bestI] = true; if (bestD > 10) problems.push('短评位置偏差 ' + bestD.toFixed(1) + 'px: ' + n.txt); }
      });

      var usedI = {};
      (expect.icons || []).forEach(function (ic) {
        var pool = mc.filter(function (m) { return m.t === ic.t; });
        var bestK = null, bestD = 1e9;
        pool.forEach(function (m) {
          var key = m.t + ':' + m.x.toFixed(1) + ':' + m.y.toFixed(1);
          if (usedI[key]) return;
          var dd = Math.hypot(m.x - ic.x, m.y - ic.y);
          if (dd < bestD) { bestD = dd; bestK = key; }
        });
        if (!bestK || bestD > 12) problems.push('图标位置偏差过大: ' + ic.t);
        else usedI[bestK] = true;
      });

      return { ok: problems.length === 0, problems: problems, totalScore: cmpScore, smSum: smSum, dialogs: dialogs.slice(-3) };
    });
  }

  function pushOneAsync(item, allowScoreChange, tpls) {
    return pushBuildOnlyAsync(item, tpls).then(function (b) {
      if (b.preProblems.length) {
        return { recId: item.recId, uc: item.uc, name: item.name, ok: false, stage: 'pre-save-build-check', problems: b.preProblems };
      }
      var preNum = Number(b.preScore), scoreChanged = !(Math.abs(preNum - Number(item.score)) <= 1e-6);
      if (scoreChanged && !allowScoreChange) {
        return {
          recId: item.recId, uc: item.uc, name: item.name, ok: false, stage: 'blocked-unauthorized-score-change',
          preScore: preNum, targetScore: item.score,
          problems: ['当前分(' + preNum + ')与目标分(' + item.score + ')不同且未在白名单授权改分，已拦截未保存']
        };
      }
      var chain = Promise.resolve();
      if (scoreChanged) {
        chain = chain.then(function () {
          var ts = document.querySelector('input[name="topicTxt"]');
          // 只改 value 与 attribute，绝不触发 keyup/change（否则会清空 spotMark）
          ts.value = String(item.score);
          ts.setAttribute('value', String(item.score));
          var spotsNow = Array.from(document.querySelectorAll('[name="annotation"]')).filter(function (e) { return e.getAttribute('annotationtype') === 'spotMark'; }).length;
          if (spotsNow !== b.spots.length) throw new Error('改分后 spotMark 数量异常');
          return true;
        });
      }
      return chain.then(function () { return saveVerifyAsync(item.recId, b.expect, b.W, b.H); }).then(function (sv) {
        sv.recId = item.recId; sv.uc = item.uc; sv.name = item.name; sv.scoreChanged = scoreChanged;
        return sv;
      });
    });
  }

  function alreadyDoneOnServerAsync(item) {
    return loadMarked(item.recId).then(function (srv) {
      var ti = (srv && srv.topicInfo) || {};
      var ts = ti.trace && ti.trace.totalScore;
      if (ts === null || ts === undefined || Math.abs(Number(ts) - Number(item.score)) > 1e-6) return false;
      var mcRaw = JSON.parse((ti.trace && ti.trace.markContent) || '[]');
      var cnt = {}, smSum = 0;
      mcRaw.forEach(function (m) {
        cnt[m.type] = (cnt[m.type] || 0) + 1;
        if (m.type === 'spotMark') smSum += Number(String(m.content || '').replace('+', '')) || 0;
      });
      if (Math.abs(smSum - Number(item.score)) > 1e-6) return false;
      var expCnt = {};
      (item.plan || []).forEach(function (p) {
        expCnt[p.type] = (expCnt[p.type] || 0) + 1;
        if (p.spot) expCnt.spotMark = (expCnt.spotMark || 0) + 1;
        if (p.note) expCnt.edit = (expCnt.edit || 0) + 1;
      });
      var keys = {};
      Object.keys(cnt).forEach(function (k) { keys[k] = 1; });
      Object.keys(expCnt).forEach(function (k) { keys[k] = 1; });
      return Object.keys(keys).every(function (k) { return (cnt[k] || 0) === (expCnt[k] || 0); });
    }).catch(function () { return false; });
  }

  function matchKeyInObj(item, obj) {
    var cands = [item.recId, item.key, (item.q != null && item.uc) ? (item.q + '_' + item.uc) : null, item.uc != null ? String(item.uc) : null];
    for (var i = 0; i < cands.length; i++) {
      var c = cands[i];
      if (c !== null && c !== undefined && c !== '' && Object.prototype.hasOwnProperty.call(obj, String(c))) {
        return obj[String(c)];
      }
    }
    return undefined;
  }

  function startBatch(items, opts) {
    if (!Array.isArray(items) || !items.length) return { started: false, reason: 'empty_items' };
    var cur = topWin.__FIF_BATCH;
    if (cur && cur.running) return { started: false, reason: 'already_running', currentIndex: cur.currentIndex, total: cur.total };
    opts = opts || {};
    var tpls = opts.tpls || topWin.__FIF_DEFAULT_TPLS || {};
    var overrides = opts.overrides || {};
    var onlineKeep = opts.onlineKeep || [];

    var job = {
      running: true, finished: false, status: 'running',
      startedAt: Date.now(), finishedAt: null,
      total: items.length, currentIndex: 0, currentKey: null,
      results: [],
      summary: { ok: 0, failed: 0, skippedAlready: 0, skippedKeep: 0 }
    };
    topWin.__FIF_BATCH = job;

    (async function () {
      for (var i = 0; i < items.length; i++) {
        var it = items[i];
        job.currentIndex = i;
        job.currentKey = it.key || (it.q + '_' + it.uc) || it.recId;

        if (matchKeyInObj(it, Object.assign.apply(Object, [{}].concat(onlineKeep.map(function (k) { var o = {}; o[String(k)] = 1; return o; })))) !== undefined) {
          job.results.push({ idx: i, key: job.currentKey, recId: it.recId, ok: true, skippedKeep: true });
          job.summary.skippedKeep++; job.summary.ok++;
          continue;
        }

        var isAlready = await alreadyDoneOnServerAsync(it);
        if (isAlready) {
          job.results.push({ idx: i, key: job.currentKey, recId: it.recId, ok: true, skippedAlready: true });
          job.summary.skippedAlready++; job.summary.ok++;
          continue;
        }

        var ovScoreRaw = matchKeyInObj(it, overrides);
        var hasOv = ovScoreRaw !== undefined;
        var ovScore = hasOv ? Number(typeof ovScoreRaw === 'object' ? ovScoreRaw.score : ovScoreRaw) : NaN;
        if (hasOv && !(Math.abs(ovScore - Number(it.score)) <= 1e-6)) {
          var badOv = { idx: i, key: job.currentKey, recId: it.recId, ok: false, stage: 'override-mismatch', problems: ['白名单分(' + ovScore + ')与方案分(' + it.score + ')不一致，已拦截'] };
          job.results.push(badOv); job.summary.failed++;
          continue;
        }

        var res = null;
        for (var attempt = 1; attempt <= 2; attempt++) {
          try {
            res = await pushOneAsync(it, hasOv, tpls);
            if (res.ok) break;
            if (res.stage === 'blocked-unauthorized-score-change' || res.stage === 'pre-save-build-check') break;
          } catch (e) {
            res = { recId: it.recId, uc: it.uc, ok: false, stage: 'exception', problems: [String((e && e.message) || e)] };
          }
          // 重试前先回读确认上次是否其实已落库
          if (await alreadyDoneOnServerAsync(it)) {
            res = { recId: it.recId, uc: it.uc, ok: true, recoveredAfterTimeout: true };
            break;
          }
          if (attempt === 1) await delay(2500);
        }
        res = res || { recId: it.recId, ok: false, problems: ['未知结果'] };
        res.idx = i; res.key = job.currentKey;
        job.results.push(res);
        if (res.ok) job.summary.ok++; else job.summary.failed++;
      }
      job.currentIndex = items.length;
      job.running = false; job.finished = true; job.status = job.summary.failed > 0 ? 'done_with_failures' : 'done';
      job.finishedAt = Date.now();
    })().catch(function (fatalErr) {
      job.running = false; job.finished = true; job.status = 'fatal_error';
      job.fatalError = String((fatalErr && fatalErr.stack) || fatalErr);
      job.finishedAt = Date.now();
    });

    return { started: true, total: items.length };
  }

  function getProgress() {
    var j = topWin.__FIF_BATCH;
    if (!j) return { hasJob: false };
    return {
      hasJob: true, running: j.running, finished: j.finished, status: j.status,
      total: j.total, currentIndex: j.currentIndex, currentKey: j.currentKey,
      doneCount: j.results.length, summary: j.summary, fatalError: j.fatalError || null
    };
  }

  function getResults() {
    var j = topWin.__FIF_BATCH;
    if (!j) return { hasJob: false, results: [] };
    return { hasJob: true, running: j.running, finished: j.finished, status: j.status, summary: j.summary, total: j.total, results: j.results };
  }

  function checkEnv() {
    var pms = (typeof PersonalMarkingSingleton !== 'undefined') ? PersonalMarkingSingleton : null;
    var ti = pms && pms.topicInfo;
    var im = visImg();
    var ts = document.querySelector('input[name="topicTxt"]');
    return {
      hasPMS: !!pms, hasCommonUtil: typeof CommonUtil !== 'undefined',
      recId: ti && ti.item ? ti.item.id : null,
      W: im ? im.naturalWidth : 0, H: im ? im.naturalHeight : 0,
      topicScore: ts ? ts.value : null, hasSaveBtn: !!document.querySelector('#bnt_save'),
      annCount: document.querySelectorAll('[name="annotation"]').length
    };
  }

  function startSnapshot(recIds) {
    if (!Array.isArray(recIds) || !recIds.length) return { started: false, reason: 'empty_ids' };
    var cur = topWin.__FIF_SNAP;
    if (cur && cur.running) return { started: false, reason: 'snapshot_already_running', done: cur.done, total: cur.total };
    var st = { running: true, finished: false, total: recIds.length, done: 0, okCount: 0, errors: [], data: {} };
    topWin.__FIF_SNAP = st;
    (async function () {
      for (var i = 0; i < recIds.length; i++) {
        var rid = recIds[i];
        try {
          var r = await loadMarked(rid);
          var ti = (r && r.topicInfo) || {};
          var trace = ti.trace || {};
          // 只保留精简三字段，避免全量 JSON 撑爆 Agent 上下文，可直接喂给 audit_rules.py
          st.data[rid] = { totalScore: trace.totalScore, markContent: trace.markContent || '[]', markingScores: ti.markingScores || [] };
          st.okCount++;
        } catch (e) {
          st.errors.push({ recId: rid, error: String((e && e.message) || e) });
        }
        st.done = i + 1;
      }
      st.running = false; st.finished = true;
    })();
    return { started: true, total: recIds.length };
  }

  function getSnapProgress() {
    var s = topWin.__FIF_SNAP;
    if (!s) return { hasJob: false };
    return { hasJob: true, running: s.running, finished: s.finished, total: s.total, done: s.done, okCount: s.okCount, errCount: s.errors.length };
  }

  function getSnapData() {
    var s = topWin.__FIF_SNAP;
    if (!s) return { finished: false, data: {}, errors: [] };
    return { finished: s.finished, data: s.data, errors: s.errors };
  }

  function getSnapRange(start, count) {
    var s = topWin.__FIF_SNAP;
    if (!s) return { finished: false, start: start || 0, items: {}, nextStart: start || 0, total: 0 };
    var st = start || 0, n = count || 10;
    var ks = Object.keys(s.data), out = {};
    for (var i = st; i < Math.min(ks.length, st + n); i++) out[ks[i]] = s.data[ks[i]];
    return { finished: s.finished, start: st, items: out, nextStart: Math.min(ks.length, st + n), total: ks.length };
  }

  var api = {
    version: '1.0.0',
    startBatch: startBatch,
    getProgress: getProgress,
    getResults: getResults,
    startSnapshot: startSnapshot,
    getSnapProgress: getSnapProgress,
    getSnapData: getSnapData,
    getSnapRange: getSnapRange,
    checkEnv: checkEnv,
    openPaperBg: function (recId) { openPaperAsync(recId).catch(function () {}); return { started: true, recId: recId }; }
  };
  topWin.__FIF_PG = api;
  window.__FIF_PG = api;
})();
