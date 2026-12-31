// fif-online-grading 批注构建、改分两步法、保存与服务端回读核验（依赖先加载 bridge_repl.js）
// 加载方式（在 omni_device_use REPL 中）：
//   eval(fsMod.readFileSync(globalThis.__PG_SKILL_DIR + '/scripts/push_core.js', 'utf8'));
// 所有函数均挂载在 globalThis.pg 下：pg.pushBuildOnly / pg.saveVerify / pg.pushOne / pg.loadSrvBatch
(function () {
  var pg = globalThis.pg;
  if (!pg || !pg.mwRun) throw new Error('请先加载 scripts/bridge_repl.js 初始化 pg 桥');

  pg.normTxt = function (s) {
    return String(s == null ? '' : s).replace(/＞/g, '>').replace(/＜/g, '<').trim();
  };

  pg.noteUnits = function (s) {
    var u = 0, str = String(s || '');
    for (var i = 0; i < str.length; i++) u += (str.charCodeAt(i) > 255 ? 1 : 0.55);
    return u;
  };

  // 把服务端 markContent 解析为自然像素坐标（严格使用 x, y, w, h, content 字段）
  pg.parseMc = function (mcRaw, W, H) {
    var arr = typeof mcRaw === 'string' ? JSON.parse(mcRaw || '[]') : (mcRaw || []);
    return arr.map(function (m) {
      return {
        t: m.type,
        c: m.content == null ? '' : m.content,
        x: Number(m.x || 0) * W / 100,
        y: Number(m.y || 0) * H / 100,
        w: Number(m.w || 0) * W / 100,
        h: Number(m.h || 0) * H / 100
      };
    });
  };

  // 第一步：构建批注并调用 CommonUtil.saveTopicMark() 序列化（不点击保存）
  // 兼容分数不变与后续两步改分；绝不触发分数框 keyup/change。
  pg.pushBuildOnly = async function (item, tpls) {
    tpls = tpls || pg.tpls;
    if (!tpls || !tpls.rightfd || !tpls.edit) throw new Error('缺少原生批注模板 tpls');
    var plan = item.plan || [];
    var maxNoteUnits = item.maxNoteUnits || 17;

    // 计划合法性预检（在任何页面修改前抛错）
    plan.forEach(function (g, i) {
      if (['rightfd', 'halffd', 'wrongfd'].indexOf(g.type) < 0) throw new Error('plan[' + i + '] 非法 type=' + g.type);
      if (g.type === 'wrongfd' && g.spot) throw new Error('plan[' + i + '] wrongfd 不应配置 spot 分值: ' + g.spot);
      if ((g.type === 'rightfd' || g.type === 'halffd') && !g.spot) throw new Error('plan[' + i + '] 得分图标必须配置实得分值 spot');
      if (g.note && !Array.isArray(g.notePos)) throw new Error('plan[' + i + '] 有 note 但缺 notePos');
      if (g.note && pg.noteUnits(g.note) > maxNoteUnits) throw new Error('plan[' + i + '] 短评超长(' + pg.noteUnits(g.note).toFixed(1) + '当量): ' + g.note);
    });

    await pg.openPaper(item.recId, item.openTimeoutMs || 22000);

    var pre = await pg.mwRun(function (arg) {
      var curTi = PersonalMarkingSingleton.topicInfo;
      var curId = curTi && curTi.item ? curTi.item.id : null;
      if (curId !== arg.recId) return { fatal: '构建前 topicInfo.id 与目标不一致: ' + curId + ' != ' + arg.recId };
      var im = Array.from(document.querySelectorAll('img.topic-img')).filter(function (i) { return i.getBoundingClientRect().width > 200; })[0];
      if (!im) return { fatal: '无可见 img.topic-img' };
      var p = im.parentElement;
      var W = arg.itemW || im.naturalWidth, H = arg.itemH || im.naturalHeight;
      var tScoreEl = document.querySelector('input[name="topicTxt"]');
      var beforeTopicScore = tScoreEl ? tScoreEl.value : null;

      Array.from(p.querySelectorAll('[name="annotation"]')).forEach(function (el) { el.remove(); });

      function setPos(el, xPx, yPx) {
        el.style.left = (xPx / W * 100).toFixed(3) + '%';
        el.style.top = (yPx / H * 100).toFixed(3) + '%';
      }

      arg.plan.forEach(function (g) {
        var wrap = document.createElement('div');
        wrap.innerHTML = arg.tpls[g.type];
        var el = wrap.firstElementChild;
        el.removeAttribute('id');
        el.setAttribute('annotationtype', g.type);
        el.setAttribute('name', 'annotation');
        el.className = 'marked ' + g.type + ' ui-draggable';
        el.style.width = '5.29%';
        el.style.height = ((43.5 / H) * 100).toFixed(3) + '%';
        setPos(el, g.x, g.y);
        p.appendChild(el);

        if (g.spot) {
          var sw = document.createElement('div');
          sw.innerHTML = arg.tpls.spotMark;
          var sel = sw.firstElementChild;
          sel.removeAttribute('id');
          sel.setAttribute('annotationtype', 'spotMark');
          sel.setAttribute('name', 'annotation');
          sel.className = 'plus_mark';
          sel.style.width = ''; sel.style.height = '';
          var span = sel.querySelector('span');
          if (span) span.textContent = g.spot;
          var spOff = (String(g.spot).length > 2 ? 52 : 48);
          setPos(sel, g.x + spOff, g.y - 5);
          p.appendChild(sel);
        }

        if (g.note) {
          var ew = document.createElement('div');
          ew.innerHTML = arg.tpls.edit;
          var eel = ew.firstElementChild;
          eel.removeAttribute('id');
          eel.setAttribute('annotationtype', 'edit');
          eel.setAttribute('name', 'annotation');
          eel.className = 'txt_input_box';
          eel.style.width = ''; // 使用平台默认宽度，绝不改窄
          eel.style.height = '8.6%';
          eel.removeAttribute('data-width');
          eel.setAttribute('data-height', '8.60');
          var inp = eel.querySelector('input[name="annotationTxt"]');
          inp.value = g.note; inp.setAttribute('value', g.note);
          setPos(eel, g.notePos[0], g.notePos[1]);
          p.appendChild(eel);
        }
      });

      var serParsed = JSON.parse(CommonUtil.saveTopicMark().markSaveJosn);
      var overflow = Array.from(p.querySelectorAll('input[name="annotationTxt"]'))
        .filter(function (inp) { return inp.scrollWidth > inp.clientWidth + 1; })
        .map(function (inp) { return inp.value; });
      return {
        W: W, H: H,
        beforeTopicScore: beforeTopicScore,
        afterTopicScore: (tScoreEl ? tScoreEl.value : null),
        ser: serParsed.map(function (m) { return { t: m.type, c: m.content, x: Number(m.x), y: Number(m.y), w: Number(m.w) }; }),
        overflow: overflow
      };
    }, [{ recId: item.recId, plan: plan, tpls: tpls, itemW: item.W || 0, itemH: item.H || 0 }], 30000);

    if (pre.fatal) throw new Error(pre.fatal);
    var W = pre.W, H = pre.H, smSum = 0, spots = [], counts = {};
    pre.ser.forEach(function (a) {
      counts[a.t] = (counts[a.t] || 0) + 1;
      if (a.t === 'spotMark') { spots.push(String(a.c).trim()); smSum += Number(String(a.c).replace('+', '')) || 0; }
    });

    var notes = plan.filter(function (p) { return p.note; }).map(function (p) {
      return { txt: p.note, x: p.notePos[0], y: p.notePos[1] };
    });
    var icons = plan.map(function (p) { return { t: p.type, x: p.x, y: p.y }; });

    var preProblems = [];
    if (Math.abs(smSum - Number(item.score)) > 1e-6) preProblems.push('序列化 spotSum(' + smSum + ') != 目标分(' + item.score + ')');
    if ((counts.edit || 0) !== notes.length) preProblems.push('短评节点数(' + (counts.edit || 0) + ') != 方案短评数(' + notes.length + ')');
    pre.overflow.forEach(function (t) { preProblems.push('短评溢出截断: ' + t); });

    // 核对序列化回读坐标与方案位置一致（<4px）
    notes.forEach(function (n) {
      var found = pre.ser.some(function (s) {
        return s.t === 'edit' && pg.normTxt(s.c) === pg.normTxt(n.txt) && Math.hypot(s.x * W / 100 - n.x, s.y * H / 100 - n.y) < 4;
      });
      if (!found) preProblems.push('序列化短评坐标不匹配: ' + n.txt);
    });

    return {
      W: W, H: H, preScore: pre.beforeTopicScore, smSum: smSum, spots: spots, counts: counts,
      expect: { score: Number(item.score), spotSum: Number(item.score), spots: spots, counts: counts, notes: notes, icons: icons },
      overflow: pre.overflow, preProblems: preProblems
    };
  };

  // 第二步：点击保存并回读服务端核对（含弹窗捕获与“继续重阅”自动点击）
  pg.saveVerify = async function (recId, expect, W, H) {
    var curId = await pg.eval('return PersonalMarkingSingleton.topicInfo && PersonalMarkingSingleton.topicInfo.item ? PersonalMarkingSingleton.topicInfo.item.id : null;');
    if (curId !== recId) throw new Error('保存前当前卷 ID 不匹配: ' + curId + ' != ' + recId);

    await pg.eval(
      'PersonalMarkingSingleton.canSave = true;' +
      'CommonUtil.isRemark = true; CommonUtil.currentRemarkId = ' + JSON.stringify(recId) + ';' +
      'CommonUtil.isContinueRemark = true; CommonUtil.isRepulseMarking = false;' +
      'document.querySelector("#bnt_save").click(); return 1;'
    );

    // 最多 6 秒轮询处理弹窗（点击“继续重阅”，同时收集其他提示文案）
    var dialogs = [];
    for (var k = 0; k < 8; k++) {
      await new Promise(function (r) { setTimeout(r, 750); });
      var d = await pg.mwRun(function () {
        var layers = Array.from(document.querySelectorAll('.layui-layer')).filter(function (x) { return x.offsetParent !== null; });
        var out = [];
        layers.forEach(function (ly) {
          var content = ly.querySelector('.layui-layer-content');
          var msg = content ? content.textContent.trim() : ly.textContent.trim().slice(0, 120);
          var btns = Array.from(ly.querySelectorAll('.layui-layer-btn a, button, .btn')).filter(function (x) { return x.offsetParent !== null; });
          var clicked = [];
          btns.forEach(function (b) {
            var t = (b.textContent || '').trim();
            if (t === '继续重阅') { b.click(); clicked.push(t); }
          });
          out.push({ msg: msg, clicked: clicked, btns: btns.map(function (b) { return (b.textContent || '').trim(); }) });
        });
        return out;
      }, [], 10000);
      d.forEach(function (item) { dialogs.push(item); });
      if (k >= 3 && d.length === 0) break;
    }

    await new Promise(function (r) { setTimeout(r, 1200); });
    var srv = await pg.loadMarked(recId);
    var ti = srv.topicInfo || {};
    var traceTotalScore = Number(ti.trace && ti.trace.totalScore);
    var roleScores = (ti.markingScores || []).map(function (s) { return { role: s.role, score: Number(s.score) }; });
    var roleSum = roleScores.reduce(function (a, b) { return a + b.score; }, 0);
    var mc = pg.parseMc(ti.trace ? ti.trace.markContent : '[]', W, H);

    var counts = {}, smSum = 0, spotsSrv = [];
    mc.forEach(function (m) {
      counts[m.t] = (counts[m.t] || 0) + 1;
      if (m.t === 'spotMark') { spotsSrv.push(String(m.c).trim()); smSum += Number(String(m.c).replace('+', '')) || 0; }
    });

    var problems = [];
    var cmpScore = isNaN(traceTotalScore) ? roleSum : traceTotalScore;
    if (Math.abs(cmpScore - expect.score) > 1e-6) problems.push('服务端总分(' + cmpScore + ') != 预期(' + expect.score + ')');
    if (Math.abs(roleSum - expect.score) > 1e-6) problems.push('markingScores合计(' + roleSum + ') != 预期(' + expect.score + ')');
    if (Math.abs(smSum - expect.spotSum) > 1e-6) problems.push('spotSum(' + smSum + ') != spotSum预期(' + expect.spotSum + ')');

    var expSpots = expect.spots.slice().sort(), gotSpots = spotsSrv.slice().sort();
    if (JSON.stringify(gotSpots) !== JSON.stringify(expSpots)) problems.push('spots 不一致: 线上=' + JSON.stringify(gotSpots) + ' 方案=' + JSON.stringify(expSpots));

    ['rightfd', 'halffd', 'wrongfd', 'spotMark', 'edit'].forEach(function (t) {
      var eC = expect.counts[t] || 0, gC = counts[t] || 0;
      if (eC !== gC) problems.push('图标数 ' + t + ': 线上=' + gC + ' 方案=' + eC);
    });

    var edits = mc.filter(function (m) { return m.t === 'edit'; }), usedE = {};
    expect.notes.forEach(function (n) {
      var bestI = -1, bestD = 1e9;
      for (var i = 0; i < edits.length; i++) {
        if (usedE[i]) continue;
        if (pg.normTxt(edits[i].c) !== pg.normTxt(n.txt)) continue;
        var d = Math.hypot(edits[i].x - n.x, edits[i].y - n.y);
        if (d < bestD) { bestD = d; bestI = i; }
      }
      if (bestI < 0) problems.push('缺短评: ' + n.txt);
      else { usedE[bestI] = true; if (bestD > 10) problems.push('短评位置偏差 ' + bestD.toFixed(1) + 'px: ' + n.txt); }
    });

    if (expect.icons && expect.icons.length) {
      var usedI = {};
      expect.icons.forEach(function (ic) {
        var pool = mc.filter(function (m) { return m.t === ic.t; });
        var bestI = -1, bestD = 1e9;
        for (var j = 0; j < pool.length; j++) {
          var key = ic.t + ':' + pool[j].x.toFixed(1) + ':' + pool[j].y.toFixed(1);
          if (usedI[key]) continue;
          var dd = Math.hypot(pool[j].x - ic.x, pool[j].y - ic.y);
          if (dd < bestD) { bestD = dd; bestI = key; }
        }
        if (bestI === -1 || bestD > 12) problems.push('图标位置偏差过大: ' + ic.t + ' d=' + (bestI ? bestD.toFixed(1) : 'missing'));
        else usedI[bestI] = true;
      });
    }

    return { ok: problems.length === 0, problems: problems, totalScore: cmpScore, traceTotalScore: traceTotalScore, smSum: smSum, roleScores: roleScores, dialogs: dialogs.slice(-4) };
  };

  // 完整单份推送：先序列化 → 检查零溢出与分值闭合 → （授权改分时）无事件设分数框 value → 保存回读
  pg.pushOne = async function (item, opts) {
    opts = opts || {};
    var b = await pg.pushBuildOnly(item, opts.tpls);
    if (b.preProblems && b.preProblems.length) {
      return { recId: item.recId, uc: item.uc, name: item.name, ok: false, stage: 'pre-save-build-check', problems: b.preProblems };
    }
    var preScoreNum = Number(b.preScore);
    var scoreChanged = !(Math.abs(preScoreNum - Number(item.score)) <= 1e-6);
    if (scoreChanged && !opts.allowScoreChange) {
      return {
        recId: item.recId, ok: false, stage: 'blocked-unauthorized-score-change', preScore: preScoreNum, targetScore: item.score,
        problems: ['当前分(' + preScoreNum + ')与目标分(' + item.score + ')不一致，未开启 allowScoreChange（须老师拍板授权后才可传 true），已拦截未保存']
      };
    }

    if (scoreChanged || opts.forceSetScore) {
      await pg.eval(
        'var curTi = PersonalMarkingSingleton.topicInfo;' +
        'if (!curTi || !curTi.item || curTi.item.id !== ' + JSON.stringify(item.recId) + ') throw new Error("改分前当前卷已切换");' +
        'var ts = document.querySelector("input[name=\\"topicTxt\\"]");' +
        'if (!ts) throw new Error("找不到分数框 input[name=topicTxt]");' +
        'ts.value = ' + JSON.stringify(String(item.score)) + ';' +
        'ts.setAttribute("value", ' + JSON.stringify(String(item.score)) + ');' + // 绝不 dispatch keyup/change
        'return ts.value;'
      );
      var chk = await pg.eval('return Array.from(document.querySelectorAll("[name=annotation]")).filter(function(e){return e.getAttribute("annotationtype")==="spotMark";}).map(function(e){return (e.textContent||"").trim();});');
      if (chk.length !== b.spots.length) {
        return { recId: item.recId, ok: false, stage: 'spotMark-cleared-after-score-set', problems: ['改分数框 value 后页面 spotMark 数量异常: ' + chk.length + ' != ' + b.spots.length] };
      }
    }

    var sv = await pg.saveVerify(item.recId, b.expect, b.W, b.H);
    return {
      recId: item.recId, uc: item.uc, name: item.name, ok: sv.ok,
      scoreChanged: scoreChanged, totalScore: sv.totalScore, smSum: sv.smSum,
      problems: sv.problems, dialogs: sv.dialogs
    };
  };

  // 幂等批处理：逐份先回读服务端确认是否已是目标状态（alreadyOk 时跳过），再推送；失败进清单不中断整批
  pg.pushBatchIdempotent = async function (items, opts) {
    opts = opts || {};
    var results = [];
    for (var i = 0; i < items.length; i++) {
      var it = items[i];
      try {
        var pre = await pg.loadMarked(it.recId);
        var ti = pre.topicInfo || {};
        var curScore = Number(ti.trace && ti.trace.totalScore);
        var mc = pg.parseMc(ti.trace ? ti.trace.markContent : '[]', it.W || 942, it.H || 367);
        var already = (Math.abs(curScore - Number(it.score)) <= 1e-6);
        if (already && opts.skipIfScoreMatches) {
          results.push({ recId: it.recId, uc: it.uc, skippedAlready: true, ok: true });
          continue;
        }
        var r = await pg.pushOne(it, opts);
        results.push(r);
      } catch (e) {
        results.push({ recId: it.recId, uc: it.uc, name: it.name, ok: false, stage: 'exception', problems: [String((e && e.message) || e)] });
      }
    }
    return results;
  };
})();
