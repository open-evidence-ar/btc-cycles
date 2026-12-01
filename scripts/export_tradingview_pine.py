"""Export next-cycle (C5) zone maps as a single TradingView Pine overlay.

Reads the BTC zone map (data/processed/next_cycle_zones.csv), the crypto
alt zone maps (data/processed/alt_next_cycle_zones.csv, assets eth/xrp/sol/mstr/wgmi)
and the halving calendar (data/events.csv), and emits one self-contained Pine
Script:

  data/processed/tv_pine/crypto_zones.pine

The script auto-selects zones per chart via syminfo.basecurrency: applied on
any BTC / ETH / XRP / SOL chart (any exchange) it draws the matching zone map;
symbols without a model zone draw nothing. The halving calendar is shared by
every asset, so those vertical lines are drawn on all charts.

Usage:
    python scripts/export_tradingview_pine.py
"""

import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

try:
    from csv_io import atomic_write_text
except ImportError:  # imported as scripts.export_tradingview_pine
    from scripts.csv_io import atomic_write_text

ROOT = Path(__file__).resolve().parent.parent
PROCESSED = ROOT / "data" / "processed"
INPUT_BTC = PROCESSED / "next_cycle_zones.csv"
INPUT_ALTS = PROCESSED / "alt_next_cycle_zones.csv"
INPUT_EVENTS = ROOT / "data" / "events.csv"
OUT_DIR = PROCESSED / "tv_pine"
OUTPUT = OUT_DIR / "crypto_zones.pine"
# Published copy — Jekyll excludes data/, so the site-facing script lives in
# assets/pine/. Both files are written by the same run so they never drift.
PUBLISH_DIR = ROOT / "assets" / "pine"
PUBLISHED = PUBLISH_DIR / "crypto_zones.pine"

ZONE_COLORS = {
    "bottom": "bottomCol",
    "top": "topCol",
    "b5_bottom": "b5Col",
}


def num(v: float) -> str:
    """Compact numeric literal for Pine (no trailing zeros)."""
    v = float(v)
    if abs(v - round(v)) < 1e-9:
        return str(int(round(v)))
    return f"{v:.4f}".rstrip("0").rstrip(".")


def fmt_price(v: float) -> str:
    """Human-readable price for labels."""
    v = float(v)
    if v >= 1_000_000:
        return f"${v / 1_000_000:.2f}M"
    if v >= 10_000:
        return f"${v / 1000:.1f}k"
    if v >= 1000:
        return f"${v / 1000:.2f}k"
    if v >= 1:
        return f"${v:.2f}"
    return f"${v:.4f}"


def ts(date_str: str) -> str:
    """Pine timestamp() call from an ISO date string."""
    d = datetime.strptime(str(date_str), "%Y-%m-%d")
    return f"timestamp({d.year},{d.month},{d.day})"


def mid_date(start: str, end: str) -> str:
    """ISO midpoint date of a window (for center markers)."""
    d1 = datetime.strptime(str(start), "%Y-%m-%d")
    d2 = datetime.strptime(str(end), "%Y-%m-%d")
    return (d1 + (d2 - d1) / 2).strftime("%Y-%m-%d")


def box_line(left, top, right, bottom, color, tier, width=1) -> str:
    if tier == "base":
        b_transp, f_transp = "boxesBorderInput", "boxesFillInput"
        border_style = ""
    else:
        b_transp, f_transp = "outerBorderInput", "outerFillInput"
        border_style = ", border_style=line.style_dashed"
    return (
        f"box.new({ts(left)}, {num(top)}, {ts(right)}, {num(bottom)}, "
        f"xloc=xloc.bar_time, "
        f"border_color=color.new({color}, {b_transp}), border_width={width}"
        f"{border_style}, bgcolor=color.new({color}, {f_transp})"
        ")"
    )


def level_line(y: float, color: str) -> str:
    return (
        f"line.new(timestamp(2009,1,1), {num(y)}, timestamp(2036,1,1), {num(y)}, "
        f"xloc=xloc.bar_time, style=line.style_dotted, "
        f"color=color.new({color}, linesInput), width=1)"
    )


