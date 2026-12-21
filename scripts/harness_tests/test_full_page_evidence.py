from types import SimpleNamespace

from PIL import Image
from playwright.sync_api import sync_playwright

from scripts.export_report_png import HEIGHT, WIDTH, ScreenshotSequence
from scripts.harness.browser import launch_chromium
from scripts.harness.bench import RunEvidence
from scripts.harness.capture import BrowserEvidence


def open_dns_page(browser):
    context = browser.new_context(viewport={"width": 600, "height": 400}, device_scale_factor=1)
    page = context.new_page()
    page.set_content("""<style>*{box-sizing:border-box}body{margin:0}.sidebar{background:#273444;height:80px}
      main{min-height:540px}h1{margin-top:0}td{padding:10px}</style>
      <aside class="sidebar"><span id="device-name">example-device</span></aside>
      <main id="view-dns"><h1>DNS</h1><table><tbody id="dns-table"><tr><td>private.test</td>
      <td>192.0.2.1</td></tr></tbody></table><input value="192.0.2.1"></main>""")
    return SimpleNamespace(context=context, editor=page.locator("#view-dns"), page=page)


def test_full_page_detects_a_sidebar_regression_outside_the_dns_controls(tmp_path, request):
    # Arrange a reference from one browser context, then open the same UI in a fresh context.
    with sync_playwright() as playwright:
        browser = launch_chromium(playwright.chromium, executable_path=request.config.getoption("--chromium-executable"))
        first_ui = open_dns_page(browser)
        reference_run = tmp_path / "previous"
        reference_run.mkdir()
        reference_capture = BrowserEvidence(RunEvidence(reference_run / "events.jsonl", "browser"), first_ui, "qa.test")
        reference = reference_capture.capture_page("DNS screen", {})
        assert reference.actual.is_file()
        assert reference.candidate.is_file()
        first_ui.context.close()

        current_ui = open_dns_page(browser)
        current_run = tmp_path / "current"
        current_run.mkdir()
        capture = BrowserEvidence(RunEvidence(current_run / "events.jsonl", "browser"), current_ui,
                                  "qa.test", reference.candidate.parent)

        # Act and assert. An unchanged page must match, including the content below the fold.
        unchanged = capture.capture_page("DNS screen", {})
        assert unchanged.actual_size == (600, 620)
        assert unchanged.reference_size == unchanged.actual_size
        assert unchanged.changed_pixels == 0
        assert unchanged.difference is None

        # The shared copy masks private values while the original preserves the UI pixels.
        masked = next((current_run / "screenshots").glob("*-masked-page.png"))
        with Image.open(masked) as image:
            assert image.getpixel((1, 1)) == (100, 116, 139)
        with Image.open(unchanged.actual) as image:
            assert image.getpixel((1, 1)) != (100, 116, 139)

        # Change only the navigation background. The DNS table and controls still agree.
        current_ui.page.add_style_tag(content=".sidebar{background:#ffe000}")
        changed = capture.capture_page("DNS screen", {})
        assert changed.actual_size == changed.reference_size
        assert changed.changed_pixels > 10000
        assert changed.difference.is_file()
        with Image.open(changed.difference) as difference:
            assert difference.getpixel((599, 70)) == (255, 0, 100)
        browser.close()


def test_appendix_captures_cards_without_trailing_blank_pages(tmp_path, request):
    with sync_playwright() as playwright:
        browser = launch_chromium(playwright.chromium, headless=True,
                                  executable_path=request.config.getoption("--chromium-executable"))
        page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT})
        page.set_content("""<style>
            body { margin: 0; overflow: hidden; }
            .app__content { margin-left: 180px; }
            .widgets-grid { min-height: 4000px; }
            .widget { height: 1000px; }
        </style>
        <main class="app__content"><div class="widgets-grid">
            <section class="widget" style="background: red"></section>
            <section class="widget" style="background: blue"></section>
        </div></main>""")
        page.add_style_tag(content=".appendix-mask { position: fixed; right: 0; background: white; }")
        appendix = ScreenshotSequence(page, tmp_path / "index.html", tmp_path)

        appendix.capture(page.locator(".widgets-grid"), extent=".widget")
        browser.close()

    assert sorted(p.name for p in tmp_path.glob("*.png")) == ["000.png", "001.png"]
    with Image.open(tmp_path / "000.png") as first, Image.open(tmp_path / "001.png") as second:
        assert first.size == second.size == (WIDTH, HEIGHT)
        assert first.getpixel((200, 200)) == (255, 0, 0)
        assert first.getpixel((200, 1100)) == (255, 255, 255)
        assert second.getpixel((200, 200)) == (0, 0, 255)
