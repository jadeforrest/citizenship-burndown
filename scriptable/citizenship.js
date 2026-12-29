// Citizenship: iPhone widget for the Scriptable app.
//
// When the 2025-07 cohort's urgent cases (those processed before the sweep
// arrives) go: the month half have gone (50%), the month all have (100%), and
// how both moved over the last monthly IRCC feeds. The Scriptable twin of the
// Claude widget in widget/widget.js.
//
// Reads citizenship.json from Scriptable's iCloud folder, which flpt_watch.py
// writes hourly (burndown.write_widget). Until that file has the `urgent` key,
// or when iCloud can't deliver it, the widget shows the last figures it saw,
// or SNAPSHOT.
//
// Runs through a Scriptable loader script, which supplies readCached(path, fm):
// the file's text from iCloud, or the phone's last copy of it. It also runs
// pasted straight into Scriptable, without one.
//
// Small, medium, large, and the three lock-screen sizes.

const FILE = "citizenship.json";
const SNAPSHOT = {
  cohort: "2025-07", period: "2026-12", updated: "December 7, 2026",
  urgent: {
    share: 24, half: "2027-09", all: "2028-08",
    trend: [
      { period: "2026-07", half: "2027-06", all: "2028-08" },
      { period: "2026-08", half: "2027-12", all: "2029-10" },
      { period: "2026-09", half: "2029-03", all: "2034-02" },
      { period: "2026-10", half: "2028-02", all: "2029-09" },
      { period: "2026-11", half: "2027-11", all: "2029-01" },
      { period: "2026-12", half: "2027-09", all: "2028-08" },
    ],
  },
};

const pair = (light, dark) => Color.dynamic(new Color(light), new Color(dark));
const GROUND = pair("#FFFFFF", "#1C1C1E");
const INK = pair("#1C1C1E", "#F2F2F2");
const GRAY = pair("#606062", "#B2B2B3");
const RED = pair("#C8102E", "#FF6B5E");
const WASH = pair("#FBE7E5", "#3A2220");
const GREEN = pair("#1E7B34", "#5FD97A");
// The chart is a picture, which can't follow light and dark mode, so its two
// colors are ones that read on both grounds.
const LINE_HALF = new Color("#E5404A");
const LINE_ALL = new Color("#8E8E93");

// ---- Data ----------------------------------------------------------------

const isMonth = m => typeof m === "string" && /^\d{4}-\d{2}$/.test(m);
const index = m => +m.slice(0, 4) * 12 + +m.slice(5, 7) - 1; // "2028-10" -> a month count
const NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const monthName = m => NAMES[+m.slice(5, 7) - 1];
const sayMonth = m => isMonth(m) ? `${monthName(m)} ${m.slice(0, 4)}` : m === "never" ? "Never" : "—";

const sweepIsHere = feed => ["now", "passed"].includes(feed?.rows?.[0]?.value);
const usable = feed => Boolean(feed?.urgent) || sweepIsHere(feed);

async function readICloud() {
  const fm = FileManager.iCloud();
  const path = fm.joinPath(fm.documentsDirectory(), FILE);
  if (typeof readCached === "function") {
    const text = await readCached(path, fm);
    return text === null ? null : JSON.parse(text);
  }
  if (!fm.fileExists(path)) return null;
  // iCloud can hang with no signal, and a widget only gets a few seconds.
  const arrived = await Promise.race([
    fm.downloadFileFromiCloud(path).then(() => true),
    new Promise(done => Timer.schedule(5000, false, () => done(false))),
  ]);
  return arrived ? JSON.parse(fm.readString(path)) : null;
}

async function load() {
  const fm = FileManager.local();
  const saved = fm.joinPath(fm.libraryDirectory(), "citizenship-countdown.json");
  try {
    const feed = await readICloud();
    if (usable(feed)) {
      fm.writeString(saved, JSON.stringify(feed));
      return feed;
    }
  } catch (e) {
    console.warn(`iCloud: ${e}`);
  }
  try {
    if (fm.fileExists(saved)) return JSON.parse(fm.readString(saved));
  } catch (e) {
    console.warn(`Saved copy: ${e}`);
  }
  return SNAPSHOT;
}