def _is_projected(h: dict) -> bool:
    """events.csv flags a projected date in reason_code (source stays the
    block-explorer name), so accept it in either column."""
    return any(
        str(h.get(col, "")).strip().lower() == "projected"
        for col in ("reason_code", "source")
    )


def halving_dates(halvings: list[dict]) -> list[str]:
    """Every halving date, observed and projected, in order."""
    return [str(h["date"]) for h in sorted(halvings, key=lambda h: str(h["date"]))]


def halving_block(halvings: list[dict], today=None) -> list[str]:
    """Halving markers: the SAME marker the top-volume spike already uses.

    A halving is one `bgcolor(..., color.new(col, 92))` column on the bar that
    carries its date -- the identical primitive, transparency and width as the
    "Top-risk window (relevant volume spike)" marker on line 108, because that
    is the marker the chart was tuned around and the two should be
    indistinguishable in style.

    The projected halving sits on a date with no bar, so no bar can carry a
    band there; it is drawn in asset_block() as a line.new() at the SAME colour
    and the SAME transparency input, so it reads as the same marker rather than
    a brighter special case.

    No labels: the text boxes were visual noise on top of the price action. The
    date and countdown live in the corner table.
    """
    import datetime as _dt
    today = today or _dt.datetime.now()
    dates = halving_dates(halvings)

    lines = [
        "// ---- Halving markers: same marker as the volume-spike band ----",
        # Bar width from the DATA, not timeframe.in_seconds(): that returns 0 on
        # some Vela timeframes, which makes the containment test unsatisfiable and
        # silently draws nothing.
        "int hlBarMs = math.max(1, nz(time - time[1], 1))",
    ]
    for i, d in enumerate(dates, start=1):
        t = ts(d)
        lines.append(f"bool hl{i} = time <= {t} and {t} < time + hlBarMs")

    cond = " or ".join(f"hl{i}" for i in range(1, len(dates) + 1))
    lines += [
        "",
        f'bgcolor(showHalvings and ({cond}) ? color.new(halvingCol, halvingBgTransp) : na, '
        'title="Halving")',
    ]

    d = next_halving_date(halvings, today)
    if d:
        lines += ["", f"int halvingDays = int(({ts(d)} - time) / 86400000.0)"]
    return lines


def halving_table_block(halvings: list[dict], today=None) -> list[str]:
    """Next-halving corner table: the always-visible summary for ranges that hold
    no halving bar at all (the usual 6M/1Y case). `halvingDays` is emitted by
    halving_block(), which runs at global scope."""
    import datetime as _dt
    today = today or _dt.datetime.now()
    nxt = next(
        (h for h in halvings
         if _dt.datetime.strptime(str(h["date"]), "%Y-%m-%d").date() >= today.date()),
        None,
    )
    if not nxt:
        return []
    shown = f"{nxt['label']} {'~' if _is_projected(nxt) else ''}{nxt['date']}{' (proj)' if _is_projected(nxt) else ''}"
    return [
        "",
        "// next halving summary; the per-bar band cannot reach a date with no bar",
        'table.cell(halvingTbl, 0, 0, "NEXT HALVING", text_color=color.new(color.gray, 20), text_size=size.tiny)',
        'table.cell(halvingTbl, 1, 0, "' + shown + '  " + (halvingDays > 0 ? str.tostring(halvingDays) + "d" : "passed"), '
        "text_color=halvingCol, text_size=size.tiny)",
    ]

def next_halving_date(halvings: list[dict], today=None) -> str | None:
    """The next halving's date string, or None when the calendar has run out."""
    import datetime as _dt
    today = today or _dt.datetime.now()
    nxt = next(
        (h for h in halvings
         if _dt.datetime.strptime(str(h["date"]), "%Y-%m-%d").date() >= today.date()),
        None,
    )
    return None if nxt is None else str(nxt["date"])


