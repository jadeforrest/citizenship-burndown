// Citizenship countdown: months until the 2025-07 cohort's 50% month, and how
// that estimate moved over the last monthly IRCC feeds. data.json comes from
// citizenship-burndown's `burndown.py --iphone`, republished by the daily
// citizenship-artifact task when the feed changes.
const FULL = { maxWidth: "infinity", maxHeight: "infinity" };
const LEFT = { maxWidth: "infinity", frameAlign: "leading" };
const P = (light, dark) => ({ light, dark });
const RED = P("#C8102E", "#FF6B5E"), WASH = P("#FBE7E5", "#3A2220");
const system = ({ ground = { light: "#FFFFFF", dark: "#1F1F1F" }, well = { light: "#F4F4F4", dark: "#2C2C2C" }, ink = { light: "#1A1A1A", dark: "#EFEFEF" }, gray = { light: "#1A1A1AB3", dark: "#EFEFEFB3" }, accent = ink, muted = { light: "#1A1A1A9E", dark: "#EFEFEF8C" } } = {}) => {
  const t = (s, font, weight, o = {}) => Text(String(s), { font, weight, color: ink, lineLimit: 1, ...o });
  return { ground, well, ink, gray, accent, muted, t, second: (s, font = 15, o = {}) => t(s, font, "regular", { color: gray, ...o }),
    hero: (label, value, font = 34, o = {}) => VStack({ align: "leading", spacing: 2 }, t(label, 15, "regular", { color: gray }), t(value, font, "bold", { contentTransition: "numericText", accentable: true, ...o })),
    root: { containerBackground: { linear: [ground, ground] }, tint: accent, color: ink, lineGap: 3, padding: 4, ...FULL } }; };
const { t, second, hero, muted, root: base } = system({ ground: P("#FFFFFF", "#1C1C1E"), ink: P("#1C1C1E", "#F2F2F2"), gray: P("#1C1C1EB3", "#F2F2F2B3"), muted: P("#1C1C1E9E", "#F2F2F28C"), accent: RED });

const MONTH = /^\d{4}-\d{2}$/;
const FORMATS = new Map(), formatOf = (locale, options) => { const key = locale + JSON.stringify(options); if (!FORMATS.has(key)) FORMATS.set(key, new Intl.DateTimeFormat(locale, options)); return FORMATS.get(key); };
const idx = m => +m.slice(0, 4) * 12 + +m.slice(5, 7) - 1;                       // "2028-10" -> a month count
const sayMonth = (m, locale, month = "short") => MONTH.test(m) ? formatOf(locale, { month, year: "numeric", timeZone: "UTC" }).format(new Date(Date.UTC(+m.slice(0, 4), +m.slice(5, 7) - 1, 15))) : m;
const nowMonth = (now, zone) => { const p = {}; for (const { type, value } of formatOf("en-US", { timeZone: zone, year: "numeric", month: "numeric" }).formatToParts(new Date(now))) p[type] = +value; return p.year * 12 + p.month - 1; };
const midnights = (now, n = 3) => Array.from({ length: n }, (_, i) => { const d = new Date(now); return { at: new Date(d.getFullYear(), d.getMonth(), d.getDate() + i + 1).getTime() + 1000, state: {} }; });

