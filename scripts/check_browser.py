"""Check the local UI in Edge. Route workspace writes through a rollback-only transaction."""

import asyncio
from contextlib import contextmanager
from unittest.mock import patch

import httpx
from playwright.async_api import async_playwright, expect

from app import api, web
from app.main import app
from app.services import evaluation, history
from app.workspace.database import workspace_engine
from app.workspace.repository import WorkspaceRepository

URL = "http://127.0.0.1:8000"


async def check(page, base_url=URL):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.set_default_timeout(20000)
    expect.set_options(timeout=15000)
    page.set_default_navigation_timeout(30000)
    await page.goto(base_url)
    await expect(page.locator("#health-label")).to_have_text("Services online", timeout=20000)
    await page.get_by_role("button", name="Boxes", exact=True).click()
    await expect(page.locator("#boxes-plot")).to_be_visible()
    await page.locator("#boxes-plot .bar").first.click()
    await expect(page.locator("tbody tr")).to_have_count(2)
    await page.locator("nav a[href='/']").click()
    await page.locator(".legend .REVIEW").click()
    await page.get_by_text("Next", exact=True).click()
    await expect(page.locator(".pager")).to_contain_text("Page 2")
    await page.get_by_role("link", name="Clear").click()
    await page.get_by_role("searchbox").fill("CMD054")
    await page.get_by_role("button", name="Search", exact=True).click()
    await page.get_by_role("button", name="CMD054").click()
    await expect(page.get_by_role("dialog")).to_contain_text("18.56 MAD")
    await page.keyboard.press("Escape")
    await expect(page.get_by_role("dialog")).to_have_count(0)

    for width in (1440, 1024, 768, 390, 320):
        await page.set_viewport_size({"width": width, "height": 844})
        await page.goto(base_url)
        assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
    await page.locator("#menu").click()
    await page.locator("nav a[href='/products']").click()
    await expect(page.locator("table")).to_contain_text("BOX001")
    await page.get_by_role("link", name="New order").click()
    await page.locator("#account").select_option("C007")
    await page.locator("#resolution").select_option("HISTORY")
    await page.locator("#history_id").select_option("H00700")
    await expect(page.locator("#product-info")).to_contain_text("BOX012")
    await page.locator("#resolution").select_option("EXPLICIT")
    await page.locator("#product_id").select_option("BOX005")
    await page.locator("#quantity").fill("3000")
    await expect(page.locator("#summary")).to_contain_text("3.99 MAD")
    await page.locator("[value=preview]").click()
    await expect(page.locator("#problem")).to_contain_text("deadline")
    await page.get_by_role("button", name="Save draft").click()
    await expect(page.locator("#message")).to_contain_text("revision 1")
    await page.get_by_role("link", name="View drafts").click()
    for value in ("C007", "BOX005", "3000"):
        await expect(page.locator("tbody tr").first).to_contain_text(value)
    await page.locator("tbody tr").first.get_by_role("link").click()
    await expect(page.locator("#account")).to_have_value("C007")
    await expect(page.locator("#quantity")).to_have_value("3000")
    await page.locator("#deadline_type").select_option("BEFORE")
    await page.locator("#deadline").fill("2027-03-20")
    await expect(page.locator("#date-info")).to_contain_text("2027-03-19")
    await page.locator("#max_unit_price").fill("4.35")
    await page.locator("#shipping_included").select_option("yes")
    await page.locator("[value=preview]").click()
    await expect(page.locator("#decision")).to_have_text("Accept", timeout=30000)
    await expect(page.locator("#evidence")).to_contain_text("31.62%")
    await expect(page.locator("#summary")).to_contain_text("4.12 MAD")
    await page.locator("#details").click()
    await expect(page.locator("#report")).to_contain_text("Unsaved preview")
    await expect(page.locator("#report")).to_contain_text("No new production")
    await expect(page.locator("#report")).to_contain_text("TQ0007")
    await page.keyboard.press("Escape")
    await page.locator("#pricing_mode").select_option("MANUAL")
    await page.locator("#proposed_unit_price").fill("4.20")
    await page.locator("[value=evaluate]").click()
    await expect(page.locator("#result-title")).to_have_text("Saved evaluation", timeout=30000)
    await expect(page.locator("#evidence")).to_contain_text("4.20 MAD")
    await expect(page.locator("#revision")).to_have_text("Revision 2")
    await page.locator("#history-link").click()
    await page.wait_for_url(base_url + "/evaluations")
    await expect(page.locator("tbody tr").first).to_contain_text("BOX005")
    await page.locator("[data-evaluation]").first.click()
    await expect(page.locator("#report")).to_contain_text("Revision 2")
    await expect(page.locator("#report")).to_contain_text("4.20 MAD")
    await expect(page.locator("#report")).to_contain_text("Financial breakdown")
    await page.keyboard.press("Escape")
    await page.locator("tbody tr").first.get_by_role("link", name="Scenario").click()
    await page.wait_for_url("**/compare?*scenario=1")
    await expect(page.locator("#qty")).to_have_value("3000")
    await page.locator("#qty").fill("4000")
    await page.locator("#scenario .primary").click()
    await expect(page.locator("#caption")).to_have_text("Versions of one request", timeout=30000)
    await expect(page.locator("#metrics")).to_contain_text("+1,000")
    await page.locator("#swap").click()
    await expect(page.locator("#metrics")).to_contain_text("-1,000")
    await page.locator("#changes").check()
    await expect(page.locator("#metrics")).not_to_contain_text("Same")
    await page.locator("#view-a").click()
    await expect(page.locator("#report")).to_contain_text("4,000")
    await page.keyboard.press("Escape")
    await page.locator("#parent").click()
    await expect(page.locator("#metrics")).to_contain_text("+1,000")
    await page.locator("#b").select_option("CMD007")
    await expect(page.locator("#caption")).to_have_text("Independent orders", timeout=20000)
    await expect(page.locator("#matrix")).to_be_visible()
    buyer_row = page.locator("#metrics tr").filter(has=page.get_by_text("Buyer", exact=True))
    await expect(buyer_row.locator("td").last).to_have_text("Same")
    await page.locator("#changes").check()
    await expect(buyer_row).to_have_count(0)
    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    await page.set_viewport_size({"width": 1440, "height": 980})
    await page.get_by_role("link", name="New order").click()
    await page.locator("#kind").select_option("new")
    await page.locator("#company_name").fill("New buyer browser check")
    await page.locator("#product_id").select_option("BOX005")
    await page.locator("#quantity").fill("3000")
    await page.locator("#deadline_type").select_option("BY")
    await page.locator("#deadline").fill("2027-03-19")
    await page.locator("#max_unit_price").fill("4.35")
    await page.locator("#shipping_included").select_option("yes")
    await page.locator("#destination").fill("Fez")
    await page.locator("[value=preview]").click()
    await expect(page.locator("#decision")).to_have_text("Needs clarification", timeout=30000)
    await page.locator("#details").click()
    await expect(page.locator("#report")).to_contain_text("Questions for the buyer")
    await page.keyboard.press("Escape")
    await expect(page.locator("#evidence")).to_contain_text("Feasible")
    await page.locator("#address").fill("Example warehouse")
    for n in range(1, 7):
        await page.locator(f'[name=day][value="{n}"]').check()
    await page.locator("#opens_at").fill("09:00")
    await page.locator("#closes_at").fill("16:00")
    await page.locator("#unloading_minutes").fill("90")
    await page.locator("#max_pallets_per_drop").fill("32")
    await page.locator("#appointment_required").select_option("yes")
    await page.locator("#notice_hours").fill("24")
    await page.locator("#access").select_option("rules")
    await page.get_by_label("Tail lift required").check()
    await page.locator("#remember").check()
    await page.locator("[value=evaluate]").click()
    await expect(page.locator("#decision")).to_have_text("Review", timeout=30000)
    await expect(page.locator("#questions")).to_contain_text("Commercial approval")
    await page.reload()
    await expect(page.locator("#site-info")).to_contain_text("Example warehouse")
    await page.locator("#copy-site").click()
    await expect(page.locator("#address")).to_have_value("Example warehouse")
    await expect(page.locator("#notice_hours")).to_have_value("24")
    await expect(page.get_by_label("Tail lift required")).to_be_checked()
    await page.locator("#destination").fill("Unverified city")
    await page.locator("[value=preview]").click()
    await expect(page.locator("#decision")).to_have_text("Review", timeout=30000)
    await expect(page.locator("#evidence")).to_contain_text("Feasible")
    await page.locator("#resolution").select_option("CUSTOM")
    await page.locator("#description").fill("Custom print")
    await page.locator("[value=preview]").click()
    await expect(page.locator("#reason")).to_contain_text("Technical review")
    await page.locator("#kind").select_option("existing")
    await page.locator("#account").select_option("C001")
    await expect(page.locator("#destination")).to_have_value("")
    await expect(page.locator("#address")).to_have_value("")
    await expect(page.locator("#history_id option[value=H00700]")).to_have_count(0)
    assert not errors, errors


