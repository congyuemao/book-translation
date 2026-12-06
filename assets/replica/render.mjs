// 复刻原版式排版：用 Chrome / Edge 打开 build 生成的 HTML，等 engine.js 排完，打印成 PDF，并输出排版报告。
//
//   node render.mjs <html> <输出pdf> [报告json]
//   例：node layout/render.mjs layout/out/book_reading.html "build/书名_阅读版.pdf" build/layout_report_reading.json
//
// 打印：errors 条数（必须为 0；溢出、框里一行都放不下、章首没从框顶开始都算）、warnings、
// 每组行距、各页脚注、各条文字流排到哪个框。有 errors 时 PDF 照样写出（方便看哪里挤），退出码为 1。
// 不给报告路径就只打印，不写文件。
//
// 依赖：playwright（依次找 NODE_PATH、当前目录及其上级的 node_modules、HTML 所在目录及其上级、本脚本目录），
// 浏览器用 BROWSER_PATH，没设就找本机常见的 Chrome、Edge 位置，都没有再用 playwright 自带的 Chromium。
import { createRequire } from "module";
import { pathToFileURL, fileURLToPath } from "url";
import path from "path";
import fs from "fs";

const [htmlArg, pdfArg, reportArg] = process.argv.slice(2);
if (!htmlArg || !pdfArg) {
  console.error("用法：node render.mjs <html> <输出pdf> [报告json]");
  process.exit(2);
}
const html = path.resolve(htmlArg);
const outPdf = path.resolve(pdfArg);
if (!fs.existsSync(html)) { console.error(`找不到 ${html}`); process.exit(2); }

function loadPlaywright() {
  const require = createRequire(import.meta.url);
  const scriptDir = path.dirname(fileURLToPath(import.meta.url));
  const bases = [...(process.env.NODE_PATH || "").split(path.delimiter).filter(Boolean),
                 process.cwd(), path.dirname(html), scriptDir];
  for (const base of bases) {
    for (const tryIt of [
      () => require(require.resolve("playwright", { paths: [base] })),   // base 或其上级的 node_modules
      () => require(path.join(base, "playwright")),                        // base 本身就是 node_modules
    ]) {
      try { return tryIt(); } catch { /* 下一个 */ }
    }
  }
  console.error("找不到 playwright：在项目目录 npm install playwright，或把已有的 node_modules 目录设为 NODE_PATH");
  process.exit(2);
}

function findBrowser() {
  if (process.env.BROWSER_PATH) return process.env.BROWSER_PATH;
  const pf = process.env.ProgramFiles || "C:/Program Files";
  const pf86 = process.env["ProgramFiles(x86)"] || "C:/Program Files (x86)";
  const local = process.env.LOCALAPPDATA || "";
  return [
    path.join(pf, "Google/Chrome/Application/chrome.exe"),
    path.join(pf86, "Google/Chrome/Application/chrome.exe"),
    local && path.join(local, "Google/Chrome/Application/chrome.exe"),
    path.join(pf86, "Microsoft/Edge/Application/msedge.exe"),
    path.join(pf, "Microsoft/Edge/Application/msedge.exe"),
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/microsoft-edge",
  ].find(p => p && fs.existsSync(p));
}

const { chromium } = loadPlaywright();
const exe = findBrowser();
const browser = await chromium.launch(exe ? { executablePath: exe } : {});
const page = await browser.newPage();
page.on("console", m => { if (m.type() === "error") console.error("[page]", m.text()); });
page.on("pageerror", e => console.error("[pageerror]", e.message));
await page.goto(pathToFileURL(html).href);
await page.waitForFunction(() => window.__layout && window.__layout.done, null, { timeout: 600000 });
const report = await page.evaluate(() => window.__layout.report);
fs.mkdirSync(path.dirname(outPdf), { recursive: true });
if (reportArg) {
  const rp = path.resolve(reportArg);
  fs.mkdirSync(path.dirname(rp), { recursive: true });
  fs.writeFileSync(rp, JSON.stringify(report, null, 1));
  console.log(`报告: ${rp}`);
}
await page.emulateMedia({ media: "print" });
await page.pdf({ path: outPdf, preferCSSPageSize: true, printBackground: true });
await browser.close();

console.log(`PDF: ${outPdf}`);
console.log(`passes ${report.passes}; errors ${report.errors.length}; warnings ${report.warnings.length}`);
for (const e of report.errors) console.log("  ERROR " + e);
for (const w of report.warnings) console.log("  WARN  " + w);
if (report.leading) console.log("leading:", JSON.stringify(report.leading));
console.log("notes by page:", JSON.stringify(report.notesByPage));
console.log("last frames:", JSON.stringify(report.lastFrame));
if (report.errors.length) process.exit(1);