// Everything render() needs, worked out once from the saved feed.
function facts(ctx) {
  const d = ctx.state.data, loc = ctx.locale;
  const odds = Array.isArray(d?.odds) ? d.odds.filter(o => o && typeof o.when === "string") : [];
  const trend = Array.isArray(d?.trend) ? d.trend.filter(p => p && MONTH.test(p.period ?? "") && MONTH.test(p.when ?? "")) : [];
  const first = odds[0], when = first && MONTH.test(first.when) ? first.when : null;
  const left = when ? idx(when) - nowMonth(ctx.now, ctx.timeZone) : null;
  const prev = trend.length > 1 ? trend[trend.length - 2] : null, last = trend[trend.length - 1];
  const moved = prev && last ? idx(last.when) - idx(prev.when) : null;
  const prevName = prev ? sayMonth(prev.period, loc, "short").split(" ")[0] : "";
  return {
    cohort: typeof d?.cohort === "string" ? d.cohort : "2025-07", when, left, odds, trend, moved, prevName,
    months: left == null ? "—" : left <= 0 ? "Due now" : left + (left === 1 ? " month" : " months"),
    short: left == null ? "—" : left <= 0 ? "Due" : left + " mo",
    stamp: when ? sayMonth(when, loc) : first?.when === "never" ? "No date" : "Waiting",
    shift: moved == null ? "" : moved === 0 ? "Same as " + prevName : Math.abs(moved) + " mo " + (moved < 0 ? "sooner" : "later"),
    arrow: moved == null || moved === 0 ? "equals" : moved < 0 ? "trend-down" : "trend-up",
    updated: typeof d?.updated === "string" ? d.updated.replace(/, \d{4}$/, "") : "",
    arrives: d?.arrives && typeof d.arrives.when === "string" ? d.arrives : null,
  };
}

const stamp = (f, font, h, o = {}) => ZStack({ height: h, ...o },
  RoundedRectangle({ radius: "concentric", fill: WASH }), RoundedRectangle({ radius: "concentric", stroke: RED, lineWidth: 2 }),
  t(f.stamp, font, "bold", { color: RED, minScale: 0.8, padding: { horizontal: 10 } }));
const delta = (f, font, o = {}) => HStack({ spacing: 4, hidden: !f.shift, ...o },
  t(f.shift || "Same", font, "semibold", { color: f.moved > 0 ? RED : P("#1E7B34", "#5FD97A") }),
  Icon(f.arrow, { font: 17, weight: "bold", color: f.moved > 0 ? RED : P("#1E7B34", "#5FD97A"), label: f.moved > 0 ? "Later" : "Sooner" }),
  null);
const chart = (f, ctx, h, narrow = false) => f.trend.length > 1
  ? Chart({ type: "line", height: h, data: f.trend.map(p => ({ x: sayMonth(p.period, ctx.locale, narrow ? "narrow" : "short").split(" ")[0] + (narrow ? " ".repeat(+p.period.slice(5)) : ""), y: idx(p.when) })),
      color: RED, lineWidth: 3, yAxis: false, axisColor: muted, mark: { at: -1, dot: 8 }, maxWidth: "infinity" })
  : ZStack({ height: h, maxWidth: "infinity" }, second("Trend soon", 13));
const row = (name, value, o = {}) => HStack({ height: 28, spacing: 8, ...LEFT }, second(name, 15, LEFT), t(value, 15, "semibold", { fixedSize: true, ...o }));
const rows = f => [
  ...f.odds.map(o => row(o.chance + "% chance by", sayMonth(o.when, "en-US"))),
  f.arrives ? row("Sweep reaches " + f.cohort, f.arrives.chance == null ? f.arrives.when : sayMonth(f.arrives.when, "en-US")) : null];
const chartBlock = (f, ctx, h, stacked = false) => VStack({ spacing: 4, ...LEFT },
  HStack({ height: 20, ...LEFT }, second(stacked ? "By feed" : "Estimate by monthly feed", 13, LEFT), stacked ? null : delta(f, 13, { fixedSize: true })),
  chart(f, ctx, h, stacked), stacked ? delta(f, 13, { height: 20 }) : null);
const head = (f, label) => HStack({ align: "top", spacing: 12, ...LEFT },
  VStack({ align: "leading", spacing: 2, ...LEFT }, hero(label, f.months, 34, { minScale: 0.8 })),
  VStack({ align: "trailing", spacing: 4 }, stamp(f, 20, 40, { width: 128 }), second(f.updated ? "IRCC " + f.updated : "50% chance", 13)));
