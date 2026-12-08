async def run_test(page, output_dir, page_url):

    import os, tempfile

    logs = []
    responses = []
    page.on("console", lambda msg: logs.append(f"[{msg.type}] {msg.text}"))
    page.on("pageerror", lambda e: logs.append(f"[pageerror] {e}"))
    page.on("response", lambda r: responses.append((r.url, r.status)) if "/api/imports/" in r.url else None)

    await page.set_viewport_size({"width": 1920, "height": 1080})

    csv_content = "Date,Description,AWB,Debit,Credit\n2026-01-15,COD Remittance Shiprocket,AWB123456,0,1500.50\n2026-01-16,Freight Charge,AWB123457,250.00,0\n2026-01-17,Return Charge,AWB123458,100.00,0\n"
    csv_path = os.path.join(tempfile.gettempdir(), "test_universal_import.csv")
    with open(csv_path, "w") as f: f.write(csv_content)

    try:
        await page.wait_for_load_state("domcontentloaded")
        await page.wait_for_timeout(1500)
        print(f"URL: {page.url}")
        email_input = page.locator('input[type="email"], input[name="email"]').first
        if await email_input.count() > 0:
            await email_input.fill("shop.shineclub@gmail.com")
            await page.locator('input[type="password"]').first.fill("ShineClub@2026")
            await page.locator('button[type="submit"]').first.click()
            await page.wait_for_timeout(4000)
        print(f"After login URL: {page.url}")
        await page.screenshot(path="/app/test_reports/browser_iter37/automation_output/20261208_133104_7796b91b0603/retry_01_dash.jpeg", type="jpeg", quality=40, full_page=False)

        # Any uncaught runtime errors?
        err = page.locator('text="Uncaught runtime errors"')
        if await err.count() > 0:
            print("STILL has uncaught runtime errors!")
        else:
            print("No runtime error overlay")
    except Exception as e:
        print(f"Login error: {e}")

    # Find Shiprocket Billing section
    try:
        shiprocket_text = page.locator('text=/Shiprocket.*Billing/i').first
        if await shiprocket_text.count() > 0:
            await shiprocket_text.scroll_into_view_if_needed()
            parent_text = await shiprocket_text.evaluate("el => el.closest('div[class*=\"Card\"], section, div')?.innerText || ''")
            print(f"Shiprocket card context (first 500 chars):\n{parent_text[:500]}")
        else:
            print("Shiprocket Billing header not found - checking all headings")
            headings = await page.locator('h1, h2, h3, h4, p').all_text_contents()
            for h in headings[:30]:
                if h.strip(): print(f"  text: {h[:80]}")
        await page.screenshot(path="/app/test_reports/browser_iter37/automation_output/20261208_133104_7796b91b0603/retry_02_shiprocket.jpeg", type="jpeg", quality=40, full_page=False)
    except Exception as e:
        print(f"Shiprocket area error: {e}")

    # List billing inputs
    try:
        inputs = await page.locator('input[data-testid^="billing-input-"]').all()
        print(f"\nFound {len(inputs)} billing-input-* inputs")
        for inp in inputs:
            tid = await inp.get_attribute("data-testid")
            print(f"  - {tid}")

        if inputs:
            await inputs[0].set_input_files(csv_path)
            tid0 = await inputs[0].get_attribute("data-testid")
            print(f"\nUploaded CSV to {tid0}, awaiting /api/imports/analyze ...")
            # Wait for analyze
            for i in range(30):
                await page.wait_for_timeout(1000)
                dialog = page.locator('[data-testid="universal-import-dialog"]')
                if await dialog.count() > 0 and await dialog.is_visible():
                    print(f"Dialog opened after {i+1}s")
                    break
            else:
                print("Dialog did not open within 30s")

            for url, status in responses:
                print(f"  API: {status} {url}")

            for tid in ["universal-import-dialog", "universal-identification", "universal-stats", "universal-records", "universal-commit"]:
                el = page.locator(f'[data-testid="{tid}"]')
                cnt = await el.count()
                vis = (await el.first.is_visible()) if cnt > 0 else False
                print(f"  testid [{tid}]: count={cnt} visible={vis}")

            await page.screenshot(path="/app/test_reports/browser_iter37/automation_output/20261208_133104_7796b91b0603/retry_03_dialog.jpeg", type="jpeg", quality=40, full_page=False)
    except Exception as e:
        print(f"Shiprocket upload error: {e}")
        import traceback; traceback.print_exc()

    # Click a record row for "why"
    try:
        records = page.locator('[data-testid="universal-records"]')
        if await records.count() > 0:
            clickable = records.locator('tr[role], tr.cursor-pointer, tr, button').nth(1)
            if await clickable.count() > 0:
                await clickable.click(force=True)
                await page.wait_for_timeout(800)
                await page.screenshot(path="/app/test_reports/browser_iter37/automation_output/20261208_133104_7796b91b0603/retry_04_why.jpeg", type="jpeg", quality=40, full_page=False)
                # Look for why/explanation text
                why = await page.locator('text=/why|explanation|reason/i').all_text_contents()
                print(f"Why/explanation elements: {why[:3]}")
    except Exception as e:
        print(f"Row click error: {e}")

    # Commit
    try:
        commit_btn = page.locator('[data-testid="universal-commit"]')
        if await commit_btn.count() > 0:
            enabled = await commit_btn.is_enabled()
            print(f"\nCommit enabled: {enabled}")
            if enabled:
                await commit_btn.click(force=True)
                print("Commit clicked, waiting...")
                await page.wait_for_timeout(6000)
                for url, status in responses:
                    if "commit" in url:
                        print(f"  Commit API: {status} {url}")
                toast = page.locator('[data-sonner-toast], [role="status"]')
                if await toast.count() > 0:
                    print(f"Toast: {await toast.first.text_content()}")
                await page.screenshot(path="/app/test_reports/browser_iter37/automation_output/20261208_133104_7796b91b0603/retry_05_after_commit.jpeg", type="jpeg", quality=40, full_page=False)
    except Exception as e:
        print(f"Commit error: {e}")

    # Close any dialog
    await page.keyboard.press("Escape")
    await page.wait_for_timeout(500)

    # Now test Blitzship
    try:
        blitz = page.locator('text=/Blitzship/i').first
        if await blitz.count() > 0:
            await blitz.scroll_into_view_if_needed()
            await page.wait_for_timeout(500)
            await page.screenshot(path="/app/test_reports/browser_iter37/automation_output/20261208_133104_7796b91b0603/retry_06_blitz.jpeg", type="jpeg", quality=40, full_page=False)

        # Find upload inputs in blitzship section. Look for inputs after blitzship header
        all_file_inputs = await page.locator('input[type="file"]').all()
        print(f"\nTotal file inputs: {len(all_file_inputs)}")
        # inputs with testid containing block names
        blitz_testids = await page.evaluate("""() => {
            return Array.from(document.querySelectorAll('input[type="file"]')).map(el => el.getAttribute('data-testid'));
        }""")
        print(f"All file input testids: {blitz_testids}")

        # Find a blitzship-specific input (not billing-input)
        blitz_candidates = [t for t in blitz_testids if t and 'billing-input' not in t]
        print(f"Blitzship candidate testids: {blitz_candidates}")

        if blitz_candidates:
            target = page.locator(f'input[data-testid="{blitz_candidates[0]}"]')
            responses.clear()
            await target.set_input_files(csv_path)
            print(f"Uploaded to {blitz_candidates[0]}, waiting for dialog...")
            for i in range(30):
                await page.wait_for_timeout(1000)
                dialog = page.locator('[data-testid="universal-import-dialog"]')
                if await dialog.count() > 0 and await dialog.is_visible():
                    print(f"Blitz dialog opened after {i+1}s")
                    break
            else:
                print("Blitz dialog did not open")

            for url, status in responses:
                print(f"  Blitz API: {status} {url}")
            await page.screenshot(path="/app/test_reports/browser_iter37/automation_output/20261208_133104_7796b91b0603/retry_07_blitz_dialog.jpeg", type="jpeg", quality=40, full_page=False)

            # Check for routed-from hint
            routed = page.locator('text=/routed|routed-from/i')
            if await routed.count() > 0:
                print(f"Routed-from hint: {await routed.first.text_content()}")

            commit_btn = page.locator('[data-testid="universal-commit"]')
            if await commit_btn.count() > 0 and await commit_btn.is_enabled():
                await commit_btn.click(force=True)
                await page.wait_for_timeout(6000)
                for url, status in responses:
                    if "commit" in url:
                        print(f"  Blitz commit API: {status} {url}")
                await page.screenshot(path="/app/test_reports/browser_iter37/automation_output/20261208_133104_7796b91b0603/retry_08_blitz_commit.jpeg", type="jpeg", quality=40, full_page=False)
    except Exception as e:
        print(f"Blitzship error: {e}")
        import traceback; traceback.print_exc()

    print("\n--- Console logs (last 30) ---")
    for l in logs[-30:]:
        print(l)

