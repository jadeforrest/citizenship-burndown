// Urgent citizenship countdown: when the 2025-07 cohort's urgent cases (those
// processed before the sweep arrives) go: the month half have gone (50%), the
// month all have (100%, the sweep's arrival), and how both moved over the last
// monthly IRCC feeds. data.json comes from citizenship-burndown's
// `burndown.py --iphone` (its `urgent` key), republished by the daily
// citizenship-artifact task when the feed changes.
const FULL = { maxWidth: "infinity", maxHeight: "infinity" };
const LEFT = { maxWidth: "infinity", frameAlign: "leading" };
const P = (light, dark) => ({ light, dark });
const RED = P("#C8102E", "#FF6B5E"), WASH = P("#FBE7E5", "#3A2220"), GREEN = P("#1E7B34", "#5FD97A");
const system = ({ ground = { light: "#FFFFFF", dark: "#1F1F1F" }, well = { light: "#F4F4F4", dark: "#2C2C2C" }, ink = { light: "#1A1A1A", dark: "#EFEFEF" }, gray = { light: "#1A1A1AB3", dark: "#EFEFEFB3" }, accent = ink, muted = { light: "#1A1A1A9E", dark: "#EFEFEF8C" } } = {}) => {
  const t = (s, font, weight, o = {}) => Text(String(s), { font, weight, color: ink, lineLimit: 1, ...o });
  return { ground, well, ink, gray, accent, muted, t, second: (s, font = 15, o = {}) => t(s, font, "regular", { color: gray, ...o }),
    hero: (label, value, font = 34, o = {}) => VStack({ align: "leading", spacing: 2 }, t(label, 15, "regular", { color: gray }), t(value, font, "bold", { contentTransition: "numericText", accentable: true, ...o })),
    root: { containerBackground: { linear: [ground, ground] }, tint: accent, color: ink, lineGap: 3, padding: 4, ...FULL } }; };
const { t, second, hero, muted, gray, root: base } = system({ ground: P("#FFFFFF", "#1C1C1E"), ink: P("#1C1C1E", "#F2F2F2"), gray: P("#1C1C1EB3", "#F2F2F2B3"), muted: P("#1C1C1E9E", "#F2F2F28C"), accent: RED });

const MONTH = /^\d{4}-\d{2}$/, isMonth = m => typeof m === "string" && MONTH.test(m);
const FORMATS = new Map(), formatOf = (locale, options) => { const key = locale + JSON.stringify(options); if (!FORMATS.has(key)) FORMATS.set(key, new Intl.DateTimeFormat(locale, options)); return FORMATS.get(key); };
const idx = m => +m.slice(0, 4) * 12 + +m.slice(5, 7) - 1;                       // "2028-10" -> a month count
const label = i => Math.floor(i / 12) + "-" + String(i % 12 + 1).padStart(2, "0");
const sayMonth = (m, locale, month = "short") => isMonth(m) ? formatOf(locale, { month, year: "numeric", timeZone: "UTC" }).format(new Date(Date.UTC(+m.slice(0, 4), +m.slice(5, 7) - 1, 15))) : m === "never" ? "Never" : "—";
const nowMonth = (now, zone) => { const p = {}; for (const { type, value } of formatOf("en-US", { timeZone: zone, year: "numeric", month: "numeric" }).formatToParts(new Date(now))) p[type] = +value; return p.year * 12 + p.month - 1; };
const midnights = (now, n = 3) => Array.from({ length: n }, (_, i) => { const d = new Date(now); return { at: new Date(d.getFullYear(), d.getMonth(), d.getDate() + i + 1).getTime() + 1000, state: {} }; });

// A feed from before the `urgent` key still has the sweep's arrival and the
// share gone by then, which give both months (burndown.py's urgent_odds), but no trend.
const fromArrival = d => {
  const a = d?.arrives, s = a?.chance / 100;
  if (!isMonth(a?.when) || !isMonth(d.period) || !(s > 0 && s < 1)) return null;
  const months = idx(a.when) - idx(d.period);
  return { share: a.chance, half: label(idx(d.period) + Math.round(months * Math.log(1 - s / 2) / Math.log(1 - s))), all: a.when, trend: [] };
};

