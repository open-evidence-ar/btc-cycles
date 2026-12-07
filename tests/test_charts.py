import hashlib
import platform
import sys
from pathlib import Path

# Allow `python tests/test_charts.py` standalone: conftest lives beside us and
# is normally put on sys.path by pytest's rootdir insertion.
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from conftest import committed_chart_platform, rendered_chart_dir

CHARTS_DIR = Path('assets/charts')
PNG_SIGNATURE = b'\x89PNG\r\n\x1a\n'
CHART_IDS = ['C1', 'C2', 'C3', 'C4', 'C5', 'C6', 'C7', 'C8', 'C8b', 'C8c', 'C8d', 'C8g', 'C8h', 'C9', 'C-SMA']


def _sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(8192), b''):
            h.update(chunk)
    return h.hexdigest()


def _assert_valid_png(path):
    data = path.read_bytes()
    assert data.startswith(PNG_SIGNATURE), f"{path} is not a valid PNG"
    assert len(data) > 10000, f"{path} suspiciously small ({len(data)}B)"


def test_all_html_files_exist():
    for cid in CHART_IDS:
        path = CHARTS_DIR / f'{cid}.html'
        assert path.exists(), f"Missing: {path}"


def test_all_png_files_exist():
    for cid in CHART_IDS:
        path = CHARTS_DIR / f'{cid}.png'
        assert path.exists(), f"Missing: {path}"


def test_html_files_nonempty():
    for cid in CHART_IDS:
        path = CHARTS_DIR / f'{cid}.html'
        assert path.stat().st_size > 1000, f"{cid}.html too small: {path.stat().st_size}"


def test_png_files_nonempty():
    for cid in CHART_IDS:
        path = CHARTS_DIR / f'{cid}.png'
        assert path.stat().st_size > 10000, f"{cid}.png too small: {path.stat().st_size}"


def test_html_contains_plotly():
    """Each HTML file should contain embedded Plotly JSON."""
    for cid in CHART_IDS:
        path = CHARTS_DIR / f'{cid}.html'
        content = path.read_text(encoding='utf-8', errors='ignore')
        assert 'plotly' in content.lower(), f"{cid}.html missing Plotly content"


def test_png_determinism(rendered_chart_hashes):
    """Committed PNGs must equal a fresh re-render from CURRENT derived data.

    The charts are re-rendered by the session-scoped ``rendered_chart_hashes``
    fixture from the same inputs the committed PNGs were built from, so a data
    refresh that legitimately rebuilds charts needs NO pin update: the check
    re-derives its own expectation every run instead of reading stored hashes.

    On the recorded platform (``tests/chart_platform.json``) every committed
    PNG must be byte-identical to the fresh render — a failure then means one
    of exactly two things: the committed charts are stale (rebuild with
    ``python scripts/build_charts.py`` and commit the output), or the renderer
    is truly nondeterministic for unchanged inputs.  On any other platform byte
    equality of rendered PNGs is not expected (fonts, anti-aliasing,
    kaleido/Chromium differ per OS), so both sets are validated as non-trivial
    PNGs instead and the byte comparison is skipped.
    """
    committed = {p.name for p in CHARTS_DIR.glob('*.png')}
    rendered = set(rendered_chart_hashes)
    assert committed == rendered, (
        "committed chart set differs from a fresh render: "
        f"committed-only (stale) = {sorted(committed - rendered)}; "
        f"rendered-only (missing committed PNG) = {sorted(rendered - committed)}"
    )

    if committed_chart_platform() == platform.system().lower():
        for name in sorted(rendered):
            got = _sha256(CHARTS_DIR / name)
            assert got == rendered_chart_hashes[name], (
                f"{name}: committed chart is stale or renderer nondeterministic — "
                f"rebuild with python scripts/build_charts.py "
                f"(committed {got[:12]} != fresh {rendered_chart_hashes[name][:12]})"
            )
    else:
        for name in sorted(rendered):
            _assert_valid_png(CHARTS_DIR / name)
        out_dir = rendered_chart_dir()
        assert out_dir is not None, "fixture rendered dir unavailable"
        for name in sorted(rendered):
            _assert_valid_png(out_dir / name)
        print("  PNG byte comparison skipped (committed charts recorded on a different platform)")


def test_all_chart_pngs_rendered(rendered_chart_hashes):
    """Every committed PNG must be produced by a fresh build_all_charts() render.

    Guards against chart outputs being added to the site without a renderer
    behind them (Fix 7: C-CAL, C8e, C8f, C8h were previously unpinned).  No
    static file requirement — the rendered set is re-derived each run.
    """
    committed = sorted(p.name for p in CHARTS_DIR.glob('*.png'))
    missing = [name for name in committed if name not in rendered_chart_hashes]
    assert not missing, (
        f"committed PNGs never rendered by build_all_charts(): {missing}"
    )


if __name__ == '__main__':
    # Only the static-file tests run standalone; the fixture-based tests
    # (test_png_determinism, test_all_chart_pngs_rendered) need pytest.
    test_all_html_files_exist()
    print("PASS: test_all_html_files_exist")
    test_all_png_files_exist()
    print("PASS: test_all_png_files_exist")
    test_html_files_nonempty()
    print("PASS: test_html_files_nonempty")
    test_png_files_nonempty()
    print("PASS: test_png_files_nonempty")
    test_html_contains_plotly()
    print("PASS: test_html_contains_plotly")
    print("\nALL TESTS PASSED!")
