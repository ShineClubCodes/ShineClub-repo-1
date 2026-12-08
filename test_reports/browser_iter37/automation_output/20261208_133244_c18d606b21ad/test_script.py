async def run_test(page, output_dir, page_url):

    import os, tempfile, json

    logs = []
    responses = []
    page.on("console", lambda msg: logs.append(f"[{msg.type}] {msg.text}"))
    page.on("pageerror", lambda e: logs.append(f"[pageerror] {e}"))
    def on_resp(r):
        if "/api/imports/" in r.url:
            responses.append((r.request.method, r.url, r.status))
    page.on("response", on_resp)

    await page.set_viewport_size({"width": 1920, "height": 1080})

    csv = "Date,Description,AWB,Debit,Credit\n2026-01-15,COD Remittance Shiprocket,AWB123456,0,1500.50\n2026-01-16,Freight Charge GST,AWB123457,250.00,0\n2026-01-17,Return Charge,AWB123458,100.00,0\n"
    csv_path = os.path.join(tempfile.gettempdir(), "test_ui.csv")
    with open(csv_path, "w") as f: f.write(csv)

    # Login
    await page.wait_for_load_state("domcontentloaded")
    await page.wait_for_timeout(1500)
    if "/login" in page.url:
        await page.locator('input[type="email"]').first.fill("shop.shineclub@gmail.com")
        await page.locator('input[type="password"]').first.fill("ShineClub@2026")
        await page.locator('button[type="submit"]').first.click()
        await page.wait_for_timeout(4000)
    print(f"After login: {page.url}")

    # ====== PART A: Dashboard - BlitzshipImports ======
    print("\n=== Part A: Blitzship on Dashboard ===")
    # Scroll all the way to find Blitzship section
    for _ in range(20):
        await page.mouse.wheel(0, 800)
        await page.wait_for_timeout(200)

    blitz_header = page.locator('text=/Blitzship.*Financial|Financial Imports.*Blitz|Blitzship.*Imports/i').first
    if await blitz_header.count() > 0:
        await blitz_header.scroll_into_view_if_needed()
        print("Blitzship section found on dashboard")
    else:
        # Try just Blitzship
        bh = page.locator('text=/Blitzship/i').all()
        bh = await bh
        print(f"Blitzship-containing elements: {len(bh)}")
        for b in bh[:5]:
            t = await b.text_content()
            print(f"  - {(t or '')[:100]}")
    await page.wait_for_timeout(500)
    await page.screenshot(path="/app/test_reports/browser_iter37/automation_output/20261208_133244_c18d606b21ad/A1_blitz_section.jpeg", type="jpeg", quality=40, full_page=False)

    # Check for intelligent importer sub-line
    body_text = await page.evaluate("() => document.body.innerText")
    if "universal intelligent" in body_text.lower() or "intelligent importer" in body_text.lower():
        print("'intelligent importer' sub-line present on dashboard")
    else:
        print("intelligent importer sub-line NOT found on dashboard")

    # Find blitzship file inputs - these are hidden, so just find them
    file_inputs = await page.locator('input[type="file"]').all()
    print(f"Total file inputs: {len(file_inputs)}")
    for i, inp in enumerate(file_inputs):
        tid = await inp.get_attribute("data-testid")
        # Get parent context
        parent_txt = await inp.evaluate("el => (el.closest('div[class*=\"Card\"]')?.innerText || el.closest('section')?.innerText || '').slice(0, 120)")
        print(f"  input[{i}] testid={tid} ctx={parent_txt[:80]!r}")

    # Pick a blitzship input (not cod-import-input)
    blitz_inputs = []
    for inp in file_inputs:
        tid = await inp.get_attribute("data-testid")
        if tid != "cod-import-input":
            ctx = await inp.evaluate("el => (el.closest('div[class*=\"Card\"]')?.innerText || '').toLowerCase()")
            if "blitz" in ctx:
                blitz_inputs.append((tid, inp))

    print(f"\nBlitzship-context inputs: {len(blitz_inputs)}")

    if blitz_inputs:
        responses.clear()
        await blitz_inputs[0][1].set_input_files(csv_path)
        print(f"Uploaded CSV to blitzship input [{blitz_inputs[0][0]}]")
        # Wait for dialog
        opened = False
        for i in range(30):
            await page.wait_for_timeout(1000)
            dlg = page.locator('[data-testid="universal-import-dialog"]')
            if await dlg.count() > 0 and await dlg.is_visible():
                print(f"Universal dialog opened after {i+1}s")
                opened = True
                break
        if not opened:
            print("Universal dialog did NOT open for blitzship")
        for m, u, s in responses: print(f"  API {m} {s} {u}")

        for tid in ["universal-import-dialog", "universal-identification", "universal-stats", "universal-records", "universal-commit"]:
            el = page.locator(f'[data-testid="{tid}"]')
            cnt = await el.count()
            print(f"  [{tid}]: count={cnt}")

        await page.screenshot(path="/app/test_reports/browser_iter37/automation_output/20261208_133244_c18d606b21ad/A2_blitz_dialog.jpeg", type="jpeg", quality=40, full_page=False)

        # routed-from hint?
        routed = page.locator('text=/routed|hint/i')
        rc = await routed.count()
        print(f"routed/hint elements: {rc}")

        # Click a record row
        try:
            records_rows = page.locator('[data-testid="universal-records"] tr')
            rcount = await records_rows.count()
            print(f"Record rows: {rcount}")
            if rcount > 1:
                await records_rows.nth(1).click(force=True)
                await page.wait_for_timeout(800)
                # Look for expansion
                exp_txt = await page.evaluate("() => document.querySelector('[data-testid=\"universal-records\"]')?.innerText || ''")
                print(f"Records innerText (first 400): {exp_txt[:400]}")
                await page.screenshot(path="/app/test_reports/browser_iter37/automation_output/20261208_133244_c18d606b21ad/A3_row_expand.jpeg", type="jpeg", quality=40, full_page=False)
        except Exception as e:
            print(f"Row expand error: {e}")

        # Commit
        commit_btn = page.locator('[data-testid="universal-commit"]')
        if await commit_btn.count() > 0:
            enabled = await commit_btn.is_enabled()
            print(f"Commit enabled: {enabled}")
            if enabled:
                responses.clear()
                await commit_btn.click(force=True)
                await page.wait_for_timeout(8000)
                for m, u, s in responses: print(f"  Commit API {m} {s} {u}")
                toast = page.locator('[data-sonner-toast], li[data-type]')
                if await toast.count() > 0:
                    print(f"Toast after commit: {await toast.first.text_content()}")
                else:
                    print("No toast detected (may have disappeared)")
                await page.screenshot(path="/app/test_reports/browser_iter37/automation_output/20261208_133244_c18d606b21ad/A4_commit_done.jpeg", type="jpeg", quality=40, full_page=False)

    # ====== PART B: Shiprocket integration page - BillingUploads ======
    print("\n=== Part B: Shiprocket Billing Uploads ===")
    # Close dialog first
    await page.keyboard.press("Escape")
    await page.wait_for_timeout(500)

    # Navigate to Shiprocket page via sidebar
    ship_link = page.locator('a:has-text("Shiprocket"), text="Shiprocket"').first
    if await ship_link.count() > 0:
        await ship_link.click(force=True)
        await page.wait_for_timeout(3000)
    print(f"URL now: {page.url}")

    # Scroll to find Shiprocket Billing Uploads card
    for _ in range(15):
        await page.mouse.wheel(0, 600)
        await page.wait_for_timeout(150)

    sb = page.locator('text=/Shiprocket Billing Uploads/i').first
    if await sb.count() > 0:
        await sb.scroll_into_view_if_needed()
        print("Found Shiprocket Billing Uploads card")
        body_text = await page.evaluate("() => document.body.innerText")
        if "intelligent importer" in body_text.lower():
            print("intelligent importer sub-line present on Shiprocket page")
        else:
            print("intelligent importer sub-line NOT found on Shiprocket page")
    else:
        print("Shiprocket Billing Uploads NOT found")

    await page.screenshot(path="/app/test_reports/browser_iter37/automation_output/20261208_133244_c18d606b21ad/B1_billing_card.jpeg", type="jpeg", quality=40, full_page=False)

    billing_inputs = await page.locator('input[data-testid^="billing-input-"]').all()
    print(f"billing-input-* count: {len(billing_inputs)}")
    for inp in billing_inputs:
        print(f"  - {await inp.get_attribute('data-testid')}")

    if billing_inputs:
        responses.clear()
        await billing_inputs[0].set_input_files(csv_path)
        print("Uploaded CSV via billing-input-freight_gst")
        opened = False
        for i in range(30):
            await page.wait_for_timeout(1000)
            dlg = page.locator('[data-testid="universal-import-dialog"]')
            if await dlg.count() > 0 and await dlg.is_visible():
                print(f"Universal dialog opened after {i+1}s on billing upload")
                opened = True
                break
        if not opened:
            print("Universal dialog did NOT open on billing upload")
        for m, u, s in responses: print(f"  API {m} {s} {u}")

        for tid in ["universal-import-dialog", "universal-identification", "universal-stats", "universal-records", "universal-commit"]:
            el = page.locator(f'[data-testid="{tid}"]')
            print(f"  [{tid}]: count={await el.count()}")

        await page.screenshot(path="/app/test_reports/browser_iter37/automation_output/20261208_133244_c18d606b21ad/B2_billing_dialog.jpeg", type="jpeg", quality=40, full_page=False)

        commit_btn = page.locator('[data-testid="universal-commit"]')
        if await commit_btn.count() > 0 and await commit_btn.is_enabled():
            responses.clear()
            await commit_btn.click(force=True)
            await page.wait_for_timeout(8000)
            for m, u, s in responses: print(f"  Billing Commit API {m} {s} {u}")
            await page.screenshot(path="/app/test_reports/browser_iter37/automation_output/20261208_133244_c18d606b21ad/B3_billing_commit.jpeg", type="jpeg", quality=40, full_page=False)

    print("\n--- pageerrors & key logs ---")
    for l in logs[-25:]:
        if "pageerror" in l or "error" in l.lower():
            print(l)

