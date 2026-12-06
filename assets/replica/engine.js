// 复刻原版式的排文引擎：把各条文字流（正文、边栏……）依次灌进预先定义好的文字框，
// 放不下就在某一行的行首断开，接到下一个框。在浏览器里跑（render.mjs 用 Chrome/Edge 打开页面），
// 排完设置 window.__layout = { done: true, report }，render.mjs 读报告、打印 PDF。
//
// 功能：
//   - 框间流动：段落、引文、列表跨框时按行断开（后半段加 class="cont"，不再缩进、不再首字下沉）；
//   - 标题不落栏底：h1/h3/h4、.byline、.keepnext 后面至少还要放得下两行正文，否则整个挪到下一框；
//   - 按组试行距：每组（一章或几章）在 [lhMin, lhMax] 里二分，找最大的、仍能让本组排进自己页面的行距；
//   - 章末平衡：跳到下一章之前的那一页（和全书最后一页），左右两栏同顶同高时重新分成等高两栏；
//   - 页底脚注：footnotes 为 true 时，先排一遍找出每页的注号，把注释排进本页的 N-<页码> 框，
//     按注释高度缩短本页可预留的文字框，再重排，最多 6 轮直到稳定；栏间竖线收到脚注上方；
//   - breakTo：某一段强制排到指定页码；
//   - top：章标题要求从指定框的框顶开始，前一章溢出到这里就报错（并估算溢出几行）。
//
// ── window.BOOK 数据格式（build_template.py 生成）──────────────────────────────────
// frames      { 框id: { page, x, w, top, bottom, reservable, box } }，单位 mm。
//               例 "p5.L": { page: 5, x: 9.9, w: 58.85, top: 63.3, bottom: 192.4, reservable: true }
//               x、w 只给 build 生成 HTML 用；引擎用 page、top、bottom、reservable（build 另写的 flow、cls 引擎不看）。
//               reservable：本页有脚注时这个框的底边可以上移给脚注让位（边栏框、照片旁的栏设 false）。
//               两栏页的框要命名为 p<页码>.L / p<页码>.R，章末平衡按这个名字找左右栏。
// frameOrder  { 流名: [框id, …] }，每条文字流依次使用的框。例 { main: ["p3.L","p3.R","p4.L",…], box1: ["p4.B"] }
// flows       { 流名: [块, …] }，块 = { id, html, grp?, start?, top?, breakTo? }
//               id     块的唯一编号，如 "02-b014"（章号-锚点号），报错时用它定位；
//               html   一个元素的 HTML，如 '<p class="dropcap">……</p>'、'<h1>引言</h1>'；
//               grp    行距组号（0 起），同组的块用同一个行距；边栏块不给（用 CSS 里的固定行距）；
//               start  章标题块：这一章从哪个框开始，如 "p13.L"（前文没排到那里就跳过去）；
//               top    true 表示必须从 start 框的框顶开始（原书新章另起一栏/一页）；
//               breakTo 页码：这一块排到第 N 页（前面空着也跳过去）。
// notes       { 注号: 注释 HTML }，全书连续编号，如 { "1": "又称……" }；正文里注号写成
//               <sup class="fn" data-n="1">1</sup>。
// footnotes   true：注释排在页底（阅读版的读者注）；false：不排页底（完整版注释放书后，build 另做一条 endnotes 流）。
// groupStarts [块id, …]，每个行距组第一块的 id，第 g 组从 groupStarts[g] 开始。不给就不试行距。
// textBottom  版心底边（mm），脚注从这里往上让位。
// bodyPt      正文字号（pt），默认 9.2；要和 style.css 的 --body-pt 一致。只用来估算行高。
// lhMin/lhMax 行距倍数范围，默认 1.66 / 1.82。中文比英文短，范围太宽相邻两章疏密看得出来。
// keepMm      标题下面至少要留多高（mm）才允许排在这个框里，默认约两行正文。
//
// 页面结构要求：每个框是 <div class="frame" id="F-<框id>"><div class="flow"></div></div>，
// 每页的脚注框是 <div class="notes" id="N-<页码>">，栏间竖线是 section.page 里的 .rule-v。
// 页面里有 id="layout-report" 的元素时，报告也写进去（直接在浏览器里看）。
//
// 报告 report：errors（溢出、放不下，必须为 0）、warnings、frames（每框填充率 %）、
// leading（每组行距）、notesByPage、balanced（做了章末平衡的页）、lastFrame、overflow、passes。
(function () {
  const PX = 96 / 25.4;               // 1mm = PX px
  const B = window.BOOK;
  const report = { errors: [], warnings: [], frames: {}, notesByPage: {}, passes: 0 };
  const BODY_PT = B.bodyPt || 9.2;
  const LH_MIN = B.lhMin || 1.66, LH_MAX = B.lhMax || 1.82;
  const LINE_MM = BODY_PT * LH_MIN / 72 * 25.4;   // 最小行距下一行正文的高度（mm），9.2pt 时约 5.39
  const KEEP_MM = B.keepMm || 2.04 * LINE_MM;      // 标题下面至少要留的高度：两行正文加一点余量（9.2pt 时约 11mm）

  function frameEl(id) { return document.getElementById("F-" + id); }
  function flowOf(f) { return f.querySelector(".flow"); }
  function fits(f) { return flowOf(f).offsetHeight <= f.clientHeight + 0.6; }

  const LH = {};                      // 每组（一章或几章）的行距倍数，排版时自动试出
  function makeEl(block) {
    const t = document.createElement("template");
    t.innerHTML = block.html.trim();
    const el = t.content.firstElementChild;
    el.dataset.bid = block.id;
    if (block.grp !== undefined && LH[block.grp]) el.style.setProperty("--lh", LH[block.grp]);
    return el;
  }

  // 找出第一行越过框底的位置，在那一行的行首把元素拆成两半；返回剩下的那半（已从框里拿掉），
  // 一行都放不下时返回 "none"。
  function split(el, f) {
    const limit = f.getBoundingClientRect().top + f.clientHeight + 0.5;
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    const r = document.createRange();
    let lineTop = null, lineStart = null, first = null, cut = null;
    outer: while (walker.nextNode()) {
      const n = walker.currentNode;
      for (let i = 0; i < n.length; i++) {
        if (/\s/.test(n.data[i])) continue;
        r.setStart(n, i); r.setEnd(n, i + 1);
        const rects = r.getClientRects();
        if (!rects.length) continue;
        const rc = rects[rects.length - 1];
        if (first === null) first = { n, i };
        if (lineTop === null || rc.top > lineTop + 3) { lineTop = rc.top; lineStart = { n, i }; }
        if (rc.bottom > limit) { cut = lineStart; break outer; }
      }
    }
    if (!cut) return null;                                   // 其实放得下
    if (cut.n === first.n && cut.i === first.i) return "none"; // 第一行就放不下
    const rr = document.createRange();
    rr.setStart(el, 0);
    rr.setEnd(cut.n, cut.i);
    const frag = rr.extractContents();
    const head = el.cloneNode(false);
    head.appendChild(frag);
    el.parentNode.insertBefore(head, el);
    el.remove();
    el.classList.add("cont");
    el.classList.remove("dropcap");
    // 拆开的引文块：剩下那半的第一段不缩进
    return el;
  }

  function isKeepWithNext(el) {
    return /^(H1|H3|H4)$/.test(el.tagName) || el.classList.contains("byline") || el.classList.contains("keepnext");
  }

  function layoutOnce(reserve) {
    // 复位
    for (const id of Object.keys(B.frames)) {
      const f = frameEl(id), spec = B.frames[id];
      let bottom = spec.bottom;
      const res = reserve[spec.page] || 0;
      if (res && spec.reservable && bottom > B.textBottom - res) bottom = B.textBottom - res;
      f.style.top = spec.top + "mm";
      f.style.height = Math.max(0, bottom - spec.top) + "mm";
      flowOf(f).innerHTML = "";
    }
    const errors = [];
    for (const [flowName, blocks] of Object.entries(B.flows)) {
      const frames = B.frameOrder[flowName];
      const jumpedFrom = [];
      let fi = 0;
      for (const block of blocks) {
        if (block.start) {
          const t = frames.indexOf(block.start);
          if (t < 0) errors.push(`${block.id}: 起始框 ${block.start} 不在 ${flowName} 里`);
          else if (fi < t) { jumpedFrom.push(frames[fi]); fi = t; }
          else if (fi > t) errors.push(`${block.id}: 应从 ${block.start} 开始，但前文已排到 ${frames[fi]}（前一章放不下）`);
          else if (block.top) {
            const fl = flowOf(frameEl(frames[t]));
            if (fl.children.length) {
              const lines = Math.round(fl.offsetHeight / (LINE_MM * PX));
              errors.push(`${block.id}: 应从 ${block.start} 框顶开始，前一章溢出约 ${lines} 行到这里`);
              report.overflow = report.overflow || {};
              report.overflow[block.id] = lines;
            }
          }
        }
        // 指定换页：这一段要排到第 breakTo 页（如最后一章结尾几段照原书排在第 30 页）
        if (block.breakTo) {
          const before = fi;
          while (fi < frames.length - 1 && B.frames[frames[fi]].page < block.breakTo) fi++;
          if (fi !== before) jumpedFrom.push(frames[before]);
        }
        let el = makeEl(block);
        let guard = 0;
        while (true) {
          if (++guard > 60) { errors.push(`${block.id}: 死循环`); break; }
          if (fi >= frames.length) { errors.push(`${flowName} 溢出：${block.id} 起放不下（最后一个框 ${frames[frames.length - 1]}）`); break; }
          const f = frameEl(frames[fi]);
          const fl = flowOf(f);
          fl.appendChild(el);
          if (fits(f)) {
            // 标题不能落在框底：后面至少要能再放两行正文
            if (isKeepWithNext(el) && fl.children.length > 1 &&
                fl.offsetHeight + KEEP_MM * PX > f.clientHeight) {
              el.remove(); fi++; continue;
            }
            break;
          }
          const splittable = /^(P|BLOCKQUOTE|LI|UL)$/.test(el.tagName) && !el.classList.contains("nosplit");
          if (splittable) {
            let rest = split(el, f);
            if (rest === "none") { el.remove(); if (!fl.children.length) { errors.push(`${block.id}: 框 ${frames[fi]} 连一行都放不下`); } fi++; continue; }
            if (rest === null) break;
            // 拆完再确认一次；还超就再往前退一行
            let k = 0;
            while (!fits(f) && k < 4) {
              const head = fl.lastElementChild;
              const rest2 = split(head, f);
              if (rest2 === "none" || rest2 === null) break;
              // rest2 是 head 的后半：把它和 rest 合并（rest2 在前）
              while (rest2.lastChild) rest.insertBefore(rest2.lastChild, rest.firstChild);
              k++;
            }
            el = rest; fi++; continue;
          }
          el.remove();
          if (!fl.children.length) { errors.push(`${block.id}: 比框 ${frames[fi]} 还高`); fl.appendChild(el); break; }
          fi++;
        }
      }
      report.lastFrame = report.lastFrame || {};
      report.lastFrame[flowName] = frames[Math.min(fi, frames.length - 1)];
      if (flowName === "main") {
        jumpedFrom.push(frames[Math.min(fi, frames.length - 1)]);   // 全书最后一页也平衡
        report.balanced = [];
        for (const fid of jumpedFrom) balancePage(B.frames[fid].page, report.balanced);
      }
    }
    return errors;
  }

  // 章末平衡：这一页左右两栏同高、同顶时，把内容重新分成两栏等高
  function mergeInto(a, b) {
    while (b.firstChild) {
      const x = b.firstChild, y = a.lastChild;
      if (y && x.nodeType === 1 && y.nodeType === 1 && x.tagName === "P" && y.tagName === "P") {
        mergeInto(y, x); x.remove();
      } else a.appendChild(x);
    }
  }
  function balancePage(page, log) {
    const Lid = `p${page}.L`, Rid = `p${page}.R`;
    const sL = B.frames[Lid], sR = B.frames[Rid];
    if (!sL || !sR || Math.abs(sL.top - sR.top) > .1) return;
    const L = frameEl(Lid), R = frameEl(Rid);
    if (Math.abs(L.clientHeight - R.clientHeight) > 2) return;
    const fl = flowOf(L), fr = flowOf(R);
    if (!fl.children.length) return;
    if (fr.offsetHeight >= fl.offsetHeight - 6) return;          // 已经差不多平了
    const rk = [...fr.children];
    if (rk.length && rk[0].classList.contains("cont") && fl.lastElementChild &&
        rk[0].dataset.bid === fl.lastElementChild.dataset.bid) {
      mergeInto(fl.lastElementChild, rk[0]); rk[0].remove();
    }
    for (const c of [...fr.children]) fl.appendChild(c);
    const full = L.clientHeight;
    const total = fl.offsetHeight;
    const line = parseFloat(getComputedStyle(fl.firstElementChild).lineHeight) || (LINE_MM * PX);
    const h = Math.min(full, Math.ceil(total / 2 / line) * line + 2);
    L.style.height = h + "px";
    const els = [...fl.children];
    fl.innerHTML = "";
    let target = L;
    for (let el of els) {
      flowOf(target).appendChild(el);
      if (target === L && !fits(L)) {
        const rest = split(el, L);
        if (rest === "none") { el.remove(); target = R; flowOf(R).appendChild(el); continue; }
        if (rest && rest !== "none") { target = R; flowOf(R).appendChild(rest); }
      }
    }
    log.push(page);
  }

  function collectNotes() {
    const byPage = {};
    document.querySelectorAll(".frame sup.fn").forEach(s => {
      const f = s.closest(".frame");
      const page = B.frames[f.id.slice(2)].page;
      (byPage[page] = byPage[page] || []);
      const n = s.dataset.n;
      if (!byPage[page].includes(n)) byPage[page].push(n);
    });
    return byPage;
  }

  function fillNotes(byPage) {
    const reserve = {};
    document.querySelectorAll(".notes").forEach(n => { n.innerHTML = ""; n.style.display = "none"; });
    for (const [page, nums] of Object.entries(byPage)) {
      const box = document.getElementById("N-" + page);
      if (!box) continue;
      box.style.display = "block";
      box.innerHTML = nums.map(n => `<p><span class="num">${n}.</span> ${B.notes[n]}</p>`).join("");
      reserve[page] = box.offsetHeight / PX + 2.2;
      // 栏间竖线收到脚注上方，免得穿过脚注
      const sec = box.closest(".page");
      sec.querySelectorAll(".rule-v").forEach(r => {
        if (!r.dataset.h0) r.dataset.h0 = r.style.height;
        r.style.height = r.dataset.h0;
        const limit = box.offsetTop - 2.5 * PX;
        if (r.offsetTop + r.offsetHeight > limit) r.style.height = Math.max(0, limit - r.offsetTop) + "px";
      });
    }
    return reserve;
  }

  // 逐组试行距：在 [LH_MIN, LH_MAX] 里找最大的、仍能让这一组排进自己页面的行距（范围见文件头 lhMin/lhMax）
  function groupFits(g, reserve) {
    const errs = layoutOnce(reserve);
    const nextStart = (B.groupStarts || [])[g + 1];
    return !errs.some(e => (nextStart && e.startsWith(nextStart + ":")) || (!nextStart && e.includes("溢出")));
  }
  function fitLeading(reserve) {
    const n = (B.groupStarts || []).length;
    for (let g = 0; g < n; g++) LH[g] = LH_MIN;
    for (let g = 0; g < n; g++) {
      LH[g] = LH_MAX;
      if (groupFits(g, reserve)) continue;
      let lo = LH_MIN, hi = LH_MAX;
      LH[g] = lo;
      if (!groupFits(g, reserve)) { report.warnings.push(`第 ${g} 组在最小行距下仍放不下`); continue; }
      for (let k = 0; k < 6; k++) {
        const mid = (lo + hi) / 2;
        LH[g] = mid;
        if (groupFits(g, reserve)) lo = mid; else hi = mid;
      }
      LH[g] = Math.floor(lo * 1000) / 1000;
    }
    report.leading = { ...LH };
  }

  async function run() {
    await document.fonts.ready;
    let reserve = {};
    let errors = [];
    if (B.footnotes) { layoutOnce(reserve); reserve = fillNotes(collectNotes()); }
    fitLeading(reserve);
    for (let pass = 0; pass < 6; pass++) {
      errors = layoutOnce(reserve);
      if (!B.footnotes) { report.passes = 1; break; }   // 完整版注释在书后，不排页底脚注
      const byPage = collectNotes();
      const next = fillNotes(byPage);
      report.passes = pass + 1;
      report.notesByPage = byPage;
      const same = JSON.stringify(Object.keys(next).sort().map(k => [k, Math.round(next[k] * 4)])) ===
                   JSON.stringify(Object.keys(reserve).sort().map(k => [k, Math.round(reserve[k] * 4)]));
      reserve = next;
      if (same) break;
    }
    report.errors = errors;
    // 每个框的填充率（看哪里空得太多）
    for (const id of Object.keys(B.frames)) {
      const f = frameEl(id);
      const h = f.clientHeight;
      report.frames[id] = h ? Math.round(100 * flowOf(f).offsetHeight / h) : 0;
    }
    window.__layout = { done: true, report };
    const box = document.getElementById("layout-report");
    if (box) box.textContent = JSON.stringify(report, null, 1);
  }
  window.addEventListener("load", run);
})();