// Everything render() needs, worked out once from the saved feed.
function facts(ctx) {
  const d = ctx.state.data, loc = ctx.locale;
  const u = d?.urgent && typeof d.urgent === "object" ? d.urgent : fromArrival(d);
  const over = !u && ["now", "passed"].includes(d?.arrives?.when);                // no urgent cases once the sweep is here
  const trend = Array.isArray(u?.trend) ? u.trend.filter(p => p && isMonth(p.period) && isMonth(p.half)) : [];
  const left = isMonth(u?.half) ? idx(u.half) - nowMonth(ctx.now, ctx.timeZone) : null;
  const [prev, last] = trend.length > 1 ? trend.slice(-2) : [];
  const moved = key => prev && isMonth(prev[key]) && isMonth(last[key]) ? idx(last[key]) - idx(prev[key]) : null;
  const say = n => n == null ? "" : n === 0 ? "No change" : Math.abs(n) + " mo " + (n < 0 ? "sooner" : "later");
  return {
    cohort: typeof d?.cohort === "string" ? d.cohort : "2025-07", left, trend, over,
    months: over ? "Over" : left == null ? "—" : left <= 0 ? "Due now" : left + (left === 1 ? " month" : " months"),
    short: over ? "Over" : left == null ? "—" : left <= 0 ? "Due" : left + " mo",
    stamp: over ? "Sweep here" : isMonth(u?.half) ? sayMonth(u.half, loc) : "Waiting",
    all: sayMonth(u?.all, loc), share: Number.isFinite(u?.share) ? u.share + "%" : "—",
    moved: moved("half"), shift: say(moved("half")), movedAll: moved("all"), shiftAll: say(moved("all")),
    since: prev ? sayMonth(prev.period, loc).split(" ")[0] : "",
    updated: typeof d?.updated === "string" ? d.updated.replace(/, \d{4}$/, "") : "",
  };
}

const stamp = (f, font, h, o = {}, odds = "") => ZStack({ height: h, ...o },
  RoundedRectangle({ radius: "concentric", fill: WASH }), RoundedRectangle({ radius: "concentric", stroke: RED, lineWidth: 2 }),
  t((f.left == null ? "" : odds) + f.stamp, font, "bold", { color: RED, minScale: 0.8, padding: { horizontal: 10 } }));
const tone = n => n > 0 ? RED : GREEN;
// Both months at each feed: 50% in red, 100% in gray above it. One chart per
// line, laid over each other on one scale: a chart with series picks its own
// colors. The month names are a row of equal cells, as wide as the chart's.
const chart = (f, ctx, h, narrow = false) => {
  if (f.trend.length < 2) return ZStack({ height: h, maxWidth: "infinity" }, second("Trend soon", 13));
  const months = f.trend.flatMap(p => [p.half, p.all]).filter(isMonth).map(idx), low = Math.min(...months), high = Math.max(...months);
  const pad = Math.max(1, (high - low) * 0.08), domain = [low - pad, high + pad];
  const line = (key, color) => Chart({ type: "line", height: h - 18, maxWidth: "infinity", domain, color, lineWidth: 3, xAxis: false, yAxis: false, mark: { at: -1, dot: 8 },
    data: f.trend.filter(p => isMonth(p[key])).map(p => ({ x: p.period, y: idx(p[key]) })) });
  return VStack({ spacing: 2, height: h, maxWidth: "infinity" },
    ZStack({ height: h - 18, maxWidth: "infinity" }, f.trend.every(p => isMonth(p.all)) ? line("all", gray) : null, line("half", RED)),
    HStack({ spacing: 0, height: 16, maxWidth: "infinity" }, f.trend.map(p =>
      t(sayMonth(p.period, ctx.locale, narrow ? "narrow" : "short").split(" ")[0], 13, "regular", { color: muted, maxWidth: "infinity" }))));
};
const key = () => HStack({ spacing: 8, fixedSize: true }, t("50%", 13, "bold", { color: RED }), t("100%", 13, "semibold", { color: gray }));
const chartBlock = (f, ctx, h) => VStack({ spacing: 4, ...LEFT },
  HStack({ height: 20, spacing: 8, ...LEFT }, second("Estimate by feed", 13, LEFT), key()), chart(f, ctx, h));
// Medium: each line's change since the last feed, in its color, on its side of the chart.
const chartWithChanges = (f, ctx, h) => VStack({ align: "leading", spacing: 4, ...LEFT },
  t("All " + f.shiftAll, 13, "semibold", { color: gray, height: 20, hidden: !f.shiftAll }), chart(f, ctx, h, true),
  t("Half " + f.shift, 13, "semibold", { color: RED, height: 20, hidden: !f.shift }));
const head = f => HStack({ align: "top", spacing: 12, ...LEFT },
  VStack({ align: "leading", spacing: 2, ...LEFT }, hero("Urgent " + f.cohort + " in", f.months, 34, { minScale: 0.8 })),
  VStack({ align: "trailing", spacing: 4 }, stamp(f, 17, 40, { width: 140 }, "50% "), second(f.updated ? "IRCC " + f.updated : "", 13)));
