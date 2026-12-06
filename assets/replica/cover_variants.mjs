// 标题粗细样张：把同一个封面 HTML 片段排成四份并排截图，给用户挑标题字重。
//   A 常规（font-weight:400）
//   B 合成加粗（font-weight:700 + font-synthesis:weight，浏览器把字形加粗）
//   C 细描边（-webkit-text-stroke 0.8mm，描边颜色同字色）
//   D 粗描边（-webkit-text-stroke 1.2mm）
//
//   node cover_variants.mjs <封面HTML片段> <输出png> [--css a.css,b.css] [--base 目录]
//                           [--selector .c-line] [--strokes 0.8,1.2] [--scale 1]
//   例（在项目根目录）：
//   node layout/cover_variants.mjs cover/cover.html build/cover_variants.png \
//        --css layout/out/fonts.css,layout/style.css --base layout/out
//
// --css：要加载的样式表（字体子集的 fonts.css、排版的 style.css），逗号分隔，按顺序加载。
// --base：片段里相对路径（如 img/cover_bg.jpg）的基准目录，默认片段所在目录；
//         样张页面临时写在这里，截完图删掉。
// --selector：标题元素的选择器，默认 .c-line；四个样张只改这些元素的字重或描边。
// --strokes：C、D 两档描边宽度（mm）。--scale：截图像素倍数，默认 1（约 96 dpi），看细节用 2。
// 片段最外层元素的 id（如 page-1）会在每份样张里改成 vA、vB……，片段 <style> 里的 #page-1 规则跟着改。
//
// 怎么选：原书标题是超粗圆体、手上的中文圆体只有常规字重时，B 通常就够了，比 C、D 细一些。
// 描边加粗有个坑：Chrome 打印 PDF 时，带描边的文字会存两遍（一遍填充、一遍描边），
// PDF 里复制、搜索标题时文字是重复的。合成加粗只存一遍，没有这个问题。
// 所以除非用户坚持要描边那么粗，标题、书眉一律用合成加粗。
//
// 依赖：playwright（NODE_PATH、当前目录、本脚本目录的 node_modules），浏览器同 render.mjs（BROWSER_PATH 或本机 Chrome/Edge）。
import { createRequire } from "module";
import { pathToFileURL, fileURLToPath } from "url";
import path from "path";
import fs from "fs";

const args = process.argv.slice(2);
const opt = (name, dflt) => { const i = args.indexOf(name); return i >= 0 ? args[i + 1] : dflt; };
const pos = args.filter((a, i) => !a.startsWith("--") && !(i > 0 && args[i - 1].startsWith("--")));
const [fragArg, outArg] = pos;
if (!fragArg || !outArg) {
  console.error("用法：node cover_variants.mjs <封面HTML片段> <输出png> [--css a.css,b.css] [--base 目录] [--selector .c-line] [--strokes 0.8,1.2]");
  process.exit(2);
}
const frag = path.resolve(fragArg);
const out = path.resolve(outArg);
const base = path.resolve(opt("--base", path.dirname(frag)));
const selector = opt("--selector", ".c-line");
const [s1, s2] = opt("--strokes", "0.8,1.2").split(",").map(Number);
const scale = Number(opt("--scale", "1"));
const cssLinks = (opt("--css", "") || "").split(",").filter(Boolean)
  .map(p => `<link rel="stylesheet" href="${pathToFileURL(path.resolve(p)).href}">`).join("");

function loadPlaywright() {
  const require = createRequire(import.meta.url);
  const scriptDir = path.dirname(fileURLToPath(import.meta.url));
  for (const b of [...(process.env.NODE_PATH || "").split(path.delimiter).filter(Boolean), process.cwd(), scriptDir]) {
    for (const tryIt of [() => require(require.resolve("playwright", { paths: [b] })), () => require(path.join(b, "playwright"))]) {
      try { return tryIt(); } catch { /* 下一个 */ }
    }
  }
  console.error("找不到 playwright：在项目目录 npm install playwright，或设置 NODE_PATH");
  process.exit(2);
}
function findBrowser() {
  if (process.env.BROWSER_PATH) return process.env.BROWSER_PATH;
  const pf = process.env.ProgramFiles || "C:/Program Files", pf86 = process.env["ProgramFiles(x86)"] || "C:/Program Files (x86)";
  return [path.join(pf, "Google/Chrome/Application/chrome.exe"), path.join(pf86, "Google/Chrome/Application/chrome.exe"),
          path.join(pf86, "Microsoft/Edge/Application/msedge.exe"), path.join(pf, "Microsoft/Edge/Application/msedge.exe"),
          "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/usr/bin/google-chrome", "/usr/bin/chromium"]
    .find(p => fs.existsSync(p));
}

const cover = fs.readFileSync(frag, "utf8");
const rootId = (cover.match(/<(?:section|div)\b[^>]*\bid="([^"]+)"/) || [])[1];
const variants = {
  A: "font-weight:400 !important;font-synthesis:none !important;-webkit-text-stroke:0 !important;",
  B: "font-weight:700 !important;font-synthesis:weight !important;-webkit-text-stroke:0 !important;",
  C: `font-weight:400 !important;font-synthesis:none !important;-webkit-text-stroke:${s1}mm currentColor !important;paint-order:stroke fill;`,
  D: `font-weight:400 !important;font-synthesis:none !important;-webkit-text-stroke:${s2}mm currentColor !important;paint-order:stroke fill;`,
};
const labels = { A: "A 常规", B: "B 合成加粗", C: `C 描边 ${s1}mm`, D: `D 描边 ${s2}mm` };
let body = "";
for (const [k, css] of Object.entries(variants)) {
  let h = cover;
  if (rootId) h = h.replaceAll(`#${rootId}`, `#v${k}`).replace(`id="${rootId}"`, `id="v${k}"`);
  body += `<div class="wrap"><div class="lab">${labels[k]}</div><div class="v${k}">${h}</div>` +
          `<style>.v${k} ${selector}{${css}}</style></div>`;
}
const doc = `<!doctype html><html><head><meta charset="utf-8">${cssLinks}<style>
body{display:flex;gap:6mm;background:#fff;padding:4mm;margin:0;width:max-content}
.wrap{position:relative}.page{margin:0!important;box-shadow:none!important}
.lab{font:700 18pt sans-serif;margin-bottom:2mm}</style></head><body>${body}</body></html>`;
const tmp = path.join(base, `_cover_variants_${process.pid}.html`);
fs.writeFileSync(tmp, doc);
try {
  const { chromium } = loadPlaywright();
  const exe = findBrowser();
  const browser = await chromium.launch(exe ? { executablePath: exe } : {});
  const page = await browser.newPage({ viewport: { width: 1200, height: 800 }, deviceScaleFactor: scale });
  await page.goto(pathToFileURL(tmp).href);
  await page.evaluate(() => document.fonts.ready);
  const size = await page.evaluate(() => ({ w: Math.ceil(document.body.scrollWidth), h: Math.ceil(document.body.scrollHeight) }));
  await page.setViewportSize({ width: size.w, height: Math.min(size.h, 4000) });
  fs.mkdirSync(path.dirname(out), { recursive: true });
  await page.screenshot({ path: out, fullPage: true });
  await browser.close();
  console.log(`样张：${out}（${size.w}×${size.h}）`);
} finally {
  fs.rmSync(tmp, { force: true });
}
