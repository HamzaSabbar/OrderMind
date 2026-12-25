"""Run committed HTTP browser workflows and verify them in a second process."""

import asyncio
import subprocess
import sys
from decimal import Decimal
from unittest.mock import patch
from uuid import UUID

import uvicorn
from playwright.async_api import async_playwright, expect
from sqlalchemy import text

from app.main import app
from app.workspace.database import workspace_engine, workspace_transaction
from scripts.check_browser import check
from scripts.check_workspace import disposable_workspace
from scripts.workspace import ROOT, migrate


def verify_saved(database):
    """Read through a fresh connection after the test web server has shut down."""
    prefix = "om_workspace_check_"
    if (
        not database.startswith(prefix)
        or UUID(database[len(prefix) :]).hex != database[len(prefix) :]
    ):
        raise ValueError("Expected a temporary workspace")
    with workspace_transaction(database=database) as repo:
        assert repo.db.scalar(text("SELECT current_database()")) == database
        drafts = repo.list_drafts()
        assert len(drafts) == 2
        (registered,) = [d for d in drafts if d.customer_id == "C007"]
        (prospect,) = [d for d in drafts if d.prospect_id]
        assert registered.payload["quantity"] == 3000 and registered.revision == 2
        assert repo.get_site(prospect.site_id).prospect_id == prospect.prospect_id
        (first,) = repo.list_evaluations(prospect.id)
        assert first.result["recommendation"] == "REVIEW"
        assert "Commercial approval for first order" in first.result["required_approvals"]
        latest = repo.list_evaluations(registered.id)
        assert len(latest) == 2 and len(repo.list_evaluations()) == 3
        (child,) = [e for e in latest if repo.scenario_for(e.id)]
        link = repo.scenario_for(child.id)
        parent = repo.get_evaluation(link.parent_evaluation_id)
        assert parent in latest and parent != child
        assert link.changes["payload"]["before"]["quantity"] == 3000
        assert link.changes["payload"]["after"]["quantity"] == 4000
        for record, quantity in ((parent, 3000), (child, 4000)):
            result = record.result
            version = repo.get_version(record.version_id)
            assert (
                version.input_snapshot.draft.payload["quantity"] == quantity == result["quantity"]
            )
            assert version.resolved_inputs["inventory"]["finished_stock_used"] == quantity
            revenue = Decimal("4.20") * quantity
            assert Decimal(result["revenue_mad"]) == revenue
            contribution = revenue - Decimal(result["variable_cost_mad"])
            assert abs(Decimal(result["contribution_margin_mad"]) - contribution) <= Decimal(".01")
            assert abs(Decimal(result["margin_ratio"]) - 100 * contribution / revenue) <= Decimal(
                ".01"
            )
    print(
        "Verified committed drafts, site, approval, versions, scenario and finances after restart."
    )


async def exercise(database):
    engine = workspace_engine(database)
    with engine.connect() as db:
        assert db.scalar(text("SELECT current_database()")) == database
    try:
        with patch("app.workspace.database.workspace_engine", return_value=engine):
            server = uvicorn.Server(
                uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning", access_log=False)
            )
            task = asyncio.create_task(server.serve())
            try:
                async with asyncio.timeout(30):
                    while not server.started:
                        if task.done():
                            await task
                            raise RuntimeError("Temporary server failed")
                        await asyncio.sleep(0.05)
                port = server.servers[0].sockets[0].getsockname()[1]
                url = f"http://127.0.0.1:{port}"
                async with async_playwright() as driver:
                    browser = await driver.chromium.launch(channel="msedge", headless=True)
                    try:
                        page = await browser.new_page(service_workers="block")
                        await check(page, url)
                        # Reopen committed results from a fresh browser context.
                        fresh = await browser.new_page()
                        await fresh.goto(url + "/evaluations")
                        await expect(fresh.locator("[data-evaluation]")).to_have_count(3)
                        await fresh.locator("[data-evaluation]").first.click()
                        await expect(fresh.locator("#report")).to_contain_text(
                            "Commercial approval"
                        )
                    finally:
                        await browser.close()
            finally:
                server.should_exit = True
                await task
    finally:
        engine.dispose()


def main():
    with disposable_workspace() as (name, revision):
        asyncio.run(exercise(name))
        assert migrate(name) == revision
        subprocess.run([sys.executable, "-m", "scripts.check_release", name], cwd=ROOT, check=True)
    print("Passed isolated browser release check. Temporary database removed.")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Acceptance checks require assertions enabled")
    if len(sys.argv) == 1:
        main()
    else:
        verify_saved(sys.argv[1])
