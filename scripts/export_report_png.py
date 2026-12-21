"""Capture browser screenshots of a saved Allure Report 2 as A4 portrait PNGs."""
import argparse
import fcntl
import os
import re
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import Error, sync_playwright

from .harness.browser import launch_chromium

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "results"
WIDTH, HEIGHT = 1240, 1754
# Match the integrated browser's narrow layout and keep the exported PNG at A4 size.
REPORT_VIEWPORT = {"width": 930, "height": 1316}
REPORT_SCALE = 1.333
CASE_INDEX_EXTENT = ".pane__title, .node__title"
SUMMARY_VIEWS = (
    ("#categories", ".side-by-side", ".pane__title, .tree__content", "Categories"),
    ("#suites", ".side-by-side__left", CASE_INDEX_EXTENT, "Suites"),
    ("#graph", ".widgets-grid", ".widget", None),
    ("#timeline", ".timeline", "svg", None),
)
FRAME_STYLE = """
html { scroll-behavior: auto !important; }
/* Allure can leave the hover tooltip visible after switching tabs. */
body > .tooltip { visibility: hidden !important; }
html[data-appendix="case-index"] .side-by-side__right,
html[data-appendix="case"] .side-by-side__left,
html[data-appendix="case-index"] .gutter,
html[data-appendix="case"] .gutter { display: none !important; }
html[data-appendix="case-index"] .side-by-side__left,
html[data-appendix="case"] .side-by-side__right {
    width: 100% !important;
    flex: 1 1 100%;
    overflow: visible !important;
    height: auto !important;
}
html[data-appendix="case-index"] .tree__content {
    height: auto !important;
    max-height: none !important;
    overflow: visible !important;
}
.widgets-grid { height: auto !important; overflow: visible !important; }
html[data-appendix="case"] .test-result { padding-bottom: 12px; }
html[data-appendix="case"] .long-line {
    white-space: normal !important;
    overflow-wrap: anywhere;
}
html[data-appendix="case"] .test-result .attachment__text-container {
    max-height: none !important;
    overflow: visible !important;
}
html[data-appendix="case"] .test-result pre {
    white-space: pre-wrap !important;
    overflow-wrap: anywhere;
    line-height: 18px !important;
}
html[data-appendix="case"] .test-result img.attachment__media {
    width: auto !important;
    height: auto !important;
    max-width: 100% !important;
    max-height: none !important;
    object-fit: contain;
}
.appendix-mask {
    position: fixed;
    right: 0;
    z-index: 9999;
    background: white;
    pointer-events: none;
}
.appendix-heading {
    box-sizing: border-box;
    padding: 18px 24px;
    font-size: 16px;
    line-height: 21px;
    border-bottom: 1px solid #e1e1e1;
}
"""
FIT_OVERVIEW = """
() => {
    const grid = document.querySelector('.widgets-grid');
    const emptyTrend = grid.querySelector('.history-trend__chart:has(.widget__noitems)');
    if (!emptyTrend) return;
    const bottom = Math.max(...Array.from(grid.querySelectorAll('.widget'), widget =>
        widget.getBoundingClientRect().bottom));
    const overflow = bottom - window.innerHeight + 16;
    if (overflow > 0) {
        const height = emptyTrend.getBoundingClientRect().height;
        emptyTrend.style.height = Math.max(120, height - overflow) + 'px';
    }
}
"""
EXPAND_CASE_GROUPS = """
() => {
    for (const children of document.querySelectorAll('.side-by-side__left .node__children'))
        children.parentElement.classList.add('node__expanded');
}
"""
FIND_CASES = """
links => links.map(link => ({
    url: link.getAttribute('href'),
    title: link.querySelector('.node__name').textContent.trim(),
    order: parseInt(link.querySelector('.node__order')?.textContent.trim().slice(1), 10),
}))
"""
EXPAND_CASE = """
(test, shared) => {
    for (const title of test.querySelectorAll('.step__title_hasContent')) {
        if (!title.parentElement.classList.contains('step_expanded')) title.click();
    }
    const opened = new Set(shared);
    for (const row of test.querySelectorAll('.attachment-row')) {
        const name = row.querySelector('.attachment-row__name').textContent.trim();
        const download = row.querySelector('[data-download]')?.getAttribute('data-download');
        if (name === 'Complete pytest session log' && download) {
            if (opened.has(download)) continue;
            opened.add(download);
        }
        if (!row.classList.contains('attachment-row_selected')) row.click();
    }
    return [...opened];
}
"""
MEASURE = """
(source, extentSelector) => {
    const rect = source.getBoundingClientRect();
    const extent = extentSelector
        ? [...source.querySelectorAll(extentSelector)].filter(el => el.getBoundingClientRect().height)
        : [];
    const height = extent.length
        ? Math.max(...extent.map(el => el.getBoundingClientRect().bottom - rect.top))
        : rect.height;
    const groups = [...source.querySelectorAll(
        '.widget, .pane__title, .node__title, .step__title, .description p, .description li, pre, iframe'
    )];
    groups.push(...[...source.querySelectorAll('.attachment-row')].map(row => {
        const preview = row.nextElementSibling;
        return preview?.querySelector('pre, iframe') ? row : row.parentElement;
    }));
    const blocks = groups.flatMap(el => {
        const box = el.getBoundingClientRect();
        if (!box.height) return [];
        const line = el.matches('pre') ? parseFloat(getComputedStyle(el).lineHeight) : 0;
        const inset = line ? parseFloat(getComputedStyle(el).paddingTop) : 0;
        return [[box.top - rect.top, box.bottom - rect.top, line, inset]];
    });
    return { top: rect.top, height, blocks };
}
"""
MOVE_VIEWPORT = """
(source, {offset, bottom, heading, headerHeight}) => {
    source.style.transform = `translateY(${headerHeight - offset}px)`;
    for (const mask of document.querySelectorAll('.appendix-mask')) mask.remove();
    const left = document.querySelector('.app__content').getBoundingClientRect().left;
    if (headerHeight) {
        const header = document.createElement('div');
        header.className = 'appendix-mask appendix-heading';
        Object.assign(header.style, {left: left + 'px', top: '0', height: headerHeight + 'px'});
        header.textContent = heading;
        document.body.append(header);
    }
    if (bottom < window.innerHeight) {
        const mask = document.createElement('div');
        mask.className = 'appendix-mask';
        Object.assign(mask.style, {left: left + 'px', top: bottom + 'px', bottom: '0'});
        document.body.append(mask);
    }
}
"""