async def main():
    with workspace_engine().connect() as db, db.begin() as transaction:

        @contextmanager
        def workspace():
            with db.begin_nested():
                yield WorkspaceRepository(db)

        async def isolate(route):
            request = route.request
            if request.url.startswith(
                (
                    URL + "/api/",
                    URL + "/intake?",
                    URL + "/drafts",
                    URL + "/evaluations",
                    URL + "/compare",
                )
            ):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app)) as client:
                    response = await client.request(
                        request.method,
                        request.url,
                        content=request.post_data,
                        headers={"content-type": "application/json"},
                    )
                await route.fulfill(
                    status=response.status_code,
                    body=response.content,
                    content_type=response.headers["content-type"],
                )
            elif (
                request.url == URL + "/orders/CMD007/evaluate"
                or request.method == "GET"
                and request.url.startswith(URL + "/")
            ):
                await route.continue_()
            else:
                await route.abort()

        with (
            patch.object(api, "workspace_transaction", workspace),
            patch.object(web, "workspace_transaction", workspace),
            patch.object(evaluation, "workspace_transaction", workspace),
            patch.object(history, "workspace_transaction", workspace),
        ):
            async with async_playwright() as driver:
                browser = await driver.chromium.launch(channel="msedge", headless=True)
                page = await browser.new_page(service_workers="block")
                await page.route("**/*", isolate)
                try:
                    await check(page)
                finally:
                    await browser.close()
        transaction.rollback()
    print("Browser checks passed. Test drafts, prospect, site and evaluations rolled back.")


if __name__ == "__main__":
    asyncio.run(main())
