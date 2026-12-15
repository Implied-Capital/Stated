"""Browser navigation smoke test. Run with Playwright and Chrome installed."""

from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from playwright.sync_api import expect, sync_playwright

from stated.demo import prepare
from stated.ui.server import make_server


def check(page):
    def click(name):
        page.get_by_role("button", name=name, exact=True).click()

    heading = page.locator("h1").first
    crumbs = page.locator("nav > *")
    expect(heading).to_have_text("Your features")
    expect(crumbs).to_have_text(["Features"])
    click("proposed_acquisitions")
    expect(crumbs).to_have_text(["Features", "/", "proposed_acquisitions"])
    click("Review by date")
    page.get_by_placeholder("Company or CIK").fill("sky")
    expect(crumbs).to_have_text(["Features", "/", "proposed_acquisitions"])
    page.get_by_label("As of").select_option("2025-10-28")
    page.locator("td.num button").first.click()
    click("Full history")
    expect(heading).to_have_text("Skyworks Solutions, Inc.")
    page.go_back()
    expect(page.get_by_role("searchbox")).to_have_value("sky")
    expect(page.get_by_label("As of")).to_have_value("2025-10-28")
    expect(page.locator('button[aria-pressed="true"]')).to_have_count(1)
    page.go_forward()
    expect(heading).to_have_text("Skyworks Solutions, Inc.")
    expect(crumbs).to_have_text(["Features", "/", "proposed_acquisitions", "/", "Skyworks Solutions, Inc."])
    click("proposed_acquisitions")
    expect(page.get_by_role("button", name="Full history")).to_be_visible()
    expect(page.get_by_role("searchbox")).to_have_value("sky")
    page.go_back()
    expect(page.get_by_role("button", name="Review by date")).to_be_visible()
    page.go_back()
    expect(heading).to_have_text("Your features")

    # Go back before the detail response arrives. It cannot replace the restored list.
    pending = []
    page.route("**/api/features/*", lambda route: pending.append(route), times=1)
    with page.expect_request("**/api/features/*"):
        click("customer_concentration")
    with page.expect_response("**/api/features"):
        page.go_back()
    with page.expect_event("requestfinished", predicate=lambda request: request.url == pending[0].request.url):
        pending[0].continue_()
    page.wait_for_load_state("networkidle")
    expect(heading).to_have_text("Your features")
    expect(crumbs).to_have_text(["Features"])

    # Reload and Back can encounter entries created before the viewer was features-only.
    page.evaluate("""() => {
        history.replaceState({route: {view: "map"}}, "");
        history.pushState({route: {view: "ask"}}, "");
    }""")
    page.reload()
    expect(heading).to_have_text("Your features")
    expect(crumbs).to_have_text(["Features"])
    with page.expect_response("**/api/features"):
        page.go_back()
    expect(heading).to_have_text("Your features")
    with page.expect_response("**/api/features"):
        page.go_forward()
    expect(crumbs).to_have_text(["Features"])


if __name__ == "__main__":
    with TemporaryDirectory() as directory, make_server(prepare(Path(directory))) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(channel="chrome")
                tab = browser.new_page()
                tab.set_default_timeout(6000)
                tab.goto(f"http://127.0.0.1:{server.server_port}")
                check(tab)
                browser.close()
        finally:
            server.shutdown()