function facts(feed, now = new Date()) {
  const urgent = feed.urgent;
  const over = !urgent && sweepIsHere(feed);
  const trend = (urgent?.trend ?? []).filter(p => isMonth(p.period) && isMonth(p.half));
  const left = isMonth(urgent?.half)
    ? index(urgent.half) - (now.getFullYear() * 12 + now.getMonth()) : null;
  const [prev, last] = trend.length > 1 ? trend.slice(-2) : [];
  const moved = key => prev && isMonth(prev[key]) && isMonth(last[key])
    ? index(last[key]) - index(prev[key]) : null;
  const say = n => n === null ? "" : n === 0 ? "No change"
    : `${Math.abs(n)} mo ${n < 0 ? "sooner" : "later"}`;
  const countdown = (due, unit) => over ? "Over" : left === null ? "—" : left <= 0 ? due : unit(left);
  return {
    cohort: feed.cohort ?? SNAPSHOT.cohort, trend, left,
    months: countdown("Due now", n => `${n} month${n === 1 ? "" : "s"}`),
    short: countdown("Due", n => `${n} mo`),
    number: countdown("Due", String),
    stamp: over ? "Sweep here" : isMonth(urgent?.half) ? sayMonth(urgent.half) : "Waiting",
    all: sayMonth(urgent?.all),
    share: Number.isFinite(urgent?.share) ? `${urgent.share}%` : "—",
    moved: moved("half"), shift: say(moved("half")),
    movedAll: moved("all"), shiftAll: say(moved("all")),
    since: prev ? monthName(prev.period) : "",
    updated: (feed.updated ?? "").replace(/, \d{4}$/, ""),
  };
}

// ---- Parts ---------------------------------------------------------------

function put(stack, text, size, color, weight = "regular", minScale = 1) {
  const t = stack.addText(text);
  t.font = { regular: Font.systemFont, semibold: Font.semiboldSystemFont,
             bold: Font.boldSystemFont }[weight](size);
  t.textColor = color;
  t.lineLimit = 1;
  t.minimumScaleFactor = minScale;
  return t;
}

function column(parent, width = 0) {
  const s = parent.addStack();
  s.layoutVertically();
  if (width) s.size = new Size(width, 0);
  return s;
}

function row(parent, width, height) {
  const s = parent.addStack();
  s.size = new Size(width, height);
  s.centerAlignContent();
  return s;
}

function stamp(parent, text, size, width, height) {
  const s = row(parent, width, height);
  s.backgroundColor = WASH;
  s.borderColor = RED;
  s.borderWidth = 2;
  s.cornerRadius = 12;
  s.setPadding(0, 8, 0, 8);
  put(s, text, size, RED, "bold", 0.7);
}

// Both months at each feed, on one scale: 50% in red, 100% in gray.
function chartImage(trend, width, height) {
  const ctx = new DrawContext();
  ctx.size = new Size(width, height);
  ctx.opaque = false;
  ctx.respectScreenScale = true;
  const values = trend.flatMap(p => [p.half, p.all]).filter(isMonth).map(index);
  const low = Math.min(...values), span = Math.max(1, Math.max(...values) - low);
  const inset = 6, cell = width / trend.length;
  const at = (i, m) => new Point(cell * (i + 0.5),
    height - inset - (index(m) - low) / span * (height - 2 * inset));
  const line = (key, color) => {
    const points = trend.map((p, i) => isMonth(p[key]) ? at(i, p[key]) : null).filter(Boolean);
    if (!points.length) return;
    const path = new Path();
    path.move(points[0]);
    points.slice(1).forEach(p => path.addLine(p));
    ctx.addPath(path);
    ctx.setStrokeColor(color);
    ctx.setLineWidth(3);
    ctx.strokePath();
    const end = points[points.length - 1];
    ctx.setFillColor(color);
    ctx.fillEllipse(new Rect(end.x - 5, end.y - 5, 10, 10));
  };
  line("all", LINE_ALL);
  line("half", LINE_HALF);
  return ctx.getImage();
}

function chart(parent, f, width, height, narrow) {
  if (f.trend.length < 2) {
    put(row(parent, width, height), "Trend soon", 13, GRAY);
    return;
  }
  const picture = parent.addImage(chartImage(f.trend, width, height - 16));
  picture.imageSize = new Size(width, height - 16);
  const names = row(parent, width, 16);
  for (const p of f.trend) {
    const name = monthName(p.period);
    put(row(names, width / f.trend.length, 16), narrow ? name[0] : name, 13, GRAY);
  }
}

// ---- Home Screen ---------------------------------------------------------

function small(w, f, width) {
  put(w, "Urgent, 50% in", 15, GRAY, "regular", 0.8);
  put(w, f.short, 34, INK, "bold", 0.7);
  w.addSpacer();
  stamp(w, f.stamp, 17, width, 32);
  w.addSpacer();
  put(w, `100% ${f.all}`, 13, GRAY, "regular", 0.8);
}

function medium(w, f, width) {
  const leftWidth = 160, rightWidth = width - leftWidth - 16;
  const body = w.addStack();
  body.topAlignContent();
  const left = column(body, leftWidth);
  const title = row(left, leftWidth, 20);
  put(title, `Urgent ${f.cohort} in`, 15, GRAY, "regular", 0.8);
  title.addSpacer();
  left.addSpacer(2);
  const hero = row(left, leftWidth, 36);
  put(hero, f.months, 28, INK, "bold", 0.7);
  hero.addSpacer();
  left.addSpacer(8);
  stamp(left, (f.left === null ? "" : "50% ") + f.stamp, 15, leftWidth, 32);
  left.addSpacer(10);
  const foot = row(left, leftWidth, 18);
  put(foot, `100% by ${f.all}`, 13, GRAY, "regular", 0.8);
  foot.addSpacer();
  body.addSpacer(16);
  const right = column(body, rightWidth);
  const change = (text, color) => {
    const s = row(right, rightWidth, 18);
    put(s, text, 13, color, "semibold", 0.8);
    s.addSpacer();
  };
  change(f.shiftAll ? `All ${f.shiftAll}` : " ", GRAY);
  right.addSpacer(4);
  chart(right, f, rightWidth, 82, true);
  right.addSpacer(4);
  change(f.shift ? `Half ${f.shift}` : " ", RED);
}

