async def run_test(page, output_dir, page_url):

    import os, tempfile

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
    csv_path = os.path.join(tempfile.gettempdir(), "test_ui2.csv")
    with open(csv_path, "w") as f: f.write(csv)

    await page.wait_for_load_state("domcontentloaded")
    await page.wait_for_timeout(1500)
    if "/login" in page.url:
        await page.locator('input[type="email"]').first.fill("shop.shineclub@gmail.com")
        await page.locator('input[type="password"]').first.fill("ShineClub@2026")
        await page.locator('button[type="submit"]').first.click()
        await page.wait_for_timeout(4000)
    print(f"Dashboard URL: {page.url}")

    # Scroll to Blitzship
    for _ in range(20):
        await page.mouse.wheel(0, 800)
        await page.wait_for_timeout(100)

    print("\n=== PART A: Blitzship on Dashboard ===")
    body = await page.evaluate("() => document.body.innerText.toLowerCase()")
    print(f"'universal intelligent importer' in page text: {'universal intelligent importer' in body}")
    print(f"'intelligent importer' in page text: {'intelligent importer' in body}")

    # Grab all file inputs; blitzship ones have no testid
    file_inputs = await page.locator('input[type="file"]').all()
    blitz_inputs = []
    for inp in file_inputs:
        tid = await inp.get_attribute("data-testid")
        if tid != "cod-import-input":
            blitz_inputs.append(inp)
    print(f"Blitzship file inputs (no testid): {len(blitz_inputs)}")

    if blitz_inputs:
        responses.clear()
        await blitz_inputs[0].set_input_files(csv_path)
        print("Uploaded CSV to first blitzship input")
        opened = False
        for i in range(45):
            await page.wait_for_timeout(1000)
            dlg = page.locator('[data-testid="universal-import-dialog"]')
            if await dlg.count() > 0:
                vis = await dlg.is_visible()
                if vis:
                    print(f"Universal dialog OPENED after {i+1}s")
                    opened = True
                    break
        if not opened:
            print("Dialog did NOT open within 45s")
        for m, u, s in responses: print(f"  API {m} {s} {u}")

        for tid in ["universal-import-dialog", "universal-identification", "universal-stats", "universal-records", "universal-commit"]:
            el = page.locator(f'[data-testid="{tid}"]')
            print(f"  testid [{tid}]: count={await el.count()}")

        # Sample dialog content
        dlg_text = await page.evaluate("() => document.querySelector('[data-testid=\"universal-import-dialog\"]')?.innerText || 'NONE'")
        print(f"\nDialog text (first 800):\n{dlg_text[:800]}")

        await page.screenshot(path="/app/test_reports/browser_iter37/automation_output/20261208_133343_62feb073a83f/F1_blitz_dialog.jpeg", type="jpeg", quality=40, full_page=False)

        # Click a record row for "why"
        rows = page.locator('[data-testid="universal-records"] tr')
        rcount = await rows.count()
        print(f"\nRecord rows: {rcount}")
        if rcount > 1:
            try:
                await rows.nth(1).click(force=True)
                await page.wait_for_timeout(800)
                dlg_text2 = await page.evaluate("() => document.querySelector('[data-testid=\"universal-import-dialog\"]')?.innerText || ''")
                # Diff
                new_content = dlg_text2[len(dlg_text):] if len(dlg_text2) > len(dlg_text) else "no expansion"
                print(f"After row click, new content length delta: {len(dlg_text2) - len(dlg_text)}")
                await page.screenshot(path="/app/test_reports/browser_iter37/automation_output/20261208_133343_62feb073a83f/F2_row_click.jpeg", type="jpeg", quality=40, full_page=False)
            except Exception as e: print(f"Row click error: {e}")

        # Commit
        commit_btn = page.locator('[data-testid="universal-commit"]')
        if await commit_btn.count() > 0:
            enabled = await commit_btn.is_enabled()
            print(f"\nCommit enabled: {enabled}")
            if enabled:
                responses.clear()
                await commit_btn.click(force=True)
                await page.wait_for_timeout(8000)
                for m, u, s in responses: print(f"  Commit API {m} {s} {u}")
                # Dialog closed?
                dlg = page.locator('[data-testid="universal-import-dialog"]')
                still_vis = (await dlg.is_visible()) if await dlg.count() > 0 else False
                print(f"Dialog still visible after commit: {still_vis}")
                # Toast
                toasts = await page.locator('[data-sonner-toast], li[data-type]').all()
                for t in toasts[:3]:
                    print(f"Toast: {await t.text_content()}")
                await page.screenshot(path="/app/test_reports/browser_iter37/automation_output/20261208_133343_62feb073a83f/F3_blitz_commit.jpeg", type="jpeg", quality=40, full_page=False)

    # ====== PART B: Navigate to Shiprocket page for BillingUploads ======
    print("\n=== PART B: Shiprocket Billing Uploads ===")
    await page.keyboard.press("Escape")
    await page.wait_for_timeout(500)

    # navigate via sidebar link
    try:
        link = page.locator('a[href="/shiprocket"], a[href*="shiprocket"]').first
        if await link.count() > 0:
            await link.click(force=True)
        else:
            # by text
            await page.get_by_text("Shiprocket", exact=True).first.click(force=True)
        await page.wait_for_timeout(3000)
    except Exception as e:
        print(f"Nav error: {e}")
    print(f"URL now: {page.url}")

    for _ in range(20):
        await page.mouse.wheel(0, 500)
        await page.wait_for_timeout(100)

    body2 = await page.evaluate("() => document.body.innerText.toLowerCase()")
    print(f"'intelligent importer' on Shiprocket page: {'intelligent importer' in body2}")

    billing_inputs = await page.locator('input[data-testid^="billing-input-"]').all()
    print(f"billing-input-* count: {len(billing_inputs)}")
    for inp in billing_inputs:
        print(f"  - {await inp.get_attribute('data-testid')}")

    await page.screenshot(path="/app/test_reports/browser_iter37/automation_output/20261208_133343_62feb073a83f/G1_shiprocket_page.jpeg", type="jpeg", quality=40, full_page=False)

    if billing_inputs:
        responses.clear()
        await billing_inputs[1].set_input_files(csv_path)  # cod_remittance
        tid = await billing_inputs[1].get_attribute('data-testid')
        print(f"\nUploaded CSV via {tid}")
        opened = False
        for i in range(45):
            await page.wait_for_timeout(1000)
            dlg = page.locator('[data-testid="universal-import-dialog"]')
            if await dlg.count() > 0 and await dlg.is_visible():
                print(f"Dialog opened after {i+1}s")
                opened = True
                break
        if not opened:
            print("Dialog did NOT open for billing input")
        for m, u, s in responses: print(f"  API {m} {s} {u}")

        for t in ["universal-import-dialog", "universal-identification", "universal-stats", "universal-records", "universal-commit"]:
            el = page.locator(f'[data-testid="{t}"]')
            print(f"  [{t}]: count={await el.count()}")

        # Legacy preview dialog check
        legacy = page.locator('text=/preview|legacy preview/i')
        print(f"Legacy preview text mentions: {await legacy.count()}")

        await page.screenshot(path="/app/test_reports/browser_iter37/automation_output/20261208_133343_62feb073a83f/G2_billing_dialog.jpeg", type="jpeg", quality=40, full_page=False)

        commit_btn = page.locator('[data-testid="universal-commit"]')
        if await commit_btn.count() > 0 and await commit_btn.is_enabled():
            responses.clear()
            await commit_btn.click(force=True)
            await page.wait_for_timeout(8000)
            for m, u, s in responses: print(f"  Billing Commit {m} {s} {u}")
            await page.screenshot(path="/app/test_reports/browser_iter37/automation_output/20261208_133343_62feb073a83f/G3_billing_commit.jpeg", type="jpeg", quality=40, full_page=False)

    print("\n--- Errors/warnings ---")
    for l in logs:
        if "error" in l.lower() or "warn" in l.lower():
            print(l)

