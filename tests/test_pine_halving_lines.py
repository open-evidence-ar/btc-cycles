"""Gate: halving markers in the exported Pine overlay.

Every halving -- each observed one AND the projected next one -- is ONE vertical
green line, drawn with the identical primitive, colour and width, so the
calendar reads as a single uniform marker set and the projected date is not a
special case. `line.new()` with `xloc.bar_time` is the only primitive that can
reach a date with no bar (the projected halving sits right of the last bar), and
its y must be LITERAL: a vertical line whose y comes from a series
(`ta.highest`/`ta.lowest`) compiles but never paints in Vela.
"""

import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

ROOT = Path(".")
PINE = ROOT / "assets" / "pine" / "crypto_zones.pine"
EXPORTER = ROOT / "scripts" / "export_tradingview_pine.py"
EVENTS = ROOT / "data" / "events.csv"


def _halvings():
    ev = pd.read_csv(EVENTS)
    rows = ev[ev["event_type"] == "halving"].sort_values("date")
    return list(rows.to_dict("records"))


def test_pine_file_exists():
    assert PINE.exists(), f"missing {PINE}"


def test_exporter_is_deterministic():
    """Two runs in the same day must produce identical output."""
    before = PINE.read_bytes()
    subprocess.run([sys.executable, str(EXPORTER)], check=True, capture_output=True)
    after = PINE.read_bytes()
    assert before == after, "export_tradingview_pine.py is not deterministic"


def _marker_lines(pine):
    """Every projected-halving vertical: (y, m, d, y_low, y_high) per line."""
    import re
    return re.findall(
        r"line\.new\(timestamp\((\d{4}),(\d{1,2}),(\d{1,2})\), (-?[\d.]+), "
        r"timestamp\(\1,\2,\3\), (-?[\d.]+), xloc=xloc\.bar_time, yloc=yloc\.price, "
        r"color=color\.new\(halvingCol, ([A-Za-z0-9_]+)\), width=(\d+)\)",
        pine,
    )


def test_halving_marker_is_the_volume_spike_marker():
    """The halving marker must be the SAME marker as the top-resk volume-spike
    band: one conditional bgcolor() column, at the same transparency (92), on the
    bar that carries the date. It takes no y-range, so it can never move the
    price scale, and it spans the full pane height on every timeframe."""
    pine = PINE.read_text()
    vol = next(
        ln for ln in pine.splitlines() if ln.startswith("bgcolor(showVolTop")
    )
    hal = next(
        ln for ln in pine.splitlines() if ln.startswith("bgcolor(showHalvings")
    )
    assert "color.new(volTopCol, 92)" in vol, "the volume-spike band changed"
    assert "color.new(halvingCol, halvingBgTransp)" in hal, (
        "halving band is not the volume-spike band shape"
    )
    assert (
        'input.int(92, "Halving transparency (92 = same as the volume-spike marker)"'
        in pine
    ), "halving transparency must default to the volume-spike value (92)"
    assert "int hlBarMs = math.max(1, nz(time - time[1], 1))" in pine, (
        "halving band width must come from bar spacing, not timeframe.in_seconds()"
    )


def test_every_halving_is_in_the_band_condition_including_projected():
    """One band statement, and EVERY halving date sits in its condition -- the
    observed ones and the projected next one. The projected date is not special:
    it is the same condition, and it lights up on its own bar when that bar
    exists."""
    pine = PINE.read_text()
    hal = next(
        ln for ln in pine.splitlines() if ln.startswith("bgcolor(showHalvings")
    )
    today = datetime.now()
    n = 0
    for h in _halvings():
        d = datetime.strptime(str(h["date"]), "%Y-%m-%d")
        stamp = f"timestamp({d.year},{d.month},{d.day})"
        band = f"bool hl{n + 1} = time <= {stamp} and {stamp} < time + hlBarMs"
        assert band in pine, f"halving {h['date']} is not in the band condition: {band}"
        n += 1
    assert n >= 5, f"only {n} halvings in the calendar"
    assert f"({' or '.join(f'hl{i}' for i in range(1, n + 1))})" in hal, (
        "the band is not driven by every halving date"
    )


def test_only_the_projected_halving_is_a_line():
    """An observed halving is a band on its own bar; it must NOT also be a line,
    or the marker would render twice (band + ray) and read brighter than the
    volume spike. The one line allowed is the projected date, which has no bar."""
    import re
    pine = PINE.read_text()
    hits = _marker_lines(pine)
    assert hits, "the projected halving has no marker at all"
    proj = {
        str(h["date"])
        for h in _halvings()
        if str(h["reason_code"]).strip().lower() == "projected"
    }
    assert proj, "no projected halving in events.csv"
    for y, m, d, *_ in hits:
        assert f"{int(y)}-{int(m):02d}-{int(d):02d}" in proj, (
            f"observed halving {y}-{m}-{d} is drawn twice (band + line)"
        )
    assert len(hits) == 6, f"expected one projected line per asset, found {len(hits)}"
    assert len({(c, w) for *_, c, w in hits}) == 1, (
        "projected lines disagree on colour/width across asset blocks"
    )
    assert {(c, w) for *_, c, w in hits} == {("halvingBgTransp", "2")}, (
        "the projected line does not share the band's colour and transparency"
    )