function large(w, f, width) {
  const head = row(w, width, 66);
  head.topAlignContent();
  const left = column(head);
  put(left, `Urgent ${f.cohort} in`, 15, GRAY, "regular", 0.8);
  put(left, f.months, 34, INK, "bold", 0.7);
  head.addSpacer();
  const right = column(head, 140);
  stamp(right, (f.left === null ? "" : "50% ") + f.stamp, 17, 140, 40);
  right.addSpacer(4);
  const date = row(right, 140, 18);
  date.addSpacer();
  put(date, f.updated ? `IRCC ${f.updated}` : " ", 13, GRAY, "regular", 0.8);
  w.addSpacer(10);
  const title = row(w, width, 20);
  put(title, "Estimate by feed", 13, GRAY);
  title.addSpacer();
  put(title, "50%", 13, RED, "bold");
  title.addSpacer(8);
  put(title, "100%", 13, GRAY, "semibold");
  w.addSpacer(4);
  chart(w, f, width, 92, false);
  w.addSpacer(8);
  const tone = n => n === null ? INK : n > 0 ? RED : GREEN;
  const fact = (name, value, color = INK) => {
    const s = row(w, width, 27);
    put(s, name, 15, GRAY, "regular", 0.8);
    s.addSpacer();
    put(s, value, 15, color, "semibold");
  };
  const since = f.since ? ` since ${f.since}` : " change";
  fact("100%, as the sweep arrives", f.all);
  fact(`50%${since}`, f.shift || "—", tone(f.moved));
  fact(`100%${since}`, f.shiftAll || "—", tone(f.movedAll));
  fact("Share of cases that are urgent", f.share);
}

// The widget's width in points, by the phone's: iOS gives it no other way.
function widgetWidth(family) {
  const { width, height } = Device.screenSize();
  const [one, two] = {
    "320x568": [141, 292], "375x667": [148, 321], "360x780": [155, 329],
    "375x812": [155, 329], "414x736": [159, 348], "390x844": [158, 338],
    "393x852": [158, 338], "402x874": [162, 342], "414x896": [169, 360],
    "428x926": [170, 364], "430x932": [170, 364], "440x956": [170, 364],
  }[`${Math.min(width, height)}x${Math.max(width, height)}`] ?? [155, 329];
  return family === "small" ? one : two;
}

function homeWidget(f, family) {
  const w = new ListWidget();
  w.backgroundColor = GROUND;
  w.setPadding(16, 16, 16, 16);
  const draw = { small, medium }[family] ?? large;
  draw(w, f, widgetWidth(family) - 32);
  return w;
}

// ---- Lock Screen ---------------------------------------------------------

function lockWidget(f, family) {
  const w = new ListWidget();
  const white = Color.white();
  if (family === "accessoryInline") {
    w.addText(`Urgent 50% ${f.stamp}`);
  } else if (family === "accessoryCircular") {
    w.addAccessoryWidgetBackground = true;
    put(w, f.number, 20, white, "bold", 0.6).centerAlignText();
    put(w, "months", 11, white, "regular", 0.6).centerAlignText();
  } else {
    put(w, `Urgent ${f.cohort}`, 15, white, "semibold", 0.6);
    put(w, `50% ${f.stamp}`, 15, white, "regular", 0.6);
    put(w, `100% ${f.all}`, 15, white, "regular", 0.6).textOpacity = 0.7;
  }
  return w;
}

// ---- Run -----------------------------------------------------------------

const family = config.widgetFamily ?? "medium";
const f = facts(await load());
const widget = family.startsWith("accessory") ? lockWidget(f, family) : homeWidget(f, family);
widget.refreshAfterDate = new Date(Date.now() + 6 * 3600e3);

if (config.runsInWidget || config.runsInAccessoryWidget) {
  Script.setWidget(widget);
} else {
  const menu = new Alert();
  menu.title = "Preview";
  ["Small", "Medium", "Large"].forEach(size => menu.addAction(size));
  menu.addCancelAction("Cancel");
  const pick = await menu.presentSheet();
  if (pick === 0) await homeWidget(f, "small").presentSmall();
  if (pick === 1) await homeWidget(f, "medium").presentMedium();
  if (pick === 2) await homeWidget(f, "large").presentLarge();
}
Script.complete();
