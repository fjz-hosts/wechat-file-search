/* WeSeek 宣传片 · 逐帧渲染器
   所有视觉状态都是 render(t) 的纯函数：只读 t，不依赖 CSS 动画或真实时间，
   因此任意时刻都能精确复现，交给 Playwright 一帧帧截图。 */

const TL = window.TL;
const S = {};
TL.scenes.forEach((s) => { S[s.id] = s; });

const $ = (id) => document.getElementById(id);
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
const c01 = (v) => clamp(v, 0, 1);
const lerp = (a, b, k) => a + (b - a) * k;
const easeOutCubic = (p) => 1 - Math.pow(1 - p, 3);
const easeInOut = (p) => (p < 0.5 ? 2 * p * p : 1 - Math.pow(-2 * p + 2, 2) / 2);
const prog = (t, t0, dur) => c01((t - t0) / dur);

/** 入场：透明度 + 位移 + 缩放，全由 t 决定 */
function setIn(el, t, t0, dur = 0.7, dy = 26, dx = 0, sc = 1) {
  if (!el) return;
  const p = easeOutCubic(prog(t, t0, dur));
  el.style.opacity = p.toFixed(3);
  el.style.transform =
    `translate3d(${(dx * (1 - p)).toFixed(2)}px,${(dy * (1 - p)).toFixed(2)}px,0) scale(${(1 + (sc - 1) * p).toFixed(4)})`;
}

/** 按文案前 8~12 个字定位某句口播的绝对开始时间 */
function at(prefix) {
  const c = TL.chunks.find((x) => x.text.startsWith(prefix));
  if (!c) console.warn('chunk not found:', prefix);
  return c ? c.start : 0;
}

/** 数字滚动 */
function countTo(el, t, t0, dur, to, fmt) {
  if (!el) return;
  const p = easeOutCubic(prog(t, t0, dur));
  const v = to * p;
  el.textContent = fmt ? fmt(v) : String(Math.round(v));
}

/* ---------- 场景切换 ---------- */
function sceneOpacity(t, s) {
  const fin = easeInOut(prog(t, s.start - 0.05, 0.5));
  const fout = 1 - easeInOut(prog(t, s.end - 0.45, 0.45));
  return c01(Math.min(fin, fout));
}

const scenes = Array.from(document.querySelectorAll('.scene'));
const sceneId = (el) => el.id.replace('s-', '');

function applyShell(t) {
  for (const el of scenes) {
    const s = S[sceneId(el)];
    if (!s) continue;
    const o = sceneOpacity(t, s);
    el.style.opacity = o.toFixed(3);
    el.style.visibility = o > 0.002 ? 'visible' : 'hidden';
    el.style.transform = `translate3d(0,${((1 - o) * 8).toFixed(2)}px,0)`;
  }
}

/* ---------- 01 开场 ---------- */
function renderTitle(t, s) {
  const u = t - s.start;
  setIn($('t-kick'), u, 0.10, 0.7, 22);
  setIn($('t-l1'), u, 0.18, 0.85, 44);
  setIn($('t-l2'), u, 0.44, 0.85, 44);
  setIn($('t-sub'), u, 0.86, 0.75, 24);
  setIn($('t-chips'), u, 1.18, 0.7, 20);
  const p = easeOutCubic(prog(u, 0.55, 1.3));
  const w = $('t-win');
  if (w) {
    w.style.opacity = p.toFixed(3);
    w.style.transform = `translate3d(${(1 - p) * 110}px,${(1 - p) * 34}px,0) scale(${(0.96 + 0.04 * p).toFixed(3)})`;
  }
}

/* ---------- 02 痛点 ---------- */
function renderPain(t, s) {
  const u = t - s.start;
  setIn(document.querySelector('#s-pain .kick'), u, 0.1, 0.7, 20);
  setIn(document.querySelector('#s-pain h2'), u, 0.26, 0.8, 26);

  const cards = ['pc0', 'pc1', 'pc2'].map($);
  const on = [at('收下来的附件'), at('文件名是对方'), at('微信自带的搜索')];
  cards.forEach((el, i) => {
    if (!el) return;
    setIn(el, u, 0.55 + i * 0.42, 0.75, 40, 0, 0.97);
    const active = t >= on[i] - 0.15;
    el.style.borderColor = active ? 'rgba(43,217,123,.45)' : 'rgba(255,255,255,.10)';
    el.style.boxShadow = active ? '0 30px 70px rgba(0,0,0,.45), 0 0 0 1px rgba(43,217,123,.18) inset' : 'none';
    el.style.background = active
      ? 'linear-gradient(170deg,rgba(43,217,123,.10),rgba(255,255,255,.03))'
      : 'linear-gradient(170deg,rgba(255,255,255,.075),rgba(255,255,255,.03))';
  });

  const c = $('p-concl');
  if (c) setIn(c, u, at('WeSeek 只做一件事') - s.start, 0.8, 26);
}