def test_marker_y_is_literal_and_per_asset():
    """A line needs a y-range. It must be the asset's own band edges (so the line
    cannot move the price axis -- both prices are drawn already), and it must be
    literal: Vela resolves a line's y per bar and silently drops lines whose y
    comes from ta.highest()/ta.lowest(). Probe evidence: the literal-y line at
    2028-04-01 painted; the series-y lines at 2027-01-01 and 2027-07-01 did not."""
    pine = PINE.read_text()
    assert "ta.highest(high" not in pine, "series-y came back; Vela never paints it"
    assert "ta.lowest(low" not in pine, "series-y came back; Vela never paints it"
    assert "chart.top_visible_price" not in pine, "chart.* does not exist in Vela"
    assert "chart.bottom_visible_price" not in pine, "chart.* does not exist in Vela"
    # a distinct y pair per asset block, not one global pair for everything
    pairs = {(ylo, yhi) for _, _, _, ylo, yhi, _, _ in _marker_lines(pine)}
    assert len(pairs) == 6, f"expected one y pair per asset, found {pairs}"


def test_line_budget_covers_the_markers():
    """The zone primitives plus the one projected marker must fit the budget."""
    pine = PINE.read_text()
    import re
    m = re.search(r"max_lines_count=(\d+)", pine)
    assert m, "indicator() sets no max_lines_count"
    assert int(m.group(1)) >= 50, "max_lines_count is too small for the marker set"


def test_no_labels_on_halving_markers():
    """The halving text boxes were visual noise; dates and countdown live in
    the corner table, and nothing else may label a halving marker."""
    pine = PINE.read_text()
    assert "hlTag" not in pine, "per-bar halving label came back"
    assert '"NEXT HALVING ->"' not in pine, "next-halving label came back"
    assert "halvingLabels" not in pine, "dead label input came back"


def test_band_carries_a_baked_transparency_input():
    """The published default is the value the live chart was tuned to, so a fresh
    import reproduces the intended look instead of resetting. It is 92 because
    that is the transparency of the volume-spike band it must match."""
    pine = PINE.read_text()
    assert (
        'int   halvingBgTransp = input.int(92, "Halving transparency '
        '(92 = same as the volume-spike marker)"'
        in pine
    ), "halving marker transparency input drifted"


def test_projected_date_is_marked_as_projected():
    """The next halving is an estimate from block cadence; the corner table must
    not read it as an observed event."""
    pine = PINE.read_text()
    for h in _halvings():
        if str(h["reason_code"]).strip().lower() == "projected":
            assert f'~{h["date"]} (proj)' in pine, (
                f"projected halving {h['date']} does not carry the ~ / (proj) marker"
            )


def test_next_halving_corner_table_survives_any_range():
    """A ray at a future date is off-screen right, and past rays vanish on any
    range that holds no halving. The corner table is the element that is always
    visible, so it carries the date and the days-remaining countdown."""
    pine = PINE.read_text()
    assert "var table halvingTbl = table.new(position.top_right" in pine
    assert 'table.cell(halvingTbl, 0, 0, "NEXT HALVING"' in pine
    assert "int halvingDays = int((timestamp(" in pine
    assert 'str.tostring(halvingDays)' in pine
    assert "- time)" in pine
    # it must sit inside barstate.islast, not run on every bar
    assert pine.index('table.cell(halvingTbl, 0, 0, "NEXT HALVING"') > pine.index("if barstate.islast")


def test_pine_title_carries_a_content_derived_build_tag():
    """Every build must be uniquely named so Vela's "My Scripts" list can tell two
    builds of this overlay apart. Re-importing one fixed name stacked
    indistinguishable copies of the script, and the chart kept silently running
    whichever duplicate came first -- the whole reason this debugging took so
    long. The tag is derived from the script body, so identical content yields
    an identical name and any code change gets a new one automatically."""
    import re
    pine = PINE.read_text()
    m = re.search(r'indicator\("Crypto Cycle Zones \(model\) ([0-9a-f]{6})"', pine)
    assert m, f"Pine title has no 6-hex build tag: {pine.splitlines()[6][:80]}"
    body = pine.replace(m.group(1), "")
    import hashlib
    expected = hashlib.sha1(body.encode("utf-8")).hexdigest()[:6]
    assert m.group(1) == expected, "build tag is not the content hash of the script"


def test_halving_input_group_exists():
    pine = PINE.read_text()
    for expected in (
        'const string HALVING_GROUP = "Halving lines"',
        'input.bool(true, "Show halving lines"',
        'input.color(#22c55e, "Halving line color"',
    ):
        assert expected in pine, f"missing halving input: {expected}"


def test_daily_detector_is_guarded_against_intraday_charts():
    """request.security_lower_tf(..., "D", ...) raises a runtime error on any
    chart below 1D, and a runtime error aborts the whole script -- which took
    the zones and the halving markers down with it on 1h/4h charts. The call
    must be conditional, never unconditional."""
    pine = PINE.read_text()
    assert 'volTopDailyArr = request.security_lower_tf(syminfo.tickerid, "D", f_volTopDailyOK())' not in pine, (
        "unconditional daily lower-tf request; it errors on intraday charts"
    )
    assert "var volTopDailyArr = array.new_bool(0)" in pine
    assert "if timeframe.in_seconds() >= 86400" in pine
    assert 'volTopDailyArr := request.security_lower_tf(syminfo.tickerid, "D", f_volTopDailyOK())' in pine


def test_opacity_defaults_match_published_chart_values():
    """The published defaults are the values the live chart instance was tuned
    to, so a fresh import reproduces the intended look instead of resetting."""
    pine = PINE.read_text()
    for expected in (
        "int boxesFillInput = input.int(75,",
        "int boxesBorderInput = input.int(75,",
        "int outerFillInput = input.int(85,",
        "int outerBorderInput = input.int(85,",
        "int linesInput = input.int(80,",
        "int labelsInput = input.int(80,",
        "int labelsTextInput = input.int(80,",
    ):
        assert expected in pine, f"opacity default drifted: {expected}"
