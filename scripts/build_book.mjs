#!/usr/bin/env node
// 把 zh/*.md 合成单文件 HTML 和带目录、书签的 PDF。
// 用法：node build_book.mjs <项目目录>           出两份 PDF：带注释的完整版和无注释阅读版
//       node build_book.mjs <项目目录> --full    只出完整版（调版面时省时间）
//       node build_book.mjs <项目目录> --reading 只出阅读版
//       加 --theme <名字> 换样式（assets/themes/*.css，或项目的 themes/*.css；default 是原来的版式）。定下来后写进 project.json 的 build.theme
//       加 --sample 04,06 只排这几章出样张（build/样张_*.pdf），几秒一份，挑样式用
// 环境变量：BROWSER_PATH、PYTHON、NODE_PATH、CODEX_RUNTIME_DIR、BOOK_FONT_DIR、BOOK_NO_FONT_SUBSET。
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { createHash } from 'node:crypto';
import { createRequire } from 'node:module';
import { fileURLToPath, pathToFileURL } from 'node:url';

const scriptDir = path.dirname(fileURLToPath(import.meta.url));
const skillDir = path.resolve(scriptDir, '..');
const args = process.argv.slice(2);
const fullOnly = args.includes('--full');
const reading = args.includes('--reading') && !fullOnly;
const option = name => { const i = args.indexOf(name); return i < 0 ? null : args.splice(i, 2)[1] || fail(`${name} 后面要写值`); };
const themeArg = option('--theme');
const sample = option('--sample')?.split(',').map(s => s.trim()).filter(Boolean) || null;
const passThrough = [...(themeArg ? ['--theme', themeArg] : []), ...(sample ? ['--sample', sample.join(',')] : [])];
const projectArg = args.find(a => !a.startsWith('--'));
if (!projectArg) fail('用法：node build_book.mjs <项目目录> [--full | --reading] [--theme 名字] [--sample 章前缀,章前缀]');
const root = path.resolve(projectArg);
if (!reading && !fullOnly) {
  // 默认交付两份 PDF，各跑一遍，任何一份失败都算失败。
  const results = ['--full', '--reading'].map(flag =>
    spawnSync(process.execPath, [process.argv[1], root, flag, ...passThrough], { stdio: 'inherit' }).status);
  if (results.some(code => code !== 0)) {
    console.error(`有版本没有通过：完整版退出码 ${results[0]}，阅读版退出码 ${results[1]}`);
    process.exit(1);
  }
  console.log('两份 PDF 都已生成并通过校验：完整版和阅读版。');
  process.exit(0);
}
const projectPath = path.join(root, 'project.json');
if (!fs.existsSync(projectPath)) fail(`找不到 ${projectPath}`);
const project = JSON.parse(fs.readFileSync(projectPath, 'utf8').replace(/^﻿/, ''));
const build = project.build || {};
// ---------- 样式 ----------
// 样式文件开头的注释里写 running / opener / discussion / feature-index 四个开关，见 references/assembly.md。没选样式时，版式和标记与以前完全一样。
const themeName = themeArg || build.theme || 'default';
let theme = null;
if (themeName !== 'default') {
  const file = [path.join(root, 'themes', `${themeName}.css`), path.join(skillDir, 'assets/themes', `${themeName}.css`)].find(p => fs.existsSync(p));
  if (!file) fail(`没有样式 ${themeName}。现有：default、${fs.readdirSync(path.join(skillDir, 'assets/themes')).map(n => n.replace(/\.css$/, '')).join('、')}`);
  const css = fs.readFileSync(file, 'utf8');
  const flag = name => css.match(new RegExp(`^\\s*(?:/\\*\\s*)?${name}:\\s*([\\w-]+)`, 'm'))?.[1];
  theme = { name: themeName, css, running: flag('running'), openerPage: flag('opener') === 'page', discussionPage: flag('discussion') === 'page', featureIndex: flag('feature-index') === 'page' };
}
// ---------- 成品语言 ----------
// 默认出中文书。project.json 的 target_lang 以 en 开头时出英文书：译稿放 build.text_dir（默认 en/），注释区标题写 “## Notes”，
// 章标题写 “# Chapter 1 Title”，书名、副标题、作者写 title_en、subtitle_en、author_en；稿子里用直引号，排版时换成弯引号。
const english = /^en\b/i.test(project.target_lang || '');
const L = english ? {
  htmlLang: project.target_lang, textDir: build.text_dir || 'en', notes: 'Notes', notesFull: 'Notes', contents: 'Contents', cover: 'Cover', back: 'Back cover',
  readingSuffix: '_Reading', readingTitle: s => `${s} (Reading Edition)`, subject: 'English translation', subjectReading: 'English translation (reading edition)',
  rights: 'Copyright in the original work belongs to its authors and rights holders.', backTo: 'Back to the text', number: n => `Chapter ${n}`,
  srcOpen: ' (', srcJoin: ', ', srcClose: ')', wide: '  ', wide2: '    ',
} : {
  htmlLang: 'zh-Hans', textDir: build.text_dir || 'zh', notes: '注释', notesFull: '注释与引用', contents: '目录', cover: '封面', back: '封底',
  readingSuffix: '_阅读版', readingTitle: s => `${s}（阅读版）`, subject: '中文译本', subjectReading: '中文译本（阅读版）',
  rights: '原书版权归原作者及权利方所有。', backTo: '回到正文', number: n => `第${n}章`,
  srcOpen: '（', srcJoin: '，', srcClose: '）', wide: '　', wide2: '　　',
};
// 章首首字放大（英文书的惯例）：build.drop_cap 填放大几行（2 或 3），不填就没有。只放大各章真正的第一段；
// 没有章号的篇目（序言等）要放大，把文件前缀写进 build.drop_cap_sections
const dropLines = Number(build.drop_cap) || 0, dropMissed = [];
if (dropLines && !(Number.isInteger(dropLines) && dropLines >= 2 && dropLines <= 5)) fail('build.drop_cap 要填 2 到 5 之间的整数');
const DROP_CSS = !dropLines ? '' : `
.chapter-body p.drop-cap{text-indent:0;orphans:${dropLines + 1}}
.chapter-body p.drop-cap::first-letter{initial-letter:${dropLines};font-family:var(--serif,serif);font-weight:400;color:var(--accent,currentColor);margin-right:.12em}`;
function dropCap(body, c) {
  if (!dropLines || !(c.number || (build.drop_cap_sections || []).some(p => c.file.startsWith(p)))) return body;
  // 跳过前面的讨论题框和小标题；紧接着的必须是以字母开头的普通段落（引文、插图、数字开头的不放大）
  let done = false;
  const out = body.replace(/^((?:\s|<section class="discussion[\s\S]*?<\/section>|<h[23][^>]*>[\s\S]*?<\/h[23]>)*)<p>(?=(?:<(?:em|strong)>)?[“‘"']?\p{L})/u, (m, lead) => { done = true; return `${lead}<p class="drop-cap">`; });
  if (!done) dropMissed.push(c.number || c.shortTitle);
  return out;
}
const target = { title: english ? project.title_en : project.title_zh, subtitle: english ? project.subtitle_en : project.subtitle_zh, author: english ? project.author_en : project.author_zh };
// 直引号换弯引号：看前一个字符（跳过 * 和 _）是不是空白、开括号或破折号
const curly = s => s.replace(/["']/g, (q, i) => {
  let j = i - 1; while (j >= 0 && /[*_]/.test(s[j])) j--;
  const open = j < 0 || /[\s(\[{\u2014\u2013\/\u201c\u2018]/.test(s[j]) || (/["']/.test(s[j]) && s[j] !== q && (j === 0 || /[\s(\[]/.test(s[j - 1])));
  return q === '"' ? (open ? '\u201c' : '\u201d') : open && !/^\d0s\b/.test(s.slice(i + 1)) ? '\u2018' : '\u2019';
});
const structure = build.structure || {}; // {"discussion": "一起讨论", "feature": "深入了解", "source": "资料来源"}
const home = process.env.USERPROFILE || process.env.HOME || '';
const codexRuntime = process.env.CODEX_RUNTIME_DIR || path.join(home, '.cache/codex-runtimes/codex-primary-runtime/dependencies');
const require = createRequire(import.meta.url);

function fail(message) {
  console.error(message);
  process.exit(1);
}

const environment = {};
async function dependency(name) {
  // 依次找：项目目录、NODE_PATH、脚本目录、Codex 运行环境。
  const dirs = [root, ...(process.env.NODE_PATH || '').split(path.delimiter).filter(Boolean), scriptDir, path.join(codexRuntime, 'node/node_modules')];
  for (const dir of dirs) {
    try {
      const resolved = require.resolve(name, { paths: [dir] });
      environment[name] = resolved;
      return await import(pathToFileURL(resolved).href);
    } catch { /* 下一个 */ }
  }
  fail(`缺少依赖 ${name}。在项目目录运行 npm install marked@17.0.5 playwright@1.62.1，或设置 NODE_PATH。`);
}

function findPython(modules) {
  const candidates = [process.env.PYTHON, path.join(codexRuntime, 'python/python.exe'), path.join(codexRuntime, 'python/bin/python3')]
    .filter(c => c && fs.existsSync(c)).map(c => [c]);
  for (const c of [...candidates, ['py', '-3'], ['python3'], ['python']]) {
    const r = spawnSync(c[0], [...c.slice(1), '-c', `import ${modules}`], { encoding: 'utf8' });
    if (r.status === 0) return c;
  }
  return null;
}

function findBrowser() {
  if (process.env.BROWSER_PATH) return process.env.BROWSER_PATH;
  const list = [
    path.join(process.env.ProgramFiles || '', 'Google/Chrome/Application/chrome.exe'),
    path.join(process.env['ProgramFiles(x86)'] || '', 'Google/Chrome/Application/chrome.exe'),
    path.join(process.env['ProgramFiles(x86)'] || '', 'Microsoft/Edge/Application/msedge.exe'),
    path.join(process.env.ProgramFiles || '', 'Microsoft/Edge/Application/msedge.exe'),
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/usr/bin/google-chrome', '/usr/bin/chromium', '/usr/bin/chromium-browser',
  ];
  return list.find(p => p && fs.existsSync(p));
}

const python = findPython('pypdf');
if (!python) fail('找不到装了 pypdf 的 Python。运行 python -m pip install pypdf，或设置 PYTHON。');
environment.pypdfPython = python.join(' ');
function runPython(pyArgs) {
  const r = spawnSync(python[0], [...python.slice(1), path.join(scriptDir, 'pdf_finalize.py'), ...pyArgs],
    { cwd: root, encoding: 'utf8', maxBuffer: 64 * 1024 * 1024, env: { ...process.env, PYTHONIOENCODING: 'utf-8' } });
  if (r.status !== 0) throw new Error(`PDF 处理失败：${r.stdout}\n${r.stderr}`);
  return JSON.parse(r.stdout);
}

const { marked } = await dependency('marked');
const playwrightModule = await dependency('playwright');
const { chromium } = playwrightModule.default || playwrightModule;
marked.setOptions({ gfm: true, breaks: false });

const outDir = path.join(root, 'build');
const tempDir = path.join(outDir, 'tmp');
fs.mkdirSync(tempDir, { recursive: true });

const escapeHtml = s => String(s).replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;');
const PENDING = '【原文待核】';
const NOTES_HEADING = english ? /^##\s+Notes\s*$/m : /^##\s+注释与引用\s*$/m;
const NOTE_REF = /\\?\[(\d+)\\?\](?!\()|〔(\d+)〕/g;

// ---------- 读章节 ----------
const zhDir = path.join(root, L.textDir);
const removedEchoes = [];
const chapterFiles = fs.readdirSync(zhDir).filter(n => n.endsWith('.md')).sort();
if (!chapterFiles.length) fail(`${zhDir} 里没有章节`);
// 全书中文 MD 随成品保留。合并文件有人工修改还没写回时，merge 会拒绝，这里就停下，免得用旧稿出书。
// 出样张时不合并：几种样式常常同时跑，会抢着写合并文件
const mergeRun = sample || english ? { status: 0 } : spawnSync(python[0], [...python.slice(1), path.join(scriptDir, 'booktool.py'), 'merge', root],
  { encoding: 'utf8', env: { ...process.env, PYTHONIOENCODING: 'utf-8' } });
if (mergeRun.status !== 0) fail(`${mergeRun.stdout}${mergeRun.stderr}`);
const titleKey = s => s.replace(/^#{1,6}\s*/, '').replace(/^第\s*[\d一二三四五六七八九十百]+\s*章\s*/, '').replace(/^\d+\s*[.、．]\s*/, '').replace(/\s+/g, '').trim();
// build.reading_source_names：这些文件（文件名前缀）里的原文括注，阅读版也显示，比如推荐书目，没有原文书名找不到书
const showSource = file => (build.reading_source_names || []).some(p => file.startsWith(p));
// 索引页码两版不同：MD 里写 {{索引:N}}，页码放在 build/index_pages[_阅读版].json（项目自己的脚本算），没有这个文件就留空
const indexPath = path.join(root, `build/index_pages${reading ? L.readingSuffix : ''}.json`);
const indexPages = fs.existsSync(indexPath) ? JSON.parse(fs.readFileSync(indexPath, 'utf8')) : {};
const indexRefs = n => (indexPages[n] || '').replace(/\d+/g, p => `<a class="ixp" href="ixp:${p}">${p}</a>`);
const chapters = chapterFiles.map((file, index) => {
  const bytes = fs.readFileSync(path.join(zhDir, file));
  const raw = (english ? curly : s => s)(bytes.toString('utf8').replace(/^﻿/, '').replace(/\r\n?/g, '\n')).replace(/^<!--b\d+(?:\s+p\.[^\s>]+)?-->[ \t]*\n?/gm, '')
    // 译名后的 <!--原文：김구-->：完整版印成“（김구）”，后面本来就有括注的并在一起（“（김구，1876—1949）”）；阅读版不显示
    .replace(english ? /<!--\s*原文[:：]\s*([^>]*?)\s*-->( \()?/g : /<!--\s*原文[:：]\s*([^>]*?)\s*-->(（)?/g, (m, src, paren = '') => reading && !showSource(file) ? paren : `${L.srcOpen}<span class="src-name"${/^[a-z]{2}$/.test(project.source_lang || '') ? ` lang="${project.source_lang}"` : ''}>${src}</span>${paren ? L.srcJoin : L.srcClose}`)
    .replace(/\{\{索引:(\d+)\}\}/g, (m, n) => indexRefs(n));
  const heading = raw.match(/^\s*#\s+([^\n]+)\n?/);
  if (!heading) throw new Error(`${file} 开头没有一级标题`);
  const title = heading[1].trim();
  let body = raw.slice(heading[0].length).trimStart();
  // 只在排版层去掉和主标题重复的旧标题行，不改 MD。
  while (body && titleKey(body.split('\n')[0]) === titleKey(title)) {
    removedEchoes.push({ file, text: body.split('\n')[0] });
    body = body.slice(body.indexOf('\n') < 0 ? body.length : body.indexOf('\n') + 1).trimStart();
  }
  if (/^#\s+/m.test(body)) throw new Error(`${file} 里有多余的一级标题`);
  const cm = title.match(english ? /^Chapter\s+(\d+)[:.]?\s+(.*)$/ : /^第\s*([\d一二三四五六七八九十百]+)\s*章\s*(.*)$/);
  return {
    file, id: `sec-${index + 1}`, title, shortTitle: cm?.[2] || title, number: cm ? L.number(cm[1]) : '', n: cm?.[1] || '',
    kind: cm ? 'chapter' : 'frontmatter', body, sha256: createHash('sha256').update(bytes).digest('hex'),
  };
});

// 译者自己写的说明页：标题要完全相同才算，作者自己的“读者说明”等不受影响。booktool.py 里有同一份清单
const TRANSLATOR_TITLE = /^(译者(说明|前言|序|序言|的话|附记|后记|导言|按语)|译后记|译序|译本说明|翻译说明|校译说明|校注说明|校者说明)$/;
const byTranslator = c => TRANSLATOR_TITLE.test(c.title);

// ---------- 与台账核对 ----------
// 译者说明里解释【原文待核】是什么意思，不算待核
const translatorFiles = new Set(chapters.filter(byTranslator).map(c => c.file));
const pendingTotal = chapters.filter(c => !byTranslator(c)).reduce((n, c) => n + c.body.split(PENDING).length - 1, 0);
const ledgerPath = path.join(root, 'audit/citations.json');
let audit = null;
if (fs.existsSync(ledgerPath)) {
  const ledger = JSON.parse(fs.readFileSync(ledgerPath, 'utf8').replace(/^﻿/, ''));
  const records = ledger.records || [];
  const expected = records.filter(r => !translatorFiles.has(r.file)).reduce((n, r) => n + (['partial', 'searched_unresolved'].includes(r.status) || (r.status === 'not_reviewed' && r.has_marker) ? (r.markers ?? 1) : 0), 0);
  if (records.length && expected !== pendingTotal) throw new Error(`台账应有 ${expected} 处待核，正文有 ${pendingTotal} 处。先运行 audit-check。`);
  const counts = {};
  for (const r of records) counts[r.status] = (counts[r.status] || 0) + 1;
  audit = { round: ledger.round, records: records.length, statuses: counts };
}

// ---------- 阅读版去掉译者写的说明 ----------
// 译者说明见上面的 byTranslator。其他文件写进 build.reading_exclude（文件名前缀或标题）。
const readingExcluded = [];
if (reading) {
  const extra = build.reading_exclude || [];
  for (let i = chapters.length - 1; i >= 0; i--) {
    const c = chapters[i];
    if (byTranslator(c) || extra.some(x => c.file.startsWith(x) || c.title === x)) {
      readingExcluded.unshift(c.file);
      chapters.splice(i, 1);
    }
  }
  if (!chapters.length) throw new Error('阅读版没有剩下任何章节，检查 build.reading_exclude');
}

if (sample) {
  for (let i = chapters.length - 1; i >= 0; i--) if (!sample.some(x => chapters[i].file.startsWith(x))) chapters.splice(i, 1);
  if (!chapters.length) fail(`--sample 没有对上任何章节：${sample.join('、')}`);
}

// ---------- 渲染章节 ----------
const expectBlocks = [];
const noteCrossRefs = [];
const markBeforePunct = [];
// 每段 Markdown 另渲染一份，供下面查符号残留。转义写出的 \* \_ \` \# 等是有意印出的符号，这一份里换成全角，不算残留。
const LITERAL_MARKS = { '*': '＊', '_': '＿', '`': '｀', '#': '＃', '[': '［', ']': '］', '(': '（', ')': '）' };
const markLiteral = token => { if (token.type === 'escape' && LITERAL_MARKS[token.text]) token.text = LITERAL_MARKS[token.text]; };
const residueSources = [];
function md(src, file, part, inline = false) {
  const parse = inline ? marked.parseInline : marked.parse;
  residueSources.push({ file, part, html: parse(src, { walkTokens: markLiteral }) });
  return parse(src);
}
// 注释双向链接：正文注号跳到注释，注释条首的序号跳回正文注号所在处。
const backNumber = (id, n) => `<a class="note-num" href="#ref-${id}-${n}" title="${L.backTo}">${n}.</a>`;
// 注释里“详见第5章”“参见本书第3章”这类互见，链到那一章
const chapterByNumber = new Map(chapters.filter(c => c.number).map(c => [c.n, c.id]));
const linkChapters = english
  ? html => html.replace(/\s*—(Trans\.)/g, ' <span class="note-by">—$1</span>').replace(/\bChapter (\d+)\b/g, (m, n) => chapterByNumber.has(n) ? `<a class="xref" href="#${chapterByNumber.get(n)}">${m}</a>` : m)
  : html => html.replace(/——(译者注|校注|编者注|原注)(?=[。]?\s*(?:<|$))/g, '<span class="note-by">——$1</span>').replace(/((?:详见|参见|参看|另见|见)(?:本书)?)第\s*(\d+|[一二三四五六七八九十]+)\s*章/g,
  (m, lead, n) => chapterByNumber.has(n) ? `${lead}<a class="xref" href="#${chapterByNumber.get(n)}">第${n}章</a>` : m);
// 正文里“►深入了解：某文”的互见，链到同一章里那篇短文
const escapeRegExp = s => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
const bare = html => html.replace(/<a class="note-ref"[\s\S]*?<\/a>/g, '').replace(/<[^>]+>/g, '').replace(/\u2060/g, '').trim();
const unlinkedFeatures = [];
function linkFeatures(body, c) {
  if (!structure.feature) return body;
  const ids = new Map();
  body = body.replace(/<h2>([\s\S]*?)<\/h2>/g, (m, inner) => {
    if (!bare(inner).startsWith(structure.feature)) return m;
    const id = `feature-${c.id}-${ids.size + 1}`;
    ids.set(bare(inner), id);
    return `<h2 id="${id}">${inner}</h2>`;
  });
  return body.replace(/►\s*([^<）)]+)/g, (m, name) => {
    // 原书的互见常用简称（“全泰壹”指《全泰壹，韩国工人永远的明灯》），只对上一篇开头时也算
    const starts = [...ids.keys()].filter(k => k.startsWith(name.trim()));
    const id = ids.get(name.trim()) || (starts.length === 1 ? ids.get(starts[0]) : null);
    if (!id) unlinkedFeatures.push(`${c.file}：${name.trim()}`);
    return id ? `<a class="xref" href="#${id}">►${name}</a>` : m;
  });
}
// 选了样式时给正文加上结构标记：章首插图、图和图注、讨论题、附录短文、资料来源
function applyStructure(body, c) {
  let art = '';
  if (c.kind === 'chapter') body = body.replace(/^\s*<p>(<img [^>]*>)<\/p>/, (m, img) => { art = `<div class="opener-art">${img}</div>`; return ''; });
  body = body.replace(/<p>(<img [^>]*>)<\/p>(\s*)<p>(?!<img)/g, '<p class="figure">$1</p>$2<p class="caption">');
  if (structure.source) body = body.replace(new RegExp(`<p>(?=${escapeRegExp(structure.source)}[：:])`, 'g'), '<p class="source">');
  if (structure.discussion) body = body.replace(new RegExp(`(<h[23]>${escapeRegExp(structure.discussion)}</h[23]>)\\s*((?:<ul>[\\s\\S]*?</ul>\\s*)+)`),
    (m, h, lists) => `<section class="discussion${theme.discussionPage ? ' plate' : ''}">${h}<ul>${lists.replace(/<\/?ul>/g, '')}</ul></section>`);
  if (structure.feature) {
    const parts = body.split(/(?=<h2 id="feature-)/);
    const kicker = new RegExp(`(<h2[^>]*>)${escapeRegExp(structure.feature)}[：:]\\s*`);
    const features = parts.slice(1).map(p => `<section class="feature">${p.replace(kicker, `$1<span class="feature-kicker">${escapeHtml(structure.feature)}</span>`)}</section>`);
    const items = parts.slice(1).map(p => p.match(/<h2 id="([^"]+)">([\s\S]*?)<\/h2>/)).map(m => `<li><a href="#${m[1]}">${escapeHtml(bare(m[2]).replace(new RegExp(`^${escapeRegExp(structure.feature)}[：:]\\s*`), ''))}</a></li>`);
    const index = theme.featureIndex && items.length ? `<section class="plate feature-index"><h3>${escapeHtml(structure.feature)}</h3><ul>${items.join('')}</ul></section>` : '';
    body = parts[0] + index + features.join('');
  }
  return { body, art };
}
// 长标题先在冒号、引号处断行，没有的在“的”字后断，免得剩一个字单独成行
const keepHyphens = html => html.replace(/\b[A-Za-z]+(?:-[A-Za-z]+)+\b(?![^<]*>)/g, '<span class="note-by">$&</span>'); // 西文标题里的 Park Geun-hye 不从连字符处断开
const titlePhrases = s => english ? s.split(/(?<=:) /).map(p => `<span class="phrase">${keepHyphens(escapeHtml(p))}</span>`).join(' ') : s.split(/[：“]/.test(s) ? /(?<=：)|(?=“)/ : /(?<=^.{3,11}的)(?=.{4,}$)/).map(p => `<span class="phrase">${escapeHtml(p).replace(/[一二三四五六七八九十]+月(?:至[一二三四五六七八九十]+月)?/g, '<span class="note-by">$&</span>')}</span>`).join('');
function themedOpener(c, text, art) {
  const big = c.number ? `<span class="opener-big" aria-hidden="true" data-n="${escapeHtml(c.n)}"></span>` : '';
  return `<header class="chapter-opener${theme.openerPage && c.number ? ' opener-page' : ''}">${theme.name === 'yuanban' ? text : `<div class="opener-block">${big}${text}</div>`}${art}</header>`;
}
// 诗歌、落款：<!--诗--> 写在一首诗的前面，管到后面连着的引用行为止（中间隔着段落锚点、空行也算一首）；<!--落款--> 管后面一段。
// 标记换成 span 交给 Markdown，渲染后再定成 blockquote.verse、p.signature
function markStructure(raw) {
  let verse = false;
  return raw.replace(/^<!--\s*落款\s*-->[ \t]*\n(?:[ \t]*\n|<!--[^\n]*-->[ \t]*\n)*(?:> ?)?(?=\S)/gm, '<span class="signature-mark"></span>').split('\n').map(line => {
    if (/^<!--\s*诗\s*-->\s*$/.test(line)) { verse = true; return ''; }
    if (!verse || /^\s*(?:<!--.*-->\s*)?$/.test(line)) return line;
    const m = line.match(/^>[ \t]?(.*?)\s*$/);
    if (!m) { verse = false; return line; }
    return m[1] ? `> <span class="verse-line">${m[1]}</span>  ` : '>';
  }).join('\n');
}
function applyVerse(body) {
  return body.replace(/<p><span class="signature-mark"><\/span>/g, '<p class="signature">')
    .replace(/<blockquote[^>]*>((?:(?!<\/blockquote>)[\s\S])*?class="verse-line"(?:(?!<\/blockquote>)[\s\S])*)<\/blockquote>/g, (m, inner) => `<blockquote class="verse">${inner.replace(/<div class="quote-gap"><\/div>\s*/g, '')
      // 行末的注号不占宽度，免得把这一行挤偏
      .replace(/((?:\s*\u2060?<a class="note-ref"[^>]*>[^<]*<\/a>)+)(?=<\/span>(?:<br>|\s*<\/p>|\s*$))/g, '<span class="verse-notes">$1</span>')}</blockquote>`);
}
const isBibliography = c => (build.bibliography || []).some(p => c.file.startsWith(p)) || !english && !build.bibliography && /^(?:参考文献|参考书目|征引文献|引用书目)$/.test(c.shortTitle);
const unmarkedVerse = [], unprintedCaptions = [];
const visible = html => html.replace(/<[^>]*>/g, '').replace(/\s+/g, '');
function lintStructure(body, c) {
  for (const [, p] of body.matchAll(/<blockquote class="quote-lines">([\s\S]*?)<\/blockquote>/g)) {
    const lines = p.split(/<br\s*\/?>/).map(visible).filter(Boolean);
    if (lines.length >= 3 && lines.every(l => l.length <= 24)) unmarkedVerse.push(`${c.file}：${lines[0].slice(0, 14)}`);
  }
  for (const m of body.matchAll(/<p><img [^>]*alt="([^"]*)"[^>]*><\/p>(?:\s*<p>([\s\S]*?)<\/p>)?/g)) {
    // 图下面有一段短文字的，那就是图注，[ ] 里只是图片描述；下面没有字，或者是一大段正文，才是图注没印出来
    const alt = visible(m[1]), next = visible(m[2] || '');
    if (!body.slice(0, m.index).trim()) continue; // 章首插图没有图注
    if (alt.length >= 10 && (!next || next.length > 120) && !next.includes(alt.slice(0, 8))) unprintedCaptions.push(`${c.file}：${alt.slice(0, 16)}`);
  }
}
function renderChapter(c) {
  const parts = c.body.split(NOTES_HEADING);
  if (parts.length > 2) throw new Error(`${c.file} 有多个注释区`);
  if (/(?:校注|译者注)[：:]/.test(parts[0])) throw new Error(`${c.file} 正文里还有校注，应移入章末注释`);
  let prose = markStructure(parts[0]);
  let notesHtml = '';
  if (english) for (const m of prose.matchAll(/.{0,20}\[\d+\](?=[,.;:?!])/g)) markBeforePunct.push(`${c.file}：${m[0].trim()}`);
  if (reading) {
    // 阅读版只留标了 <!--读者--> 的注释（或用 <!--读者：替代文字--> 给出阅读版的说法），按出现顺序重新编号；其余注号删去。
    const keep = new Map();
    if (parts.length === 2) {
      // 一条注释可以有好几行、好几段，<!--读者--> 写在最末尾；只看第一行会把整条漏掉
      for (const m of parts[1].matchAll(/^(\d+)\.\s+([\s\S]*?)(?=^\d+\.\s|(?![\s\S]))/gm)) {
        const alt = m[2].match(/<!--\s*读者[:：]\s*([\s\S]*?)-->/);
        if (alt || /<!--\s*读者\s*-->/.test(m[2])) keep.set(m[1], (alt ? alt[1] : m[2]).replace(/<!--[\s\S]*?-->/g, '').trim().replace(/\n[ \t]*\n\s*/g, '<br>').replace(/\n[ \t]+/g, '\n'));
      }
    }
    for (const pattern of build.reading_strip || []) prose = prose.replace(new RegExp(pattern, 'g'), '');
    const kept = [];
    prose = prose.replace(NOTE_REF, (match, a, b) => {
      const text = keep.get(a || b);
      if (text === undefined) return '';
      kept.push(text);
      return `⁠<a class="note-ref" id="ref-${c.id}-${kept.length}" href="#note-${c.id}-${kept.length}">[${kept.length}]</a>`;
    }).replaceAll(PENDING, '');
    if (kept.length) notesHtml = `<section class="endnotes" aria-label="${L.notes}"><h2>${L.notes}</h2><ol>${kept.map((t, i) => `<li id="note-${c.id}-${i + 1}">${backNumber(c.id, i + 1)}${linkChapters(md(t, c.file, '注释', true))}</li>`).join('')}</ol></section>`;
    for (const m of prose.matchAll(english ? /\bsee notes? \d+|\bnote \d+ (?:above|below)/gi : /[见参]注\s*\d+|注释\s*\d+|第\s*\d+\s*条注|译者说明|校注/g)) noteCrossRefs.push(`${c.file}：${m[0]}`);
    // 留下来的读者注释重新编了号，里面的“见注12”“同注5”也会指错
    for (const t of kept) for (const m of t.matchAll(english ? /\bnotes? \d+/gi : /(?:[见参同]注|注释)\s*\d+|^同上/g)) noteCrossRefs.push(`${c.file}（读者注释）：${m[0]}`);
  } else {
    prose = prose.replace(NOTE_REF, (match, a, b) => `\u2060<a class="note-ref" id="ref-${c.id}-${a || b}" href="#note-${c.id}-${a || b}">[${a || b}]</a>`);
    if (parts.length === 2) {
      let i = 0;
      let notes = linkChapters(md(parts[1], c.file, '注释')).replace(/<li>(<p>)?/g, (m, p = '') => `<li id="note-${c.id}-${++i}">${p}${backNumber(c.id, i)}`);
      if (!byTranslator(c)) notes = notes.replaceAll(PENDING, `<span class="editor-note">${PENDING}</span>`);
      notesHtml = `<section class="endnotes" aria-label="${L.notesFull}"><h2>${L.notesFull}</h2>${notes}</section>`;
    }
  }
  let body = md(prose, c.file, '正文');
  // 人名间隔号“·”两边不许断行（否则“·亚辛”会跑到行首）
  body = body.replace(/(?<=[㐀-鿿])·(?=[㐀-鿿])/g, '⁠·⁠');
  // 正文插图：相对路径依次在 zh/、source/、项目根目录下找，转成内嵌数据，PDF 和单文件 HTML 都带图
  body = body.replace(/<img src="([^"]+)"/g, (m, src) => {
    if (/^(data:|https?:)/.test(src)) return m;
    const rel = decodeURI(src);
    const file = [zhDir, path.join(root, 'source'), root].map(d => path.join(d, rel)).find(p => fs.existsSync(p));
    if (!file) fail(`${c.file ?? c.id}：找不到正文插图 ${src}（在 zh/、source/、项目根目录下都没有）`);
    return `<img src="${imageData(file)}"`;
  });
  // 译稿按段编号，一段引文连排几段时每段各成一个引用块，左边的竖线会在段间断开；相邻的引用块合成一块，段间用 .quote-gap 把线接上
  body = body.replace(/<\/blockquote>\s*<blockquote>/g, '');
  body = body.replace(/<blockquote>([\s\S]*?)<\/blockquote>/g, (m, inner) => /<(?!\/?(?:p|a|em|strong|br|span|del|code|sup|sub)\b)/.test(inner) ? m
    : `<blockquote class="quote-lines">${inner.replace(/<\/p>\s*<p>/g, '</p>\n<div class="quote-gap"></div>\n<p>')}</blockquote>`);
  body = applyVerse(body);
  lintStructure(body, c);
  if (!reading && !byTranslator(c)) body = body.replaceAll(PENDING, `<span class="editor-note">${PENDING}</span>`);
  body = body.replace(/<p>(?:✦|\*\s*\*\s*\*|\*\*\*)<\/p>/g, '<div class="section-break" aria-hidden="true">✦</div>');
  // 抽样记下正文段，供 PDF 回读比对
  const plain = [...body.matchAll(/<p>(.*?)<\/p>/gs)].map(m => m[1].replace(/<[^>]+>/g, '').replace(/\u2060/g, '').replaceAll('&amp;', '&').replaceAll('&lt;', '<').replaceAll('&gt;', '>').replaceAll('&quot;', '"').replaceAll('&#39;', "'")).filter(t => t.length >= 6);
  for (const t of new Set([plain[0], plain[Math.floor(plain.length / 2)], plain[plain.length - 1]])) if (t) expectBlocks.push(t.slice(0, 30));
  const openerText = `${c.number ? `<span class="chapter-number">${escapeHtml(c.number)}</span>` : ''}<h1 id="title-${c.id}"><span class="chapter-title">${theme ? titlePhrases(c.shortTitle) : escapeHtml(c.shortTitle)}</span></h1><div class="opener-rule"></div>`;
  body = linkFeatures(body, c);
  if (english) body = body.replace(/(<h[23][^>]*>)([\s\S]*?)(<\/h[23]>)/g, (m, a, b, z) => a + keepHyphens(b) + z);
  let art = '';
  if (theme) ({ body, art } = applyStructure(body, c));
  body = dropCap(body, c);
  const opener = theme ? themedOpener(c, openerText, art) : `<header class="chapter-opener">${c.number ? `<span class="chapter-number">${escapeHtml(c.number)}</span>` : ''}<h1 id="title-${c.id}"><span class="chapter-title">${escapeHtml(c.shortTitle)}</span></h1><div class="opener-rule"></div></header>`;
  return `<section id="${c.id}" class="book-section ${c.kind}${isBibliography(c) ? ' bibliography' : ''}">${opener}<div class="chapter-body">${body}</div>${notesHtml}</section>`;
}
const renderedChapters = chapters.map(renderChapter);

// ---------- Markdown 符号残留 ----------
// 强调符号内侧紧挨中文标点、外侧又紧跟文字时（**一、巴贝夫。**最早），marked 认不出强调，星号会原样印进书里。
// 扫各章渲染结果的纯文本：星号算 problems，其余（__、反引号、](、行首 #）算 warnings。
const ENTITIES = { amp: '&', lt: '<', gt: '>', quot: '"', apos: "'", nbsp: ' ' };
function plainText(html) {
  return html.replace(/<!--[\s\S]*?-->/g, '')
    .replace(/<(style|script|pre|code)\b[^>]*>[\s\S]*?<\/\1>/gi, '')
    .replace(/data:[^"'\s)]+/g, '')
    .replace(/<\/?(?:p|li|ol|ul|h[1-6]|blockquote|div|section|header|table|tr|td|th|br|hr)\b[^>]*>/gi, '\n')
    .replace(/<[^>]*>/g, '')
    .replace(/&(?:#(\d+)|#x([\da-f]+)|(amp|lt|gt|quot|apos|nbsp));/gi, (m, d, x, n) => d ? String.fromCodePoint(+d) : x ? String.fromCodePoint(parseInt(x, 16)) : ENTITIES[n.toLowerCase()]);
}
const RESIDUE_MARKS = [[/\*+/g, 'problem'], [/_{2,}/g, 'warning'], [/`+/g, 'warning'], [/\]\(/g, 'warning'], [/^[ \t]*#+/gm, 'warning']];
const markdownResidue = [];
for (const { file, part, html } of residueSources) {
  const text = plainText(html);
  const found = [];
  for (const [pattern, severity] of RESIDUE_MARKS) for (const m of text.matchAll(pattern)) {
    const start = m.index, end = m.index + m[0].length;
    const lineStart = text.lastIndexOf('\n', start) + 1, lineEnd = text.indexOf('\n', end) < 0 ? text.length : text.indexOf('\n', end);
    found.push({ at: start, file, part, mark: m[0].trim(), severity, context: text.slice(Math.max(lineStart, start - 15), Math.min(lineEnd, end + 15)).trim() });
  }
  markdownResidue.push(...found.sort((a, b) => a.at - b.at).map(({ at, ...r }) => r));
}
const residueLines = (list, limit = 20) => [...list.slice(0, limit).map(r => `${r.file}（${r.part}）残留 ${r.mark}：「${r.context}」`),
  ...(list.length > limit ? [`另有 ${list.length - limit} 处，见 markdownResidue`] : [])];

// ---------- 封面、版权页、目录 ----------
const coverDir = path.join(root, 'cover');
function imageData(file) {
  const type = { '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.webp': 'image/webp' }[path.extname(file).toLowerCase()];
  return `data:${type};base64,${fs.readFileSync(file).toString('base64')}`;
}
function findCoverImage(stem) {
  for (const ext of ['.png', '.jpg', '.jpeg', '.webp']) {
    const p = path.join(coverDir, stem + ext);
    if (fs.existsSync(p)) return p;
  }
  return null;
}
let coverKind = 'text';
function coverHtml() {
  const html = path.join(coverDir, 'cover.html');
  if (fs.existsSync(html)) { coverKind = 'html'; return fs.readFileSync(html, 'utf8'); }
  const image = findCoverImage('cover');
  if (image) { coverKind = 'image'; return `<section class="cover-page cover-image" id="cover"><img src="${imageData(image)}" alt="${L.cover}"></section>`; }
  coverKind = 'text';
  return `<section class="cover-page cover-text" id="cover"><div class="cover-title">${escapeHtml(target.title || project.title_source)}</div>${target.subtitle ? `<div class="cover-subtitle">${escapeHtml(target.subtitle)}</div>` : ''}<div class="cover-author">${escapeHtml(target.author || project.author_source || '')}</div><div class="cover-original">${escapeHtml(project.title_source || '')}</div></section>`;
}
const coverSection = coverHtml();
let backKind = 'none';
function backHtml() {
  const html = path.join(coverDir, 'back.html');
  if (fs.existsSync(html)) {
    const fragment = fs.readFileSync(html, 'utf8');
    if (!fragment.includes('back-cover')) throw new Error('cover/back.html 最外层要写 <section class="cover-page back-cover" id="back-cover">');
    backKind = 'html';
    return fragment;
  }
  const image = findCoverImage('back');
  if (!image) return '';
  backKind = 'image';
  return `<section class="cover-page cover-image back-cover" id="back-cover"><img src="${imageData(image)}" alt="${L.back}"></section>`;
}
const backSection = backHtml();
const title = target.title || project.title_source;
const defaultNote = `正文或注释中的“${PENDING}”表示该处引文或出处尚未落实。`;
const editionSection = `<section class="edition-page" id="edition"><h1>${escapeHtml(title)}</h1>${target.subtitle ? `<p class="edition-meta">${escapeHtml(target.subtitle)}</p>` : ''}<div class="edition-rule"></div>
<p class="edition-meta">${escapeHtml(project.title_source || '')}${project.author_source ? ' · ' + escapeHtml(project.author_source) : ''}</p>
<p>${escapeHtml(english ? curly(build.edition_note || '') : build.edition_note || '')}</p>${pendingTotal ? `<p>${escapeHtml(defaultNote)}</p>` : ''}<p>${L.rights}</p></section>`;

// 注释的链接样式放在 book.css 前面：项目里旧的 book.css 不用改也能用，想改样式照常覆盖
const STRUCT_CSS = `.chapter-body blockquote.verse{border:none;padding:0;margin:5mm 0;line-height:1.9;break-inside:avoid}
.chapter-body blockquote.verse > p{display:block;border:none;padding:0;margin:0;text-align:center;text-indent:0}
.verse-notes{display:inline-block;width:0;white-space:nowrap}.verse em{font-family:inherit!important;font-style:normal}
.chapter-body p.signature{text-align:right;text-indent:0;margin-top:3mm}.signature em{font-family:inherit!important;font-style:normal}`;
const NOTE_CSS = `.src-name{font-size:.92em}.src-name:lang(ko){font-family:'Noto Serif KR','Source Han Serif K','Batang',var(--serif,serif)}.endnotes li{list-style:none}.note-num{display:inline-block;min-width:6mm;margin-left:-6mm;font-family:var(--sans,sans-serif);font-size:.9em;font-weight:600;color:var(--accent,#b44230)}
.note-by{white-space:nowrap}.reading-note{margin-top:5mm;font-size:8.6pt;color:var(--muted,#666)}
.xref{text-decoration:underline;text-decoration-thickness:.4px;text-underline-offset:2px}
@media screen{.note-ref{padding:.7em .3em;margin:0 -.3em}.note-ref:target{background:#f5dcc4;border-radius:3px}.note-ref,.endnotes li{scroll-margin-top:35vh}}`;
function makeHtml(pageMap) {
  const toc = chapters.map(c => `<li><a href="#${c.id}"><span class="toc-title">${c.number ? `<span class="toc-number">${escapeHtml(c.number)}</span>` : ''}${escapeHtml(c.shortTitle)}</span><span class="toc-pg">${pageMap?.[c.id] ?? ''}</span></a></li>`).join('');
  const css = fs.existsSync(path.join(root, 'book.css')) ? fs.readFileSync(path.join(root, 'book.css'), 'utf8') : fs.readFileSync(path.join(skillDir, 'assets/book.css'), 'utf8');
  const w = build.page_width_mm || 160, h = build.page_height_mm || 230;
  const head = (build.running_head || title).replaceAll("'", "\\'");
  const pageCss = `@page{size:${w}mm ${h}mm;@top-center{content:'${head}';font-family:var(--sans,sans-serif);font-size:7pt;color:#666}@bottom-center{content:counter(page);font-size:8pt;color:#666}}
@page cover{size:${w}mm ${h}mm;margin:0;@top-center{content:''}@bottom-center{content:''}}
@page front{@top-center{content:''}@bottom-center{content:''}}
.cover-page{width:${w}mm;height:${h}mm}`;
  // 样式的页面规则：每章一个命名页，书眉或页脚写本章章名；整页的章首和灰底页不留页边
  const quote = s => s.replace(/['\\]/g, '\\$&');
  const runningTitle = c => Object.entries(build.running_titles || {}).find(([k]) => c.file.startsWith(k))?.[1] || c.shortTitle; // 章名太长时书眉用的短名
  const runningStyle = 'font-family:var(--sans,sans-serif);font-size:7.2pt;color:#666;white-space:pre';
  const themeCss = !theme ? '' : theme.css + `
@page plate{size:${w}mm ${h}mm;margin:0;@top-center{content:''}@bottom-center{content:''}}
.chapter-opener.opener-page,.plate{page:plate;width:${w}mm;height:${h}mm;break-after:page;overflow:hidden}
.phrase{display:inline-block;max-width:100%}.chapter-opener h1,.feature>h2,.opener-title{text-wrap:balance}
.opener-big::before{content:attr(data-n)}
@media screen{.chapter-opener.opener-page,.plate{width:auto;height:auto;min-height:0;padding-bottom:40px;margin-bottom:28px}}
` + (theme.running ? chapters.map(c => {
    const name = quote(c.number ? `${c.number}${L.wide}${runningTitle(c)}` : runningTitle(c)), at = theme.running === 'footer' ? 'bottom' : 'top', off = "@top-center{content:''}@bottom-center{content:''}";
    return theme.running === 'footer'
      ? `#${c.id}{page:${c.id}}@page ${c.id}:left{${off}@bottom-left{content:counter(page) '${L.wide2}${head}';${runningStyle}}}@page ${c.id}:right{${off}@bottom-right{content:'${name}${L.wide2}' counter(page);${runningStyle}}}`
      : `#${c.id}{page:${c.id}}@page ${c.id}:left{@top-center{content:''}@top-left{content:'${head}';${runningStyle}}}@page ${c.id}:right{@top-center{content:''}@top-right{content:'${name}';${runningStyle}}}`;
  }).join('\n') : '');
  return `<!doctype html><html lang="${L.htmlLang}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>${escapeHtml(title)}</title><style>${fontCss}\n${NOTE_CSS}\n${STRUCT_CSS}\n${css}\n${pageCss}\n${themeCss}${DROP_CSS}</style></head><body class="${reading ? 'edition-reading' : 'edition-full'}"><main id="book">
${coverSection}${reading ? '' : editionSection}
<section class="toc-page" id="book-toc"><h1>${L.contents}</h1><ol>${toc}</ol>${reading && build.reading_note ? `<p class="reading-note">${escapeHtml(english ? curly(build.reading_note) : build.reading_note)}</p>` : ''}</section>
${renderedChapters.join('\n')}
${backSection}</main></body></html>`;
}

// ---------- 字体子集 ----------
const fontNote = { embedded: false, reason: '' };
function findFont(names) {
  const dirs = [path.join(root, 'fonts'), process.env.BOOK_FONT_DIR, 'C:/Windows/Fonts', path.join(home, 'AppData/Local/Microsoft/Windows/Fonts'),
    path.join(home, 'Library/Fonts'), '/Library/Fonts', path.join(home, '.local/share/fonts'), '/usr/share/fonts/truetype/noto', '/usr/share/fonts/opentype/noto'].filter(Boolean);
  for (const d of dirs) for (const n of names) if (fs.existsSync(path.join(d, n))) return path.join(d, n);
  return null;
}
function fontFaces() {
  if (process.env.BOOK_NO_FONT_SUBSET) { fontNote.reason = '已设置 BOOK_NO_FONT_SUBSET'; return ''; }
  const fontPython = findPython('fontTools');
  if (!fontPython) { fontNote.reason = '没有 fontTools'; return ''; }
  environment.fontToolsPython = fontPython.join(' ');
  const sources = [['BookSerif', findFont(['NotoSerifSC-VF.ttf', 'NotoSerifSC[wght].ttf', 'NotoSerifSC-Regular.ttf']), '200 900'],
    ['BookSans', findFont(['NotoSansSC-VF.ttf', 'NotoSansSC[wght].ttf', 'NotoSansSC-Regular.ttf']), '100 900']];
  if (sources.some(s => !s[1])) { fontNote.reason = '找不到 Noto Serif SC / Noto Sans SC'; return ''; }
  const text = [...new Set([target.title, target.subtitle, target.author, project.title_source, project.author_source, build.edition_note, build.running_head, build.reading_note, ...Object.values(build.running_titles || {}), defaultNote,
    english ? 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789.,:;()[]' + Object.values(L).filter(v => typeof v === 'string').join('') : '封面目录原书版权归原作者及权利方所有注释与引用第章阅读版0123456789.', ...chapters.map(c => c.title + c.body), coverKind === 'html' ? coverSection : '', backKind === 'html' ? backSection : ''].filter(Boolean).join(''))].join('');
  const key = createHash('sha256').update(text).digest('hex').slice(0, 16);
  const textPath = path.join(tempDir, `chars-${key}.txt`);
  fs.writeFileSync(textPath, text, 'utf8');
  const faces = [];
  for (const [family, source, weight] of sources) {
    const target = path.join(tempDir, `${family}-${key}.font`);
    if (!fs.existsSync(target)) {
      const r = spawnSync(fontPython[0], [...fontPython.slice(1), path.join(scriptDir, 'subset_fonts.py'), textPath, source, target], { encoding: 'utf8', env: { ...process.env, PYTHONIOENCODING: 'utf-8' } });
      if (r.status !== 0) { fontNote.reason = `子集化失败：${r.stderr.slice(-300)}`; return ''; }
    }
    const data = fs.readFileSync(target);
    const isWoff2 = data.subarray(0, 4).toString('latin1') === 'wOF2';
    faces.push(`@font-face{font-family:${family};src:url(data:font/${isWoff2 ? 'woff2' : 'ttf'};base64,${data.toString('base64')}) format('${isWoff2 ? 'woff2' : 'truetype'}');font-weight:${weight};font-display:block}`);
  }
  fontNote.embedded = true;
  return faces.join('\n');
}
const fontCss = fontFaces();

// ---------- 排版循环 ----------
const editionSuffix = reading ? L.readingSuffix : '';
const baseName = sample ? `样张_${themeName}${editionSuffix}` : String(build.output_name || title).replace(/[\\/:*?"<>|]/g, '_') + editionSuffix;
const htmlPath = path.join(outDir, `${baseName}.html`);
const pdfPath = path.join(outDir, `${baseName}.pdf`);
const draftPath = path.join(tempDir, `layout${sample ? '_sample_' + themeName : ''}${editionSuffix}.pdf`);
const sectionsPath = path.join(tempDir, `sections_${sample ? 'sample_' + themeName : ''}${editionSuffix}.json`);
fs.writeFileSync(sectionsPath, JSON.stringify([{ id: 'book-toc', title: L.contents, shortTitle: L.contents }, ...chapters.map(({ id, title, shortTitle }) => ({ id, title, shortTitle }))]));

const executablePath = findBrowser();
if (!executablePath) fail('找不到 Chrome 或 Edge，请设置 BROWSER_PATH。');
const browser = await chromium.launch({ headless: true, executablePath });
let exitCode = 0;
try {
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
  let pageMap = null, stable = false, passes = 0;
  let dom = null;
  for (let pass = 1; pass <= 4; pass++) {
    passes = pass;
    fs.writeFileSync(htmlPath, makeHtml(pageMap), 'utf8');
    await page.goto(pathToFileURL(htmlPath).href, { waitUntil: 'load' });
    await page.evaluate(() => document.fonts.ready);
    await page.emulateMedia({ media: 'print' });
    dom = await page.evaluate(() => {
      const errors = [];
      const ids = [...document.querySelectorAll('[id]')].map(e => e.id);
      if (new Set(ids).size !== ids.length) errors.push('HTML id 重复');
      for (const a of document.querySelectorAll('a[href^="#"]')) if (!document.getElementById(a.hash.slice(1))) errors.push(`断开的链接 ${a.hash}`);
      const bodyText = [...document.querySelectorAll('.chapter-body')].map(e => e.textContent).join('');
      return { errors, residualRefs: (bodyText.match(/\[\d+\]|〔\d+〕/g) || []).length, noteRefs: document.querySelectorAll('.note-ref').length, endnotes: document.querySelectorAll('.endnotes ol > li').length, pendingMarkers: document.querySelectorAll('.editor-note').length };
    });
    if (dom.errors.length) throw new Error(`HTML 校验失败：${JSON.stringify(dom.errors.slice(0, 20))}`);
    await page.pdf({ path: draftPath, printBackground: true, preferCSSPageSize: true, tagged: true, outline: true });
    const next = runPython(['page-map', draftPath, sectionsPath]);
    console.log(`排版第 ${pass} 轮：${chapters.length} 章，最后一章在第 ${Object.values(next).at(-1)} 页`);
    if (pageMap && JSON.stringify(next) === JSON.stringify(pageMap)) { stable = true; break; }
    pageMap = next;
  }
  if (!stable) throw new Error('目录页码四轮内没有稳定。');
  // 二级书签：附录短文和本章注释
  const subEntries = (c, html) => [
    ...(structure.feature ? [...html.matchAll(/<h2 id="feature-[^"]+">([\s\S]*?)<\/h2>/g)].map(m => ({ kicker: structure.feature,
      title: bare(m[1].replace(/<a class="note-ref"[\s\S]*?<\/a>/g, '').replace(/\u2060/g, '')).replace(new RegExp(`^${escapeRegExp(structure.feature)}[：:]?\\s*`), '').trim() })) : []),
    ...(html.includes(`id="note-${c.id}-1"`) ? [{ title: L.notes, notes: `ref-${c.id}-1` }] : []),
  ];
  const outline = [{ title: L.cover, page: 1 }, { title: L.contents, page: pageMap['book-toc'] }, ...chapters.map((c, i) => ({ title: c.title, page: pageMap[c.id], children: subEntries(c, renderedChapters[i]) })), ...(backKind === 'none' ? [] : [{ title: L.back, page: -1 }])];
  const configPath = path.join(tempDir, `finalize${sample ? '_sample_' + themeName : ''}${editionSuffix}.json`);
  fs.writeFileSync(configPath, JSON.stringify({
    outline,
    metadata: { '/Title': reading ? L.readingTitle(title) : title, '/Author': target.author || project.author_source || '', '/Subject': reading ? L.subjectReading : L.subject, '/Creator': 'book-translation skill' },
    expectBlocks,
    hasBackCover: backKind !== 'none',
  }));
  // 网页版没有页码，索引页码只留数字，不做链接
  if (Object.keys(indexPages).length) fs.writeFileSync(htmlPath, fs.readFileSync(htmlPath, 'utf8').replace(/<a class="ixp"[^>]*>(\d+)<\/a>/g, '$1'), 'utf8');
  const report = runPython(['finalize', draftPath, pdfPath, configPath]);
  const problems = [];
  if (report.replacementCharacters) problems.push(`替换字符 ${report.replacementCharacters} 个`);
  if (report.unembeddedFonts.length) problems.push(`未嵌入字体：${report.unembeddedFonts.join(', ')}`);
  if (report.blankPages.length) problems.push(`空白页：${report.blankPages.join(', ')}`);
  if (report.sampleBlocksMissingFromPdf.length) problems.push(`抽样段落未在 PDF 中找到 ${report.sampleBlocksMissingFromPdf.length} 处`);
  if (!reading && dom.noteRefs !== dom.endnotes) problems.push(`注号 ${dom.noteRefs} 个，注释 ${dom.endnotes} 条`);
  if (report.noteLinkProblems.length) problems.push(`注释来回跳转有 ${report.noteLinkProblems.length} 处不对：${report.noteLinkProblems.slice(0, 5).join('；')}`);
  if (report.childBookmarksLost.length) problems.push(`找不到这些短文的页码，没做成书签：${report.childBookmarksLost.slice(0, 5).join('；')}`);
  if (report.noteLinksChecked !== dom.noteRefs) problems.push(`正文注号 ${dom.noteRefs} 个，PDF 里能来回跳的只有 ${report.noteLinksChecked} 个`);
  if (!reading && !sample && dom.pendingMarkers !== pendingTotal) problems.push('HTML 中的待核标记数量不对');
  if (reading && report.pendingMarkersInPdf) problems.push('阅读版里还有待核标记');
  if (reading && dom.noteRefs !== dom.endnotes) problems.push(`阅读版注号 ${dom.noteRefs} 个，注释 ${dom.endnotes} 条`);
  if (reading && dom.residualRefs !== dom.noteRefs) problems.push(`阅读版正文还有 ${dom.residualRefs - dom.noteRefs} 处多余的注号`);
  await page.emulateMedia({ media: 'screen' });
  await page.setViewportSize({ width: 390, height: 844 });
  const mobileOverflow = await page.evaluate(() => document.documentElement.scrollWidth > innerWidth + 1);
  if (mobileOverflow) problems.push('HTML 在手机宽度下横向溢出');
  const starResidue = markdownResidue.filter(r => r.severity === 'problem');
  if (starResidue.length) problems.push(`正文或注释里有 ${starResidue.length} 处星号原样印了出来。常见原因是强调的闭合符号前有中文标点、后面又紧跟文字：**一、巴贝夫。**最早 要写成 **一、巴贝夫**。最早。闭合符号前的。？！可以用 booktool.py merge . --fix-emphasis 自动挪；确实要印星号的地方写 \\*`, ...residueLines(starResidue));
  const warnings = [];
  const otherResidue = markdownResidue.filter(r => r.severity === 'warning');
  if (otherResidue.length) warnings.push(`正文或注释里有 ${otherResidue.length} 处疑似没渲染的 Markdown 符号（__、反引号、](、行首 #），确实要印的写成转义（\\_ \\\` \\#）`, ...residueLines(otherResidue));
  if (unlinkedFeatures.length) warnings.push(`► 后面的篇名和本章标题对不上，没加链接：${unlinkedFeatures.join('；')}`);
  if (report.staleIndexLinks) warnings.push(`索引里有 ${report.staleIndexLinks} 个页码超出末页，是旧页码：重新算一遍索引再出书`);
  if (dropMissed.length) warnings.push(`这些篇目开头不是以字母起头的普通段落，首字没有放大：${dropMissed.join('、')}`);
  if (unprintedCaptions.length) warnings.push(`这些图注写在 ![…] 里，不会印出来，图下面那段还会被当成图注排成小字。图注要另起一段写在图的下面：${unprintedCaptions.slice(0, 10).join('；')}`);
  if (unmarkedVerse.length) warnings.push(`这些引文像诗歌，没有标 <!--诗-->，会按普通引文排（首行缩进、不居中）：${unmarkedVerse.slice(0, 10).join('；')}`);
  const polished = (project.progress?.polished_chapters || []).map(p => String(p).split('_')[0].padStart(2, '0'));
  const unpolished = chapters.filter(c => c.kind === 'chapter' && !polished.includes(c.file.split('_')[0])).map(c => c.file.split('_')[0]);
  if (unpolished.length) warnings.push(`project.json 里没有这些章的润色记录（progress.polished_chapters）：${unpolished.join('、')}。没润色就先补做阶段 5，做过就补记`);
  // 没译的章段、没做的独立复核：书照出，但要写在校验结果里，交付时说明
  if (!sample && !english) {
    const gaps = spawnSync(python[0], [...python.slice(1), path.join(scriptDir, 'booktool.py'), 'gaps', root], { encoding: 'utf8', env: { ...process.env, PYTHONIOENCODING: 'utf-8' } });
    warnings.push(...(gaps.status === 0 ? gaps.stdout.split(/\r?\n/).filter(Boolean) : [`没查成译文是否齐全、复核是否做过：${(gaps.stderr || '').slice(-200)}`]));
  }
  if (backKind === 'none') warnings.push('没有封底（cover/back.html 或 cover/back.png）');
  if (markBeforePunct.length) warnings.push(`英文注号应放在逗号、句号后面，这些放在了前面：${markBeforePunct.slice(0, 10).join('；')}`);
  if (noteCrossRefs.length) warnings.push(`阅读版去掉了注释和译者说明，这些地方还在提到它们，请改写：${noteCrossRefs.slice(0, 10).join('；')}`);
  if (audit?.statuses?.not_reviewed) warnings.push(`台账还有 ${audit.statuses.not_reviewed} 条引文没有核查`);
  if (!fontNote.embedded) warnings.push(`未嵌入字体子集（${fontNote.reason}）：HTML 依赖本机字体`);
  if (report.radicalCharsInPdfText) warnings.push(`PDF 文字层有 ${report.radicalCharsInPdfText} 个部首码位，复制和搜索可能对不上。装 fonttools 和 Noto SC 字体后重建可解决`);
  const validation = {
    status: problems.length ? 'failed' : 'passed', problems, warnings, fontSubset: fontNote, edition: reading ? 'reading' : 'full', theme: themeName, ...report,
    chapters: chapters.length, noteRefs: dom.noteRefs, endnotes: dom.endnotes, pendingMarkers: reading ? 0 : pendingTotal,
    markdownResidue, readingExcluded, paginationPasses: passes, cover: coverKind, backCover: backKind, environment: { ...environment, browser: executablePath }, citationAudit: audit, removedTitleEchoes: removedEchoes,
    pageMap, chapterHashes: Object.fromEntries(chapters.map(c => [c.file, c.sha256])),
    pdf: path.basename(pdfPath), html: path.basename(htmlPath), mergedMarkdown: english ? null : 'zh_merged/book_zh.md', builtAt: new Date().toISOString(),
    visualInspection: '脚本不做目视检查，见 references/assembly.md',
  };
  fs.writeFileSync(path.join(outDir, `${sample ? 'tmp/validation_样张' : 'validation'}${editionSuffix}.json`), JSON.stringify(validation, null, 2) + '\n');
  console.log(JSON.stringify({ status: validation.status, problems, warnings, pdf: pdfPath, html: htmlPath, mergedMarkdown: path.join(root, 'zh_merged/book_zh.md'), pages: report.pages, chapters: chapters.length, bookmarks: report.bookmarks, noteRefs: dom.noteRefs, pendingMarkers: validation.pendingMarkers, cover: coverKind }, null, 2));
  if (problems.length) exitCode = 1;
} finally {
  await browser.close();
}
process.exit(exitCode);
