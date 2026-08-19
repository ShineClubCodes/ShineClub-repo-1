"""Pure-logic tests for the authoritative COGS engine (versioning + identity)."""
import cogs_engine as ce


def test_product_key_sku_first():
    assert ce.product_key("SHAMP-1L", "999", "Car Shampoo") == ("SHAMP-1L", True)
    assert ce.product_key("", "999", "Car Shampoo") == ("999", True)
    k, stable = ce.product_key("", "", "Car Shampoo 1L")
    assert k == "car shampoo 1l" and stable is False
    assert ce.product_key("", "", "") == ("?", False)


def test_pick_version_effective_dating():
    hist = [
        {"unit_cogs": 80.0, "effective_date": "2026-01-01"},
        {"unit_cogs": 90.0, "effective_date": "2026-03-01"},
    ]
    # order before any version -> earliest (never uncosted)
    assert ce._pick_version(hist, "2025-12-01") == (80.0, "2026-01-01")
    # january order keeps 80
    assert ce._pick_version(hist, "2026-01-15") == (80.0, "2026-01-01")
    # february order still 80 (90 not yet effective)
    assert ce._pick_version(hist, "2026-02-15") == (80.0, "2026-01-01")
    # march+ order uses 90
    assert ce._pick_version(hist, "2026-03-05") == (90.0, "2026-03-01")
    assert ce._pick_version(hist, "2026-09-01") == (90.0, "2026-03-01")


def test_pick_version_single():
    hist = [{"unit_cogs": 185.0, "effective_date": "2026-08-18"}]
    # single version applies to all dates, incl. earlier ones
    assert ce._pick_version(hist, "2026-01-01") == (185.0, "2026-08-18")
    assert ce._pick_version(hist, "2026-12-01") == (185.0, "2026-08-18")


def test_norm_name():
    assert ce._norm_name("  Twisted   Loop  ") == "twisted loop"
    assert ce._norm_name(None) == ""