def asset_block(asset: str, zones: dict, guard: str | None = None,
                next_halving: str | None = None) -> list[str]:
    """Render one asset's draws guarded by its syminfo match (basecurrency for crypto, ticker for equities)."""
    bear = zones["bottom"]
    dist = zones["top"]
    b5_ = zones["b5_bottom"]

    b4_center = float(bear["anchor_price"])
    b4_low = float(bear["price_low"])
    b4_high = float(bear["price_high"])
    c5_low = float(dist["price_low"])
    c5_high = float(dist["price_high"])
    c5_mid = (c5_low + c5_high) / 2.0
    c4_price = float(bear["observed_c4_top_price"])
    c4_date = str(bear["observed_c4_top_date"])

    body = []
    A = body.append
    A(f"// {asset.upper()}: observed C4 top (projection anchor)")
    A(level_line(c4_price, "c4Col"))
    A(
        f"label.new({ts(c4_date)}, {num(c4_price)}, "
        f"\"C4 top (obs) {fmt_price(c4_price)}\\n{c4_date}\", "
        "xloc=xloc.bar_time, yloc=yloc.price, "
        "style=label.style_label_down, color=color.new(c4Col, labelsInput), textcolor=color.new(color.white, labelsTextInput), size=size.small)"
    )
    A("")
    A(f"// {asset.upper()}: reference levels (model centers)")
    A(level_line(b4_center, "bottomCol"))
    A(level_line(c5_mid, "topCol"))
    A("")

    if next_halving:
        # The projected halving sits to the RIGHT of the last bar, so no bar can
        # carry its bgcolor() band. A line.new() with xloc.bar_time can reach it,
        # because its x is a timestamp rather than a bar index. Same colour, same
        # transparency, width 2 (one bar at chart zoom) -> same marker.
        #
        # y must be LITERAL. A vertical line whose y comes from a series
        # (ta.highest / ta.lowest) compiles with zero errors and then never
        # paints in Vela: the renderer resolves a line's y per bar and drops the
        # ones it cannot. Verified on the live chart.
        #
        # Both y values are the asset's own band edges, prices the script draws
        # anyway, so the marker cannot move the price axis.
        A(f"// {asset.upper()}: projected halving (no bar yet -> same marker, drawn as a ray)")
        A("if showHalvings and barstate.islast")
        A(
            f"    line.new({ts(next_halving)}, {num(b4_low * 0.5)}, "
            f"{ts(next_halving)}, {num(c5_high * 1.5)}, "
            "xloc=xloc.bar_time, yloc=yloc.price, "
            "color=color.new(halvingCol, halvingBgTransp), width=2)"
        )
        A("")

    A(f"// {asset.upper()}: average prediction markers")
    A(
        f"label.new({ts(mid_date(bear['base_start'], bear['base_end']))}, {num(b4_center)}, "
        f"\"B4 {fmt_price(b4_center)}\", xloc=xloc.bar_time, yloc=yloc.price, "
        "style=label.style_diamond, color=color.new(bottomCol, labelsInput), textcolor=color.new(color.white, labelsTextInput), size=size.small)"
    )
    A(
        f"label.new({ts(mid_date(dist['base_start'], dist['base_end']))}, {num(c5_mid)}, "
        f"\"C5 {fmt_price(c5_mid)}\", xloc=xloc.bar_time, yloc=yloc.price, "
        "style=label.style_diamond, color=color.new(topCol, labelsInput), textcolor=color.new(color.white, labelsTextInput), size=size.small)"
    )
    A("")

    for zone in ("bottom", "top", "b5_bottom"):
        row = zones[zone]
        col = ZONE_COLORS[zone]
        s, e = row["base_start"], row["base_end"]
        os_, oe = row["outer_start"], row["outer_end"]

        if zone == "bottom":
            top, bottom = b4_high, b4_low
            text = f"B4 BEAR BOTTOM\\n{fmt_price(b4_center)} (band {fmt_price(b4_low)}-{fmt_price(b4_high)})\\n{s} -> {e}"
            label_y = b4_high * 1.02
        elif zone == "top":
            top, bottom = c5_high, c5_low
            text = f"C5 TOP (band)\\n{fmt_price(c5_low)}-{fmt_price(c5_high)}\\n{s} -> {e}"
            label_y = c5_high * 1.02
        else:
            ex_low, ex_high = float(b5_["price_low"]), float(b5_["price_high"])
            top, bottom = ex_high, ex_low
            # Was "EXIT / B5". B5 is the bear BOTTOM that follows the C5 top, so
            # it is a re-entry window -- "exit" on a low was inverted.
            text = f"B5 BEAR BOTTOM (re-entry)\\n{fmt_price(ex_low)}-{fmt_price(ex_high)}\\n{s} -> {e}"
            label_y = ex_high * 1.02

        A(f"// {asset.upper()}: {zone} (base + outer window)")
        A(box_line(os_, top, oe, bottom, col, "outer"))
        A(box_line(s, top, e, bottom, col, "base"))
        A(
            f"label.new({ts(e)}, {num(label_y)}, \"{text}\", "
            "xloc=xloc.bar_time, yloc=yloc.price, "
            f"style=label.style_label_down, color=color.new({col}, labelsInput), "
            "textcolor=color.new(color.white, labelsTextInput), size=size.small)"
        )
        A("")

    if guard is None:
        guard = f'syminfo.basecurrency == "{asset.upper()}"'
    lines = ["    if " + guard]
    lines += [("        " + ln if ln else "") for ln in body]
    return lines