const row = (name, value, o = {}) => HStack({ height: 28, spacing: 8, ...LEFT }, second(name, 15, LEFT), t(value, 15, "semibold", { fixedSize: true, ...o }));
const rows = f => [
  row("100%, as the sweep arrives", f.all),
  row(f.since ? "50% since " + f.since : "50% change", f.shift || "—", f.shift ? { color: tone(f.moved) } : {}),
  row(f.since ? "100% since " + f.since : "100% change", f.shiftAll || "—", f.shiftAll ? { color: tone(f.movedAll) } : {}),
  row("Share of cases that are urgent", f.share)];
const col = (s, weight, o = {}) => t(s, 15, weight, { width: 80, textAlign: "trailing", frameAlign: "trailing", monospacedDigit: true, ...o });
const history = (f, ctx) => VStack({ spacing: 0, ...LEFT },
  HStack({ height: 24, spacing: 8, ...LEFT }, second("Monthly feed", 13, LEFT), col("50%", "bold", { font: 13, color: RED }), col("100%", "semibold", { font: 13, color: gray })),
  [...f.trend].reverse().map(p => HStack({ height: 24, spacing: 8, ...LEFT }, second(sayMonth(p.period, ctx.locale), 15, LEFT),
    col(sayMonth(p.half, ctx.locale), "semibold"), col(sayMonth(p.all, ctx.locale), "regular"))));

widget = {
  layout: 2,
  initialState: { data: null },
  refreshMinutes: 720,
  async load(ctx) {
    const d = storage.get("data", null);
    ctx.state.data = d && typeof d === "object" ? { cohort: d.cohort, period: d.period, updated: d.updated, arrives: d.arrives, urgent: d.urgent } : null;
  },
  timeline(ctx) { return midnights(ctx.now); },
  render(ctx) {
    const f = facts(ctx), fam = ctx.family, root = { ...base, align: "leading", spacing: 0 }, gap = n => Spacer({ minLength: n });
    if (fam === "small") return VStack(root,
      second("Urgent, 50% in", 15, { minScale: 0.8 }), t(f.short, 34, "bold", { accentable: true, contentTransition: "numericText" }), gap(4),
      stamp(f, 17, 32, { maxWidth: "infinity", margin: { horizontal: -4 } }), gap(4),
      second("100% " + f.all, 13, { height: 22 }));
    if (fam === "medium") return HStack({ ...root, align: "top", spacing: 16 },
      VStack({ align: "leading", spacing: 0, width: 160, maxHeight: "infinity" },
        second("Urgent " + f.cohort + " in", 15), t(f.months, 28, "bold", { accentable: true, minScale: 0.8, contentTransition: "numericText" }), gap(8),
        stamp(f, 15, 32, { maxWidth: "infinity", margin: { leading: -4 } }, "50% "), gap(4), second("100% by " + f.all, 13)),
      chartWithChanges(f, ctx, 70));
    if (fam === "extraWide") return HStack({ ...root, align: "top", spacing: 32 },
      VStack({ spacing: 16, ...FULL }, head(f), chartBlock(f, ctx, 190), gap(0)),
      VStack({ spacing: 12, ...FULL }, VStack({ spacing: 0 }, rows(f)), history(f, ctx), gap(0)));
    const top = [head(f), gap(12), chartBlock(f, ctx, fam === "extraLarge" ? 110 : 90), gap(12), VStack({ spacing: 0 }, rows(f))];
    if (fam === "large") return VStack(root, top);
    return VStack(root, top, gap(16), history(f, ctx));
  },
  extraWide: ctx => widget.render(ctx),
  lockScreen: {
    circular: ctx => { const f = facts(ctx); return VStack({ spacing: 0 }, Text(f.over ? "Over" : f.left == null ? "—" : f.left <= 0 ? "Due" : String(f.left), { font: 20, weight: "bold", lineLimit: 1, minScale: 0.6 }), Text("months", { font: 11, color: "secondary" })); },
    rectangular: ctx => { const f = facts(ctx); return VStack({ align: "leading", spacing: 0, maxWidth: "infinity", frameAlign: "leading" },
      Text("Urgent " + f.cohort, { font: 15, weight: "semibold", lineLimit: 1 }),
      Text("50% " + f.stamp, { font: 15, lineLimit: 1, minScale: 0.6 }),
      Text("100% " + f.all, { font: 15, lineLimit: 1, minScale: 0.6, color: "secondary" })); },
    inline: ctx => Text("Urgent 50% " + facts(ctx).stamp),
  },
};