/* ---------- 03 登录门禁 ---------- */
function renderAccount(t, s) {
  const u = t - s.start;
  setIn(document.querySelector('#s-account .kick'), u, 0.1, 0.7, 20);
  setIn(document.querySelector('#s-account h2'), u, 0.22, 0.8, 26);
  const p = easeOutCubic(prog(u, 0.25, 1.0));
  const w = $('a-win');
  if (w) {
    w.style.opacity = p.toFixed(3);
    w.style.transform = `translate3d(${(1 - p) * 90}px,${(1 - p) * 26}px,0)`;
  }
  const lis = document.querySelectorAll('#a-list li');
  const when = [0.9, at('注册只要邮箱') - s.start, at('退出登录会回到') - s.start];
  lis.forEach((li, i) => setIn(li, u, when[i], 0.7, 22));
}

/* ---------- 04 定位 ---------- */
function renderWhat(t, s) {
  const u = t - s.start;
  const p = easeOutCubic(prog(u, 0.15, 0.9));
  const w = $('w-win');
  if (w) {
    w.style.opacity = p.toFixed(3);
    w.style.transform = `translate3d(${(1 - p) * -70}px,0,0)`;
  }
  setIn(document.querySelector('#s-what .kick'), u, 0.3, 0.7, 20);
  setIn(document.querySelector('#s-what h2'), u, 0.42, 0.8, 24);

  countTo($('n1'), t, at('这台机器入库'), 1.2, 477);
  countTo($('n2'), t, at('图片 268'), 1.1, 6.5, (v) => v.toFixed(1));
  countTo($('n3'), t, at('其中 148'), 1.1, 148);
}

/* ---------- 05 探测 ---------- */
function renderDetect(t, s) {
  const u = t - s.start;
  setIn(document.querySelector('#s-detect .kick'), u, 0.1, 0.7, 20);
  setIn(document.querySelector('#s-detect h2'), u, 0.24, 0.8, 26);

  const t0 = at('先看你手动');
  const t2 = at('然后查系统');
  const when = [t0, t0 + 1.25, t2, t2 + 1.25];
  const nodes = ['d0', 'd1', 'd2', 'd3'].map($);
  let lit = 0;
  nodes.forEach((el, i) => {
    if (!el) return;
    const on = t >= when[i] - 0.12;
    if (on) lit = i + 1;
    setIn(el, u, when[i] - s.start, 0.6, 24);
    el.classList.toggle('on', on);
  });
  const line = $('d-line');
  if (line) {
    const stageW = [0, 8, 445, 889, 1333]; // 到第 N 个节点圆心的距离
    let wNow = 0;
    if (lit > 0) {
      const from = stageW[Math.max(0, lit - 1)];
      const to = stageW[lit];
      const f = easeOutCubic(prog(t - when[lit - 1], 0, 0.7));
      wNow = from + (to - from) * f;
    }
    line.style.width = wNow.toFixed(1) + 'px';
  }

  setIn($('d-note'), u, at('这台机器上，微信') - s.start, 0.8, 24);
}

/* ---------- 06 检索 ---------- */
function renderSearch(t, s) {
  const u = t - s.start;
  const p = easeOutCubic(prog(u, 0.12, 0.9));
  const w = $('q-win');
  if (w) {
    w.style.opacity = p.toFixed(3);
    w.style.transform = `translate3d(0,${(1 - p) * 40}px,0) scale(${(0.97 + 0.03 * p).toFixed(3)})`;
  }
  setIn($('q-c1'), u, at('搜闭环控制') - s.start, 0.7, 18, 20, 0.94);
  setIn($('q-c2'), u, at('中文按单字') - s.start, 0.7, 18, -20, 0.94);

  // 扫描光带：从"输入关键词"那两句开始扫一遍结果列表
  const scan = $('q-scan');
  if (scan) {
    const a = at('输入关键词回车') - s.start;
    const b = at('docx、pptx') - s.start;
    const q = prog(u, a, Math.max(1, b - a));
    if (u >= a && u <= b) {
      scan.style.opacity = (0.9 * Math.sin(Math.PI * q)).toFixed(3);
      scan.style.top = (200 + 560 * q).toFixed(0) + 'px';
    } else {
      scan.style.opacity = '0';
    }
  }
}

/* ---------- 07 详情 ---------- */
function renderDetail(t, s) {
  const u = t - s.start;
  const p = easeOutCubic(prog(u, 0.15, 0.9));
  const w = $('x-win');
  if (w) {
    w.style.opacity = p.toFixed(3);
    w.style.transform = `translate3d(${(1 - p) * 80}px,0,0)`;
  }
  setIn(document.querySelector('#s-detail .kick'), u, 0.2, 0.7, 20);
  setIn(document.querySelector('#s-detail h2'), u, 0.34, 0.8, 26);
  const lis = document.querySelectorAll('#x-list li');
  const when = [at('文档显示命中'), at('打开、定位'), at('勾选多条')].map((x) => x - s.start);
  lis.forEach((li, i) => setIn(li, u, when[i], 0.65, 20));
}