def main() -> int:
    btc_df = pd.read_csv(INPUT_BTC)
    alts_df = pd.read_csv(INPUT_ALTS)

    # Halving calendar is shared by every asset, so these lines are global.
    halvings: list[dict] = []
    if INPUT_EVENTS.exists():
        ev = pd.read_csv(INPUT_EVENTS)
        halvings = (
            ev[ev["event_type"] == "halving"]
            .sort_values("date")
            .to_dict("records")
        )
    else:
        print(f"WARNING: {INPUT_EVENTS.relative_to(ROOT)} not found; "
              "halving lines skipped", file=sys.stderr)

    guards = {
        "mstr": 'syminfo.ticker == "MSTR"',
        "wgmi": 'syminfo.ticker == "WGMI"',
    }
    halo = next_halving_date(halvings) if halvings else None
    blocks = []
    for asset in ("btc", "eth", "xrp", "sol", "mstr", "wgmi"):
        df = btc_df if asset == "btc" else alts_df[alts_df["asset"] == asset]
        if df.empty:
            print(f"ERROR: no rows for {asset}", file=sys.stderr)
            return 1
        zones = {row["zone"]: row.to_dict() for _, row in df.iterrows()}
        missing = [z for z in ("bottom", "accumulation", "top", "b5_bottom")
                   if z not in zones]
        if missing:
            print(f"ERROR {asset}: missing zones {missing}", file=sys.stderr)
            return 1
        blocks.append(asset_block(asset, zones, guard=guards.get(asset),
                                  next_halving=halo))

    header = [
        "// TradingView Pine Script - Crypto next-cycle (C5) zones (BTC/ETH/XRP/SOL/MSTR/WGMI)",
        f"// Generated: {datetime.now().strftime('%Y-%m-%d')} by scripts/export_tradingview_pine.py",
        "// Sources: data/processed/next_cycle_zones.csv, data/processed/alt_next_cycle_zones.csv, data/events.csv",
        "// Open chart: BITSTAMP:BTCUSD / COINBASE:ETHUSD / BINANCE:XRPUSDT / BINANCE:SOLUSDT / NASDAQ:MSTR / ARCA:WGMI (1D)",
        "// Zones auto-select via syminfo.basecurrency (crypto) or syminfo.ticker (MSTR, WGMI); non-model symbols draw nothing.",
        "//@version=6",
        'indicator("Crypto Cycle Zones (model) __BUILD__", overlay=true, '
        "max_boxes_count=200, max_labels_count=100, max_lines_count=50)",
        "",
        "// ---- Zone colors (pickers; transparency applied below) ----",
        'const string ZONE_COLORS_GROUP = "Zone colors"',
        'color bottomCol = input.color(color.blue,   "B4 bear-bottom zone", group=ZONE_COLORS_GROUP)',
        'color topCol    = input.color(color.orange, "C5 top zone",         group=ZONE_COLORS_GROUP)',
        'color b5Col     = input.color(color.purple, "B5 re-entry zone",   group=ZONE_COLORS_GROUP)',
        'color c4Col     = input.color(color.red,    "C4 top reference",   group=ZONE_COLORS_GROUP)',
        "",
        "// ---- Multi-SMA overlay ----",
        'const string SMA_GROUP = "Multi-SMA overlay"',
        'string smaTf   = input.timeframe("W", "SMA base timeframe (D = daily, reused in weekly views)", group=SMA_GROUP)',
        'int    smaLen1 = input.int(50,  "SMA 1 length (bars of base TF)", minval=1, group=SMA_GROUP)',
        'int    smaLen2 = input.int(100, "SMA 2 length (bars of base TF)", minval=1, group=SMA_GROUP)',
        'int    smaLen3 = input.int(200, "SMA 3 length (bars of base TF)", minval=1, group=SMA_GROUP)',
        'bool   showSma = input.bool(true, "Show SMAs", group=SMA_GROUP)',
        'color  sma1Col = input.color(color.blue,   "SMA 1 color", group=SMA_GROUP)',
        'color  sma2Col = input.color(color.orange, "SMA 2 color", group=SMA_GROUP)',
        'color  sma3Col = input.color(color.red,    "SMA 3 color", group=SMA_GROUP)',
        "",
        'f_sma(len) => request.security(syminfo.tickerid, smaTf, ta.sma(close, len), barmerge.gaps_off, barmerge.lookahead_on)',
        "float sma1 = f_sma(smaLen1)",
        "float sma2 = f_sma(smaLen2)",
        "float sma3 = f_sma(smaLen3)",
        "",
        'plot(showSma ? sma1 : na, "SMA 50",  color=sma1Col, linewidth=2)',
        'plot(showSma ? sma2 : na, "SMA 100", color=sma2Col, linewidth=2)',
        'plot(showSma ? sma3 : na, "SMA 200", color=sma3Col, linewidth=2)',
        "",
        "// ---- MA-anchored volume (LuxAlgo-style) ----",
        'const string VOL_GROUP = "MA-anchored volume"',
        'bool   showVol    = input.bool(true,  "Show volume", group=VOL_GROUP)',
        'string volAnchor  = input.string("SMA 2", "Anchor volume on", options=["SMA 1","SMA 2","SMA 3"], group=VOL_GROUP)',
        'string volSide    = input.string("Auto (away from price)", "Which side of the SMA", options=["Auto (away from price)","Candle direction","All above"], group=VOL_GROUP)',
        'int    volNormLen = input.int(200, "Normalization lookback (p95)", minval=10, group=VOL_GROUP)',
        'int    volAtrLen  = input.int(14,  "ATR length (height scale)", minval=1, group=VOL_GROUP)',
        'float  volHeight  = input.float(1.0, "Height multiplier", minval=0.1, maxval=5.0, step=0.1, group=VOL_GROUP)',
        'color  volUpCol   = input.color(color.new(color.teal, 55), "Up volume", group=VOL_GROUP)',
        'color  volDnCol   = input.color(color.new(color.red,  55), "Down volume", group=VOL_GROUP)',
        "",
        'float volAnchorMa = switch volAnchor',
        '    "SMA 1" => sma1',
        '    "SMA 2" => sma2',
        '    => sma3',
        "",
        "float volP95 = ta.percentile_nearest_rank(nz(volume), volNormLen, 95)",
        "float volAtr = ta.atr(volAtrLen)",
        "float volH   = volP95 > 0 and volAtr > 0 ? (nz(volume) / volP95) * volHeight * volAtr : 0.0",
        "bool  volUp  = close >= open",
        "bool  priceAbove = close >= volAnchorMa",
        "",
        "bool  drawAbove = switch volSide",
        '    "Auto (away from price)" => not priceAbove',
        '    "Candle direction"       => volUp',
        '    => true',
        "",
        "bool  volOk  = showVol and not na(volume) and not na(volAnchorMa)",
        "float volO   = volOk ? volAnchorMa : na",
        "float volC   = volOk ? (drawAbove ? volAnchorMa + volH : volAnchorMa - volH) : na",
        "float volHi  = volOk ? math.max(volO, volC) : na",
        "float volLo  = volOk ? math.min(volO, volC) : na",
        "color volCol = volUp ? volUpCol : volDnCol",
        "",
        'plotcandle(volO, volHi, volLo, volC, "Volume", color=volCol, wickcolor=color.new(color.gray, 100))',
        "",
        "// ---- Relevant volume spike (daily detector; forced daily even on weekly charts) ----",
        "//     Live marker: a 3-sigma volume day while price is above its 200-day SMA.",
        "//     NOT a confirmed top - treat as top-risk only (false positives happen).",
        "//     All math runs on the DAILY series, so weekly charts behave identically.",
        'const string VOLTOP_GROUP = "Relevant volume spike (top risk)"',
        'bool   showVolTop = input.bool(true,  "Show relevant volume spike marker", group=VOLTOP_GROUP)',
        'float  volTopThr  = input.float(3.0,  "Spike threshold (z vs 90d baseline)", minval=1.0, step=0.5, group=VOLTOP_GROUP)',
        'int    volTopWinDays   = input.int(15, "Top-risk window (days)", minval=1, group=VOLTOP_GROUP)',
        'bool   volTopTrendFilter = input.bool(true, "Require price above 200-day SMA", group=VOLTOP_GROUP)',
        'int    volTopCooldownDays = input.int(14, "Cooldown (days) after a marker", minval=1, group=VOLTOP_GROUP)',
        'color  volTopCol  = input.color(color.new(color.red, 0), "Marker color", group=VOLTOP_GROUP)',
        "",
        'f_volTopDailyOK() =>',
        '    z = ta.stdev(volume, 90) != 0 ? (volume - ta.sma(volume, 90)[1]) / ta.stdev(volume, 90)[1] : na',
        '    trendOk = not volTopTrendFilter or close > ta.sma(close, 200)',
        '    not na(z) and z >= volTopThr and trendOk',
        "",
        "// The daily detector only works when the chart timeframe is DAILY or higher.",
        "// Requesting a lower timeframe from an intraday chart raises a runtime error",
        "// that aborts the whole script -- which silently removed the zones and the",
        "// halving lines on 1h/4h charts. Guard the call so it never happens.",
        "var volTopDailyArr = array.new_bool(0)",
        "if timeframe.in_seconds() >= 86400",
        '    volTopDailyArr := request.security_lower_tf(syminfo.tickerid, "D", f_volTopDailyOK())',
        'bool volTopQual = timeframe.isdaily ? f_volTopDailyOK() : (array.size(volTopDailyArr) > 0 and array.includes(volTopDailyArr, true))',
        "",
        'float volTopBarDays = math.max(1.0, timeframe.in_seconds(timeframe.period) / 86400.0)',
        'int   volTopCoolBars = math.max(1, int(math.ceil(volTopCooldownDays / volTopBarDays)))',
        'int   volTopWinBars  = math.max(1, int(math.ceil(volTopWinDays / volTopBarDays)))',
        'var int volTopLastBar = na',
        'bool volTopCoolOk = na(volTopLastBar) or (bar_index - volTopLastBar) > volTopCoolBars',
        'bool volTopFiltered = volTopQual and volTopCoolOk',
        'if volTopFiltered',
        '    volTopLastBar := bar_index',
        "",
        'bool volTopRisk = volTopFiltered or (not na(ta.barssince(volTopFiltered)) and ta.barssince(volTopFiltered) <= volTopWinBars)',
        'bgcolor(showVolTop and volTopRisk ? color.new(volTopCol, 92) : na, title="Top-risk window (relevant volume spike)")',
        'plotshape(showVolTop and volTopFiltered, title="Relevant volume spike - possible top +/-15d (unconfirmed)", style=shape.triangledown, location=location.abovebar, color=volTopCol, text="RVS", size=size.small)',
        'alertcondition(showVolTop and volTopFiltered, title="Relevant volume spike - possible top", message="Relevant volume spike fired - possible top within +/-15 days (unconfirmed, false positives common)")',
        "",
        "const string OPACITY_GROUP = \"Element opacity (Style tab not available for drawings)\"",
        "int boxesFillInput = input.int(75, \"Zone fill transparency (0 = solid)\", minval = 0, maxval = 100, group = OPACITY_GROUP)",
        "int boxesBorderInput = input.int(75, \"Zone border transparency (0 = solid)\", minval = 0, maxval = 100, group = OPACITY_GROUP)",
        "int outerFillInput = input.int(85, \"Outer (extended) zone fill transparency (0 = solid)\", minval = 0, maxval = 100, group = OPACITY_GROUP)",
        "int outerBorderInput = input.int(85, \"Outer (extended) zone border transparency (0 = solid)\", minval = 0, maxval = 100, group = OPACITY_GROUP)",
        "int linesInput = input.int(80, \"Reference lines transparency (0 = solid)\", minval = 0, maxval = 100, group = OPACITY_GROUP)",
        "int labelsInput = input.int(80, \"Labels transparency (0 = solid)\", minval = 0, maxval = 100, group = OPACITY_GROUP)",
        "int labelsTextInput = input.int(80, \"Label text transparency (0 = solid)\", minval = 0, maxval = 100, group = OPACITY_GROUP)",
        "",
        "// ---- Halving markers (one vertical line per halving date) ----",
        'const string HALVING_GROUP = "Halving lines"',
        'bool  showHalvings  = input.bool(true, "Show halving lines", group=HALVING_GROUP)',
        'color halvingCol    = input.color(#22c55e, "Halving line color", group=HALVING_GROUP)',
        'int   halvingBgTransp = input.int(92, "Halving transparency (92 = same as the volume-spike marker)", minval = 0, maxval = 100, group = OPACITY_GROUP)',
        "",
        "// next-halving corner marker (visible on any date range)",
        "var table halvingTbl = table.new(position.top_right, 2, 1, bgcolor=color.new(#0b0d10, 25), frame_color=color.new(#787b86, 60), frame_width=1)",
        "",
    ]

    OUT_DIR.mkdir(exist_ok=True)
    for stale in ("btc", "eth", "xrp", "sol"):
        (OUT_DIR / f"{stale}.pine").unlink(missing_ok=True)

    lines = header[:]
    if halvings:
        lines += halving_block(halvings)
    lines.append("if barstate.islast")
    if halvings:
        lines.append("    if showHalvings")
        lines += [("        " + ln if ln else "") for ln in halving_table_block(halvings)]
    for block in blocks:
        lines += block
    content = "\n".join(lines) + "\n"
    # Every build carries a content-derived tag in its Pine title, so Vela's
    # "My Scripts" list can tell two builds of this overlay apart. Re-importing
    # a fixed name stacked indistinguishable copies of the same script on top of
    # each other, and the chart kept silently running whichever copy came first.
    import hashlib
    tag = hashlib.sha1(
        content.replace("__BUILD__", "").encode("utf-8")
    ).hexdigest()[:6]
    content = content.replace("__BUILD__", tag)
    atomic_write_text(OUTPUT, content, encoding="utf-8")
    print(f"wrote {OUTPUT.relative_to(ROOT).as_posix()}")
    PUBLISH_DIR.mkdir(exist_ok=True)
    atomic_write_text(PUBLISHED, content, encoding="utf-8")
    print(f"published {PUBLISHED.relative_to(ROOT).as_posix()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())