const history = f => VStack({ spacing: 0, ...LEFT },
  second("Each monthly feed's estimate", 13, { height: 20, ...LEFT }),
  [...f.trend].reverse().map((p, i, all) => {
    const next = all[i + 1], step = next ? idx(p.when) - idx(next.when) : null;
    return HStack({ height: 24, spacing: 8, ...LEFT }, second(sayMonth(p.period, "en-US") + " feed", 15, LEFT),
      t(sayMonth(p.when, "en-US"), 15, "semibold", { fixedSize: true }),
      second(step == null ? "" : step === 0 ? "±0" : (step > 0 ? "+" : "−") + Math.abs(step) + " mo", 13, { width: 56, textAlign: "trailing", frameAlign: "trailing", monospacedDigit: true }));
  }));

widget = {
  layout: 2,
  initialState: { data: null },
  refreshMinutes: 720,
  async load(ctx) {
    const d = storage.get("data", null);
    ctx.state.data = d && typeof d === "object" ? { cohort: d.cohort, updated: d.updated, odds: d.odds, arrives: d.arrives, trend: d.trend } : null;
  },
  timeline(ctx) { return midnights(ctx.now); },
  render(ctx) {
    const f = facts(ctx), fam = ctx.family, root = { ...base, align: "leading", spacing: 0 }, gap = n => Spacer({ minLength: n });
    const label = "Citizenship " + f.cohort + " in";
    if (fam === "small") return VStack(root,
      second("Citizenship", 15), t(f.short, 34, "bold", { accentable: true, contentTransition: "numericText" }), gap(4),
      stamp(f, 17, 32, { maxWidth: "infinity", margin: { horizontal: -4 } }), gap(4),
      f.shift ? delta(f, 13, { height: 22 }) : second(f.cohort + " · 50%", 13, { height: 22 }));
    if (fam === "medium") return HStack({ ...root, align: "top", spacing: 16 },
      VStack({ align: "leading", spacing: 0, width: 160, maxHeight: "infinity" },
        second("Citizenship in", 15), t(f.months, 28, "bold", { accentable: true, minScale: 0.8, contentTransition: "numericText" }), gap(8),
        stamp(f, 15, 32, { maxWidth: "infinity", margin: { leading: -4 } }), gap(4), second(f.cohort + ", 50% chance", 13)),
      chartBlock(f, ctx, 70, true));
    if (fam === "extraWide") return HStack({ ...root, align: "top", spacing: 32 },
      VStack({ spacing: 16, ...FULL }, head(f, label), chartBlock(f, ctx, 160), gap(0)),
      VStack({ spacing: 16, ...FULL }, VStack({ spacing: 0 }, rows(f)), history(f), gap(0)));
    const top = [head(f, label), gap(16), chartBlock(f, ctx, fam === "extraLarge" ? 96 : 84), gap(16), VStack({ spacing: 0 }, rows(f))];
    if (fam === "large") return VStack(root, top);
    return VStack(root, top, gap(16), history(f));
  },
  extraWide: ctx => widget.render(ctx),
  lockScreen: {
    circular: ctx => { const f = facts(ctx); return VStack({ spacing: 0 }, Text(f.left == null ? "—" : f.left <= 0 ? "Due" : String(f.left), { font: 20, weight: "bold", lineLimit: 1, minScale: 0.6 }), Text("months", { font: 11, color: "secondary" })); },
    rectangular: ctx => { const f = facts(ctx); return VStack({ align: "leading", spacing: 0, maxWidth: "infinity", frameAlign: "leading" },
      Text("Citizenship", { font: 15, weight: "semibold", lineLimit: 1 }),
      Text(f.months + " · " + f.stamp, { font: 15, lineLimit: 1, minScale: 0.6 }),
      Text(f.shift || "50% chance", { font: 15, lineLimit: 1, minScale: 0.6, color: "secondary" })); },
    inline: ctx => Text("Citizenship " + facts(ctx).stamp),
  },
};
