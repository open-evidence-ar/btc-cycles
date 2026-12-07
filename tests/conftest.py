"""Shared pytest fixtures/helpers for the chart gates (I-13, I-17.4).

The chart determinism gates used to pin each PNG's SHA-256 in
``tests/chart_snapshots.json``.  Static pins go stale on every legitimate data
refresh (the renderer is byte-deterministic for unchanged inputs; new data
necessarily changes pixels), so the pins were retired.  The gates now re-render
every chart from the CURRENT derived data into a session temp dir and compare
those bytes against the committed ``assets/charts/*.png`` — no pin to update
ever.  Byte comparison is only meaningful on the platform that produced the
committed PNGs; that platform is a one-line marker in
``tests/chart_platform.json`` (see ``committed_chart_platform()``).
"""

import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
PLATFORM_MARKER = Path(__file__).resolve().parent / "chart_platform.json"

# Set once the session fixture has rendered; None before that.
_RENDERED_DIR = None


def committed_chart_platform():
    """Platform string recorded in tests/chart_platform.json ("" if unreadable)."""
    try:
        data = json.loads(PLATFORM_MARKER.read_text(encoding="utf-8"))
        return str(data.get("platform", "")).lower()
    except (OSError, ValueError, AttributeError):
        return ""


def rendered_chart_dir():
    """Temp dir the session fixture rendered into (None before it runs)."""
    return _RENDERED_DIR


def assert_committed_pngs(rendered_hashes, names):
    """Platform-aware check of committed PNGs against a fresh render.

    Same rule everywhere: on the recorded platform every committed PNG must be
    byte-identical to the freshly rendered one; elsewhere both must simply be
    valid, non-trivial PNGs (cross-platform byte equality is not expected —
    fonts/anti-aliasing/kaleido differ per OS).
    """
    import platform

    PNG_SIG = b"\x89PNG\r\n\x1a\n"
    committed = {p.name: p for p in ROOT.joinpath("assets", "charts").glob("*.png")}
    # Accept stems ("C8") or full filenames ("C8.png") for names.
    rendered = {Path(k).stem: v for k, v in rendered_hashes.items()}

    def _valid(path):
        data = path.read_bytes()
        assert data.startswith(PNG_SIG), f"{path} is not a valid PNG"
        assert len(data) > 10000, f"{path} suspiciously small ({len(data)}B)"

    for stem in names:
        assert stem in rendered, f"{stem} was not rendered by build_all_charts()"
        assert f"{stem}.png" in committed, f"{stem} has no committed PNG in assets/charts"

    if committed_chart_platform() == platform.system().lower():
        for stem in sorted(names):
            got = hashlib.sha256(committed[f"{stem}.png"].read_bytes()).hexdigest()
            assert got == rendered[stem], (
                f"{stem}: committed chart is stale or renderer nondeterministic — "
                f"rebuild with python scripts/build_charts.py "
                f"(committed {got[:12]} != fresh {rendered[stem][:12]})"
            )
    else:
        out_dir = rendered_chart_dir()
        assert out_dir is not None, "fixture rendered dir unavailable"
        for stem in sorted(names):
            _valid(committed[f"{stem}.png"])
            _valid(out_dir / f"{stem}.png")
        print("  PNG byte comparison skipped (committed charts recorded on a different platform)")


@pytest.fixture(scope="session")
def rendered_chart_hashes(tmp_path_factory):
    """Render every chart from current inputs into a session temp dir.

    Returns ``{png_filename: sha256_hex}`` for each PNG produced.  The render
    goes to a temp dir (CHARTS_DIR is swapped and restored in ``finally``), so
    ``assets/charts`` is never touched by the test run.  Because the render
    reads the same derived data the committed PNGs were built from, a data
    refresh that rebuilds charts needs NO pin update — a mismatch means stale
    committed charts or true renderer nondeterminism.
    """
    global _RENDERED_DIR
    scripts = str(SCRIPTS_DIR)
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    import build_charts  # noqa: E402  (scripts/ added to sys.path above)

    original = build_charts.CHARTS_DIR
    out_dir = tmp_path_factory.mktemp("rendered_charts")
    try:
        build_charts.CHARTS_DIR = out_dir
        build_charts.build_all_charts()
        hashes = {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(out_dir.glob("*.png"))
        }
        assert hashes, f"build_all_charts() rendered no PNGs into {out_dir}"
        _RENDERED_DIR = out_dir
        return hashes
    finally:
        build_charts.CHARTS_DIR = original