def wait_for_charts(page, selector):
    page.locator(f"{selector} svg").first.wait_for(state="attached")
    # Allure draws these SVGs through D3 transitions, which are scheduled in JavaScript.
    page.wait_for_function("""
        selector => [...document.querySelectorAll(selector)]
            .every(element => !element.__transition)
    """, arg=f"{selector} svg, {selector} svg *")


def page_end(start, capacity, height, blocks):
    limit = min(start + capacity, height)
    if limit == height:
        return limit
    end = limit
    # Prefer the last gap before a widget, step, or image instead of cutting through it.
    for top, bottom, line, inset in sorted(blocks, reverse=True):
        if not (top + 0.5 < end < bottom - 0.5):
            continue
        if line and bottom - top > capacity:
            boundary = top + inset + ((end - top - inset) // line) * line
        elif bottom - top <= capacity:
            boundary = top
        else:
            continue
        if boundary > start + 2:
            end = min(end, boundary)
    return end


class ScreenshotSequence:
    def __init__(self, page, report, destination):
        self.page = page
        self.report = report.as_uri()
        self.destination = destination
        self.pages = 0

    def open(self, fragment, mode=""):
        self.page.evaluate("""() => {
            document.querySelectorAll('.appendix-mask').forEach(el => el.remove());
            const detail = document.querySelector('.test-result');
            if (detail) detail.dataset.appendixPrevious = '';
        }""")
        self.page.goto(self.report + fragment)
        self.page.locator(".app__content").wait_for()
        self.page.evaluate("(mode) => document.documentElement.dataset.appendix = mode", mode)

    def capture(self, source, *, heading="", extent=None):
        page = source.page
        page.evaluate("() => document.fonts.ready.then(() => null)")
        geometry = source.evaluate(MEASURE, extent)
        top = max(0, geometry["top"])
        height = geometry["height"]
        start = 0
        while start < height:
            header = 66 if start and heading else 0
            end = page_end(start, page.viewport_size["height"] - top - header - 8, height, geometry["blocks"])
            if end <= start:
                raise RuntimeError("The Allure screenshot area is too small to paginate")
            source.evaluate(MOVE_VIEWPORT, {
                "offset": start, "bottom": top + header + end - start,
                "heading": heading, "headerHeight": header,
            })
            page.screenshot(path=self.destination / f"{self.pages:03d}.png",
                            animations="disabled")
            self.pages += 1
            start = end

    def overview(self):
        wait_for_charts(self.page, ".summary-widget__chart")
        self.page.evaluate(FIT_OVERVIEW)
        self.capture(self.page.locator(".widgets-grid"), extent=".widget")

    def open_case_index(self, fragment, title):
        self.open(fragment, "case-index")
        pane = self.page.locator(".side-by-side__left")
        pane.locator(".pane__title").get_by_text(title, exact=True).wait_for()
        order = pane.locator('[data-name="sorter.order"]')
        selected = order.locator(".sorter__name.sorter_enabled")
        if not selected.count():
            order.click()
            selected.wait_for()
        # Allure highlights the down arrow for the #1-to-N order.
        if order.locator(".fa-sort-asc.sorter_enabled").count():
            order.click()
        order.locator(".fa-sort-desc.sorter_enabled").wait_for()
        self.page.evaluate(EXPAND_CASE_GROUPS)
        return pane

    def summary(self):
        for fragment, selector, extent, title in SUMMARY_VIEWS:
            if fragment == "#suites":
                pane = self.open_case_index(fragment, title)
                self.capture(pane, extent=extent)
                continue
            self.open(fragment, fragment.lstrip("#"))
            if title:
                self.page.locator(".pane__title").get_by_text(title, exact=True).wait_for()
            if fragment == "#graph":
                wait_for_charts(self.page, ".widgets-grid")
            if fragment == "#timeline":
                wait_for_charts(self.page, ".timeline")
            self.capture(self.page.locator(selector).first, extent=extent)

    def details(self):
        pane = self.open_case_index("#behaviors", "Behaviors")
        links = pane.locator("a.node__leaf[href^='#behaviors/']").evaluate_all(FIND_CASES)
        cases = {link["url"].rstrip("/").rsplit("/", 1)[-1]: link for link in links}
        self.capture(pane, extent=CASE_INDEX_EXTENT)
        shared = []
        for fallback, case in enumerate(cases.values(), 1):
            order = case["order"] or fallback
            print(f"Capturing #{order} {case['title']}", flush=True)
            self.open(case["url"], "case")
            result = self.page.locator(".test-result:not([data-appendix-previous])")
            result.wait_for()
            shared = result.evaluate(EXPAND_CASE, shared)
            # Allure inserts the native preview asynchronously after each attachment opens.
            self.page.wait_for_function("""
                () => [...document.querySelectorAll('.test-result .attachment-row_selected')]
                      .every(row => row.nextElementSibling?.querySelector('.attachment'))
            """)
            self.page.evaluate("""
                () => Promise.all([...document.querySelectorAll('.test-result img')]
                    .map(image => image.decode())).then(() => null)
            """)
            for frame in self.page.frames[1:]:
                # Allure displays small HTML attachments in an iframe. Fit its body to the page.
                height = frame.locator("body").evaluate(
                    "body => Math.ceil(body.getBoundingClientRect().height) + 32")
                frame.frame_element().evaluate(
                    "(frame, height) => frame.style.height = Math.max(50, height) + 'px'", height)
            self.capture(result, heading=f"#{order}  {case['title']}")
        return len(cases)

    def packages(self):
        self.open("#packages", "case-index")
        pane = self.page.locator(".side-by-side__left")
        pane.locator(".pane__title").get_by_text("Packages", exact=True).wait_for()
        pane.locator(".tree__content > .node > .node__children").evaluate_all("""
            groups => groups.forEach(group => group.parentElement.classList.add('node__expanded'))
        """)
        self.capture(pane, extent=CASE_INDEX_EXTENT)


def publish(staged, output):
    output.mkdir(exist_ok=True)
    for old in output.iterdir():
        if old.is_file() and re.fullmatch(r"\d{3,}\.png", old.name) and not (staged / old.name).exists():
            old.unlink()
    for image in staged.iterdir():
        image.replace(output / image.name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, default=RESULTS / "latest/index.html",
                        help="Saved single-file Allure index.html (default: results/latest/index.html)")
    parser.add_argument("--output", type=Path, default=RESULTS / "report-png",
                        help="Destination for numbered PNGs (default: results/report-png)")
    parser.add_argument("--timezone", default=os.environ.get("TZ") or "Europe/Vilnius",
                        help="Browser display time zone (default: TZ or Europe/Vilnius)")
    args = parser.parse_args()
    report, output = args.report.resolve(), args.output.resolve()
    try:
        if not report.is_file():
            raise FileNotFoundError(f"Allure report not found: {report}")
        if output == report.parent:
            raise ValueError("Choose an output directory separate from the saved report")
        output.parent.mkdir(parents=True, exist_ok=True)
        RESULTS.mkdir(exist_ok=True)
        with (RESULTS / ".journey-reports.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as failure:
                raise RuntimeError("Another report operation is using this checkout. Retry when it finishes.") from failure
            with tempfile.TemporaryDirectory(dir=output.parent, prefix=".report-png-") as directory:
                with sync_playwright() as playwright:
                    browser = launch_chromium(playwright.chromium, headless=True)
                    page = browser.new_page(viewport=REPORT_VIEWPORT, device_scale_factor=REPORT_SCALE,
                                            timezone_id=args.timezone)
                    page.route(re.compile(r"^https?://"), lambda route: route.abort())
                    page.goto(report.as_uri())
                    page.add_style_tag(content=FRAME_STYLE)
                    sequence = ScreenshotSequence(page, report, Path(directory))
                    sequence.overview()
                    sequence.summary()
                    total = sequence.details()
                    sequence.packages()
                    browser.close()
                publish(Path(directory), output)
        print(f"Captured {sequence.pages} PNGs covering {total} test cases in {output}")
        return 0
    except (OSError, RuntimeError, ValueError, Error) as failure:
        print(f"Could not export the Allure appendix. {failure}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
