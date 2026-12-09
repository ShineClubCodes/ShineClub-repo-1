"""Audit copy of the Playwright script used with mcp_browser_automation.

The browser tool injects this body into an async function with `page` available.
"""

SCRIPT = r'''
console_errors = []
page_errors = []
page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
page.on("pageerror", lambda exc: page_errors.append(str(exc)))

try:
    await page.set_viewport_size({"width": 1920, "height": 1080})
    await page.goto("https://bi-dashboard-44--353jhr33.preview.emergentagent.com", wait_until="domcontentloaded")
    await page.wait_for_timeout(1000)

    if await page.get_by_test_id("login-form").is_visible():
        print("Login form visible")
        await page.get_by_test_id("login-email-input").fill("shop.shineclub@gmail.com")
        await page.get_by_test_id("login-password-input").fill("ShineClub@2026")
        await page.get_by_test_id("login-submit-button").click()
        await page.wait_for_selector('[data-testid="nav-dashboard"]', timeout=30000)
        print("Login successful")
    else:
        print("Already authenticated")

    # Ignore expected unauthenticated /me probes emitted before login; verify errors after auth/navigation.
    console_errors.clear()
    page_errors.clear()

    await page.wait_for_selector('[data-testid="business-dashboard"]', timeout=30000)
    await page.wait_for_selector('[data-testid="biz-pop-grid"] [data-testid="pop-total"]', timeout=120000)
    biz_total = await page.locator('[data-testid="biz-pop-grid"] [data-testid="pop-total"]').inner_text()
    print(f"Business dashboard population total card: {biz_total}")
    assert "957" in biz_total and "373" not in biz_total, "Business dashboard population strip regressed or missing full total"

    await page.get_by_role("button", name="Order Reconciliation", exact=True).click()
    await page.wait_for_selector('[data-testid="reconciliation-page"]', timeout=30000)
    await page.wait_for_selector('[data-testid="recon-population"]', timeout=120000)
    pop_text = await page.get_by_test_id("recon-population").inner_text()
    dq_text = await page.get_by_test_id("pop-data-quality").inner_text()
    print("Population panel text captured")
    pop_upper = pop_text.upper()
    for expected in ["TOTAL SHIPMENTS", "957", "SHIPPED ORDERS", "781", "SHIPPED SALES", "₹7,33,934"]:
        assert expected in pop_upper, f"Missing expected population text: {expected}"
    dq_lower = dq_text.lower()
    for expected in ["financial value reconciliation", "shopify+sr reconciled", "773", "shiprocket only", "8", "neither (unavailable)", "0", "shipped w/ value", "781/781", "all shipped orders have a reconciled financial value"]:
        assert expected in dq_lower, f"Missing expected reconciliation text: {expected}"
    assert await page.get_by_test_id("pop-enrich-btn").is_visible(), "Re-run enrichment button missing"
    print("Financial Value Reconciliation panel values verified")

    await page.get_by_test_id("pop-shipped-btn").click()
    await page.wait_for_selector('[data-testid="recon-ship-table"]', timeout=120000)
    await page.wait_for_function("""() => {
      const el = document.querySelector('[data-testid="recon-ship-table"]');
      return el && el.innerText.includes('shopify_shiprocket_reconciled');
    }""", timeout=120000)
    table_text = await page.get_by_test_id("recon-ship-table").inner_text()
    for expected in ["Value Used", "Shopify ₹", "Shiprocket ₹", "Source", "shopify_shiprocket_reconciled"]:
        assert expected in table_text, f"Missing expected shipped table text: {expected}"
    assert "unavailable" not in table_text.lower(), "Visible shipped table contains unavailable"
    print("Shipped table financial columns verified with no visible unavailable rows")

    await page.get_by_test_id("pop-enrich-btn").click()
    await page.wait_for_timeout(1000)
    print("Clicked Re-run enrichment button")

    # Get error messages using specific selectors
    error_text = await page.evaluate("""() => {
    const errorElements = Array.from(document.querySelectorAll('.error, [class*="error"], [id*="error"]'));
    return errorElements.map(el => el.textContent).join(", ");
    }""")
    if error_text:
        print(f"Found error message: {error_text}")
    else:
        print("No error messages found on the page")

    await page.screenshot(path="/app/test_reports/bug_verification_19_reconciliation_table.jpg", quality=40, full_page=False)
    assert not console_errors, f"Console errors found: {console_errors}"
    assert not page_errors, f"Page errors found: {page_errors}"
    print("UI verification successful; no console/page errors")
except Exception as e:
    print(f"UI verification failed: {e}")
    print(f"Console errors: {console_errors}")
    print(f"Page errors: {page_errors}")
    raise
'''