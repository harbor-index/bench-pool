/* Translate authored UI chrome independently of exported benchmark records. */
const preference = new URLSearchParams(location.search).get("lang");
export const chinese = preference === "zh";
let labels = {};
let prose = {};
let protectedNames = new Set();
export const englishProse = new WeakMap();

const months = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(" ");
const dateZh = (day, month, year) => (year ? year + "年" : "") + (months.indexOf(month) + 1) + "月" + (day ? day + "日" : "");
const patterns = [
  [/^(· )?([\d,]+) public \/ ([\d,]+) total$/, "$1公开 $2 题 / 共 $3 题"],
  [/^(· )?([\d,]+) total$/, "$1共 $2 题"],
  [/^Automatic criteria · (.+)$/, (_, criterion) => "自动分档标准 · " + translate(criterion)],
  [/^and (.+) more · (.+) in Harbor$/, "另有 $1 项 · $2 项已收录于 Harbor"],
  [/^in 7d · (.+) in 30d$/, "项（近 7 天）· $1 项（近 30 天）"],
  [/^arrived on (.+)$/, "项新增于 $1"],
  [/^([\d,]+) areas$/, "$1 个领域"],
  [/^Read from the team's sheet on (.+), with live pull request states from GitHub\. Click any pipeline stage to filter rows\.$/, "清单更新于 $1，PR 状态来自 GitHub。点击任一阶段可筛选条目。"],
  [/^· ([\d,]+) awaiting review$/, "· $1 项待研读"],
  [/^([\d,]+) candidates · ([\d,]+) awaiting review · ([\d,]+) unreadable · ([\d,]+) excluded$/, "候选 $1 项 · 待研读 $2 项 · 材料不足 $3 项 · 未入选 $4 项"],
  [/^([\d,]+) awaiting review · ([\d,]+) unreadable · ([\d,]+) excluded$/, "待研读 $1 项 · 材料不足 $2 项 · 未入选 $3 项"],
  [/^Last (\d+) days\. Average ~(\d+) benchmarks per day\.$/, "近 $1 天平均每天新增约 $2 个 benchmark。"],
  [/^([\d,]+) \/ (7|30)d$/, "近 $2 天共 $1 项"],
  [/^Filtering to (.+)\. Click the bar again to clear\.$/, "仅展示 $1 的新增记录。再次点击该柱形可取消筛选。"],
  [/^Day: (.+)$/, "日期：$1"],
  [/^(.+): (\d+) arrived$/, "$1 新增 $2 项"],
  [/^Profiled by (.+)\.$/, "研读模型与记录数：$1。"],
  [/^Packaged by (.+)\.$/, (_, by) => "打包方：" + (labels[by] || by)],
  [/^Adapter List (v[\d.]+), row (\d+)$/, "适配清单 $1，第 $2 行"],
  [/^Published (.+) · first seen (.+) ·$/, "发布于 $1 · 首次发现于 $2 ·"],
  [/^A paper, README or project page still needs review\. One of (.+) waiting in (.+)\.$/, (_, n, area) => "论文、README 或项目页尚待研读。" + (labels[area] || area) + "领域共有 " + n + " 项待研读。"],

  [/^· (.+) filtered out$/, "· 已筛除 $1 项"],
  [/^(.+) benchmarks? matching “(.+)”\.$/, "找到 $1 个与“$2”匹配的 benchmark。"],
  [/^No benchmarks matched “(.+)”\.$/, "没有找到与“$1”匹配的 benchmark。"],
  [/^Covers all (.+) benchmarks, versions and subsets including those not read yet\.$/, "搜索范围涵盖全部 $1 个 benchmark、版本和子集，包括尚未研读的记录。"],
  [/^Part of (.+)$/, "属于 $1"],
  [/^All (.+) results →$/, "查看全部 $1 条结果 →"],
  [/^([1-6])\. (.+)$/, (_, n, title) => n + ". " + (labels[title] || title)],

  // priority reasons: written by the pipeline from fixed templates, with numbers that change every day
  [/^Named on the (.+) model card \((.+?)\)$/, "$1 模型卡提及 ($2)"],
  [/^Named on the (.+) model card$/, "$1 模型卡提及"],
  [/^Named on (\d+) frontier model cards in the last (\d+) months, most recently (.+?)(?: \(as (.+)\))?$/, (_, n, mo, last, via) => "近 " + mo + " 个月有 " + n + " 份前沿模型卡提及，最近为 " + last + (via ? "（以 " + via + " 的名义）" : "")],
  [/^Tracked by (.+)$/, (_, s) => "收录于 " + s.replace(/, and by /g, "；").replace(/ and /g, "、").replace(/ as /g, "，名称为 ")],
  [/^([\d,]+) GitHub stars, \+([\d,]+) in the last month$/, "$1 个 GitHub 星标，近一个月增加 $2"],
  [/^([\d,]+) citations, \+([\d,]+) in the last month$/, "$1 次引用，近一个月增加 $2"],
  [/^Published today$/, "今天发布"],
  [/^Published (\d+) days? ago$/, "$1 天前发布"],
  [/^First seen today$/, "今天首次发现"],
  [/^First seen (\d+) days? ago$/, "$1 天前首次发现"],
  [/^Best known score ([\d.]+)% (in the paper|on a model card|on a leaderboard)(?: \((.+?)\))?(?:: (far from solved|room to improve|close to solved))?$/, (_, p, src, via, tail) =>
    "最佳得分 " + p + "%（" + ({ "in the paper": "论文报告", "on a model card": "来自模型卡", "on a leaderboard": "来自排行榜" })[src] + (via ? "，" + via : "") + "）" +
    (tail ? "：" + ({ "far from solved": "远未解决", "room to improve": "仍有提升空间", "close to solved": "接近解决" })[tail] : "")],
  [/^No adapter merged or in progress yet in (.+)$/, (_, a) => (labels[a] || a) + "领域尚无已合并或进行中的适配"],
  [/^Only (\d+) adapters? merged or in progress in (.+)$/, (_, n, a) => (labels[a] || a) + "领域仅有 " + n + " 项适配已合并或正在进行"],
  [/^Best known (in the paper|on a model card|on a leaderboard)(.*)$/, (_, src, rest) => "最佳得分" + ({ "in the paper": "，论文报告", "on a model card": "，来自模型卡", "on a leaderboard": "，来自排行榜" })[src] + rest],
  [/^\+(\d+) more$/, "另有 $1 个"],
  [/^Show (\d+) more$/, "再显示 $1 项"],
  [/^(· )?([\d,]+) tasks$/, "$1$2 个任务"],

  [/^([\d,]+) benchmarks?$/, "$1 个 benchmark"],
  [/^([\d,]+) candidates?$/, "$1 个候选 benchmark"],
  [/^([\d,]+) tasks?$/, "$1 个任务"],
  [/^([\d,]+) citations?$/, "$1 次引用"],
  [/^([\d,]+) GitHub stars?$/, "$1 个 GitHub 星标"],
  [/^([\d,]+) (?:frontier )?model cards?$/, "$1 份模型卡"],
  [/^([\d,]+) sheet rows$/, "清单共 $1 行"],
  [/^([\d.]+)% Harbor cov\.$/, "Harbor 覆盖率 $1%"],
  [/^([\d.]+)% headroom$/, "提升空间 $1%"],
  [/^Priority Spotlight · (.*)$/, "优先推荐 · $1"],
  [/^Suggested \((.*)\)$/, "建议适配（$1）"],
  [/^Compare \((.*)\)$/, "对比（$1）"],
  [/^Best known score: (.*)% \((.*)% headroom\)$/, "最佳得分 $1%（提升空间 $2%）"],
  [/^(\d+) (Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)(?: (\d{4}))?$/, (_, day, m, y) => dateZh(day,m,y)],
  [/^([\d,]+) benchmarks? arrived in the last (\d+) days\. ([\d,]+) (?:are candidates|is a candidate)\.$/, "近 $2 天新增 $1 个 benchmark，其中 $3 个入选。"],
  [/^([\d,]+) benchmarks? arrived on (.+)\. ([\d,]+) (?:are candidates|is a candidate)\.$/, "$2 新增 $1 个 benchmark，其中 $3 个入选。"],
  [/^Harbor Index · Sources reviewed for ([\d,]+) of ([\d,]+) benchmarks · (.*)$/, "Harbor Index · 已研读 $1 / $2 个 benchmark 的正文 · $3"],
];

function translate(value) {
  const clean = value.trim().replace(/\s+/g, " ");
  if (!clean || protectedNames.has(clean)) return value;
  let result = Object.hasOwn(labels, clean) ? labels[clean] : undefined;
  if (!result && clean.endsWith(".") && Object.hasOwn(labels, clean.slice(0,-1))) result = labels[clean.slice(0,-1)] + "。";
  if (!result) {
    for (const [pattern, replacement] of patterns) {
      if (pattern.test(clean)) { result = clean.replace(pattern, replacement); break; }
    }
  }
  return result ? value.replace(value.trim(), result) : value;
}

const skip = "script,style,code,[lang=en],[translate=no],blockquote:not(.pull),#language,.nm-t,.dg-n,.bm-name,.ic-nm";
const attrs = ["aria-label","placeholder","title"];
export function translateTree(root) {
  if (!root.parentElement && root !== document.body) return;
  if ((root.parentElement || root).closest(skip)) return;
  if (root.nodeType === Node.TEXT_NODE) {
    const next = translate(root.nodeValue);
    if (next !== root.nodeValue) root.nodeValue = next;
    return;
  }
  if (root.nodeType !== Node.ELEMENT_NODE || root.matches(skip)) return;
  for (const attr of attrs) {
    if (root.hasAttribute(attr)) {
      const current = root.getAttribute(attr), next = translate(current);
      if (next !== current) root.setAttribute(attr, next);
    }
  }
  for (const child of root.childNodes) translateTree(child);
}

async function dictionary(file) {
  const r = await fetch(new URL("../" + file, import.meta.url));
  if (!r.ok) throw new Error("Could not load " + file);
  return r.json();
}

export async function loadLabels() {
  if (chinese) labels = await dictionary("zh-ui.json");
}

export function registerDomains(areas) {
  if (!chinese) return;
  for (const a of areas) {
    if (a.name_zh) labels[a.name] = a.name_zh;
    Object.assign(labels, a.subs_zh);
  }
}

export async function loadProse() {
  if (chinese) prose = await dictionary("zh-data.json");
}

export function localizePage(index) {
  if (!chinese) return;
  protectedNames = new Set(index.map(b => b.name));
  translateTree(document.body);
  new MutationObserver(records => {
    for (const m of records) {
      if (m.type === "childList") m.addedNodes.forEach(translateTree);
      else if (m.type === "attributes") {
        const val = m.target.getAttribute(m.attributeName);
        if (val && !m.target.closest(skip)) {
          const next = translate(val);
          if (next !== val) m.target.setAttribute(m.attributeName, next);
        }
      } else translateTree(m.target);
    }
  }).observe(document.body, {subtree:true, childList:true, characterData:true, attributes:true, attributeFilter:attrs});
}

const fields = new Set(["problem", "highlight", "design", "summary", "why_not", "origin_note", "verifier_note", "note", "mismatch"]);
export function localizeRecords(obj) {
  if (!chinese || !obj || typeof obj !== "object") return obj;
  for (const [key, value] of Object.entries(obj)) {
    if (fields.has(key) && typeof value === "string" && Object.hasOwn(prose, value)) {
      if (!englishProse.has(obj)) englishProse.set(obj, {});
      englishProse.get(obj)[key] = value;
      obj[key] = prose[value];
    }
    else if (key === "reasons" && Array.isArray(value)) obj[key] = value.map(s => prose[s] || s);
    else if (!["quotes", "best_reported", "links"].includes(key)) localizeRecords(value);
  }
  return obj;
}
