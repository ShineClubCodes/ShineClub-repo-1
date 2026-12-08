async def run_test(page, output_dir, page_url):

    import os, tempfile

    logs = []
    page.on("console", lambda msg: logs.append(f"[{msg.type}] {msg.text}"))
    page.on("pageerror", lambda e: logs.append(f"[pageerror] {e}"))

    await page.set_viewport_size({"width": 1920, "height": 1080})

    # Create a CSV file
    csv_content = "Date,Description,AWB,Debit,Credit\n2026-01-15,COD Remittance,AWB123456,0,1500.50\n2026-01-16,Freight Charge,AWB123457,250.00,0\n2026-01-17,Return Charge,AWB123458,100.00,0\n"
    csv_path = os.path.join(tempfile.gettempdir(), "test_universal_import.csv")
    with open(csv_path, "w") as f:
        f.write(csv_content)
    print(f"CSV created at {csv_path}")

    try:
        # Login
        await page.wait_for_load_state("domcontentloaded")
        await page.wait_for_timeout(1500)
        print(f"Current URL: {page.url}")

        # Login flow
        email_input = page.locator('input[type="email"], input[name="email"]').first
        if await email_input.count() > 0:
            await email_input.fill("shop.shineclub@gmail.com")
            await page.locator('input[type="password"]').first.fill("ShineClub@2026")
            # Submit
            submit_btn = page.locator('button[type="submit"], button:has-text("Login"), button:has-text("Sign in")').first
            await submit_btn.click()
            print("Login submitted")
            await page.wait_for_timeout(3000)
        print(f"After login URL: {page.url}")
        await page.screenshot(path="/app/test_reports/browser_iter37/automation_output/20261208_132953_686780b90233/01_dashboard.jpeg", type="jpeg", quality=40, full_page=False)
    except Exception as e:
        print(f"Login error: {e}")

    # Look for Shiprocket Billing card
    try:
        # Find the sub-line about universal intelligent importer
        body = await page.content()
        if "intelligent" in body.lower() or "universal" in body.lower():
            print("Found 'intelligent/universal' text on dashboard page")

        # Scroll to Shiprocket Billing Uploads
        shiprocket_card = page.locator('text=/Shiprocket.*Billing/i').first
        if await shiprocket_card.count() > 0:
            await shiprocket_card.scroll_into_view_if_needed()
            print("Found Shiprocket Billing Uploads card")
        else:
            print("Shiprocket Billing Uploads card NOT found on this page")

        await page.screenshot(path="/app/test_reports/browser_iter37/automation_output/20261208_132953_686780b90233/02_shiprocket_area.jpeg", type="jpeg", quality=40, full_page=False)
    except Exception as e:
        print(f"Shiprocket scroll error: {e}")

    # Try to find billing upload inputs
    try:
        inputs = await page.locator('input[data-testid^="billing-input-"]').all()
        print(f"Found {len(inputs)} billing-input inputs")
        for inp in inputs:
            tid = await inp.get_attribute("data-testid")
            print(f"  - {tid}")

        if len(inputs) > 0:
            # Set up listener for /api/imports/analyze
            responses = []
            page.on("response", lambda r: responses.append((r.url, r.status)) if "/api/imports/" in r.url else None)

            await inputs[0].set_input_files(csv_path)
            print(f"File uploaded to first billing input")

            # Wait for analyze request
            await page.wait_for_timeout(8000)

            for url, status in responses:
                print(f"  API: {status} {url}")

            # Check for dialog
            dialog = page.locator('[data-testid="universal-import-dialog"]')
            print(f"universal-import-dialog visible: {await dialog.is_visible() if await dialog.count() > 0 else 'NOT FOUND'}")

            # Check testids
            for tid in ["universal-import-dialog", "universal-identification", "universal-stats", "universal-records", "universal-commit"]:
                el = page.locator(f'[data-testid="{tid}"]')
                cnt = await el.count()
                print(f"  [{tid}]: count={cnt}")

            await page.screenshot(path="/app/test_reports/browser_iter37/automation_output/20261208_132953_686780b90233/03_dialog_shiprocket.jpeg", type="jpeg", quality=40, full_page=False)
    except Exception as e:
        print(f"Shiprocket upload error: {e}")
        import traceback
        traceback.print_exc()

    # Try clicking a row for "why" explanation
    try:
        records = page.locator('[data-testid="universal-records"]')
        if await records.count() > 0:
            # First clickable row
            rows = records.locator('tr, [role="row"], button')
            n = await rows.count()
            print(f"Records rows/buttons count: {n}")
            if n > 1:
                await rows.nth(1).click(force=True)
                await page.wait_for_timeout(800)
                await page.screenshot(path="/app/test_reports/browser_iter37/automation_output/20261208_132953_686780b90233/04_row_why.jpeg", type="jpeg", quality=40, full_page=False)
                print("Clicked row for why explanation")
    except Exception as e:
        print(f"Row click error: {e}")

    # Commit
    try:
        commit_btn = page.locator('[data-testid="universal-commit"]')
        if await commit_btn.count() > 0:
            print(f"Commit button enabled: {await commit_btn.is_enabled()}")
            await commit_btn.click(force=True)
            await page.wait_for_timeout(5000)
            await page.screenshot(path="/app/test_reports/browser_iter37/automation_output/20261208_132953_686780b90233/05_after_commit.jpeg", type="jpeg", quality=40, full_page=False)
            # Any toast?
            toast = page.locator('[role="status"], .toast, [class*="toast"], [class*="Toast"]')
            if await toast.count() > 0:
                txt = await toast.first.text_content()
                print(f"Toast: {txt}")
            # Dialog closed?
            dialog = page.locator('[data-testid="universal-import-dialog"]')
            print(f"Dialog still visible after commit: {await dialog.is_visible() if await dialog.count() > 0 else 'closed'}")
    except Exception as e:
        print(f"Commit error: {e}")

    # Now test Blitzship
    try:
        # close any open dialog
        await page.keyboard.press("Escape")
        await page.wait_for_timeout(500)

        blitz = page.locator('text=/Blitzship/i').first
        if await blitz.count() > 0:
            await blitz.scroll_into_view_if_needed()
            print("Found Blitzship section")
            await page.screenshot(path="/app/test_reports/browser_iter37/automation_output/20261208_132953_686780b90233/06_blitzship.jpeg", type="jpeg", quality=40, full_page=False)

        # Look for blitzship upload inputs
        blitz_inputs = await page.locator('input[type="file"]').all()
        print(f"Total file inputs on page: {len(blitz_inputs)}")

        # Find blitzship-specific input by data-testid
        blitz_tid_inputs = await page.locator('[data-testid*="blitzship"], [data-testid*="blitz"]').all()
        print(f"Blitzship-related testids: {len(blitz_tid_inputs)}")
        for b in blitz_tid_inputs[:10]:
            tid = await b.get_attribute("data-testid")
            tag = await b.evaluate("el => el.tagName")
            print(f"  - [{tid}] <{tag}>")
    except Exception as e:
        print(f"Blitzship discovery error: {e}")

    # Try uploading via one blitzship input
    try:
        blitz_file_inputs = await page.locator('input[type="file"][data-testid*="blitz"], input[type="file"][data-testid*="Blitz"]').all()
        if not blitz_file_inputs:
            # fall back: any file input besides the first used earlier
            blitz_file_inputs = await page.locator('input[type="file"]').all()
            blitz_file_inputs = blitz_file_inputs[1:] if len(blitz_file_inputs) > 1 else []
        print(f"Blitzship file inputs candidates: {len(blitz_file_inputs)}")

        if blitz_file_inputs:
            await blitz_file_inputs[0].set_input_files(csv_path)
            print("Uploaded CSV to blitzship input")
            await page.wait_for_timeout(8000)
            dialog = page.locator('[data-testid="universal-import-dialog"]')
            print(f"Universal dialog after blitzship upload: visible={await dialog.is_visible() if await dialog.count() > 0 else 'NOT FOUND'}")
            await page.screenshot(path="/app/test_reports/browser_iter37/automation_output/20261208_132953_686780b90233/07_blitzship_dialog.jpeg", type="jpeg", quality=40, full_page=False)

            commit_btn = page.locator('[data-testid="universal-commit"]')
            if await commit_btn.count() > 0 and await commit_btn.is_enabled():
                await commit_btn.click(force=True)
                await page.wait_for_timeout(5000)
                print("Blitzship commit clicked")
                await page.screenshot(path="/app/test_reports/browser_iter37/automation_output/20261208_132953_686780b90233/08_blitz_after_commit.jpeg", type="jpeg", quality=40, full_page=False)
    except Exception as e:
        print(f"Blitzship upload error: {e}")
        import traceback
        traceback.print_exc()

    print("\n--- Console logs ---")
    for l in logs[-40:]:
        print(l)