/* ---------- 08 图片与视频 ---------- */
function renderMedia(t, s) {
  const u = t - s.start;
  setIn(document.querySelector('#s-media .kick'), u, 0.1, 0.65, 18);
  setIn(document.querySelector('#s-media h2'), u, 0.22, 0.8, 22);
  const p1 = easeOutCubic(prog(u, 0.4, 0.9));
  const w1 = $('m-win1');
  if (w1) {
    w1.style.opacity = p1.toFixed(3);
    w1.style.transform = `translate3d(${(1 - p1) * -80}px,0,0) rotate(-1.2deg)`;
  }
  const t2 = at('解密后用 Windows') - s.start;
  const p2 = easeOutCubic(prog(u, t2 - 0.2, 0.9));
  const w2 = $('m-win2');
  if (w2) {
    w2.style.opacity = p2.toFixed(3);
    w2.style.transform = `translate3d(${(1 - p2) * 90}px,${(1 - p2) * 20}px,0)`;
  }
  setIn($('m-c1'), u, at('它支持微信') - s.start, 0.7, 18, -18, 0.95);
  setIn($('m-c2'), u, t2 + 0.4, 0.7, 18, 18, 0.95);
}

/* ---------- 09 重复文件 ---------- */
function renderDupes(t, s) {
  const u = t - s.start;
  const p = easeOutCubic(prog(u, 0.15, 0.9));
  const w = $('p-win');
  if (w) {
    w.style.opacity = p.toFixed(3);
    w.style.transform = `translate3d(${(1 - p) * 90}px,0,0)`;
  }
  const a = at('这台机器识别出 50 组');
  countTo($('p-50'), t, a, 1.0, 50);
  countTo($('p-33'), t, a + 0.7, 1.0, 33);
}

/* ---------- 10 隐私 ---------- */
function renderPrivacy(t, s) {
  const u = t - s.start;
  setIn(document.querySelector('#s-privacy .kick'), u, 0.1, 0.7, 20);
  setIn(document.querySelector('#s-privacy h2'), u, 0.24, 0.8, 26);
  const lis = document.querySelectorAll('#pv-list li');
  const when = [
    at('只读访问微信目录'),
    at('登录和检查更新需要联网'),
    at('不上传文件、文件名'),
    at('删掉索引目录'),
  ].map((x) => x - s.start);
  lis.forEach((li, i) => setIn(li, u, i === 0 ? 0.7 : when[Math.min(i, 3)] + (i > 3 ? 0.5 : 0), 0.65, 20));
  setIn($('pv-bd'), u, 0.9, 1.0, 24, 0, 0.94);
}

/* ---------- 11 结尾 ---------- */
function renderEnd(t, s) {
  const u = t - s.start;
  setIn($('e-logo'), u, 0.1, 0.8, 26, 0, 0.9);
  setIn($('e-h'), u, 0.3, 0.8, 30);
  setIn($('e-sub'), u, 0.55, 0.7, 22);
  setIn($('e-chips'), u, 0.85, 0.7, 20);
  setIn($('e-line'), u, at('链接放在简介') - s.start, 0.8, 22);
}

/* ---------- 入口 ---------- */
const mmss = (x) => {
  const m = Math.floor(x / 60);
  const ss = Math.floor(x % 60);
  return `${String(m).padStart(2, '0')}:${String(ss).padStart(2, '0')}`;
};

function render(t) {
  applyShell(t);
  $('prog').style.width = (c01(t / TL.total) * 100).toFixed(2) + '%';
  const pt = $('ptime');
  if (pt) pt.textContent = `${mmss(t)} / ${mmss(TL.total)}`;

  const near = (s) => t >= s.start - 1 && t <= s.end + 1;
  if (S.title && near(S.title)) renderTitle(t, S.title);
  if (S.pain && near(S.pain)) renderPain(t, S.pain);
  if (S.account && near(S.account)) renderAccount(t, S.account);
  if (S.what && near(S.what)) renderWhat(t, S.what);
  if (S.detect && near(S.detect)) renderDetect(t, S.detect);
  if (S.search && near(S.search)) renderSearch(t, S.search);
  if (S.detail && near(S.detail)) renderDetail(t, S.detail);
  if (S.media && near(S.media)) renderMedia(t, S.media);
  if (S.dupes && near(S.dupes)) renderDupes(t, S.dupes);
  if (S.privacy && near(S.privacy)) renderPrivacy(t, S.privacy);
  if (S.end && near(S.end)) renderEnd(t, S.end);
}

window.render = render;
render(0);
