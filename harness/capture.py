"""Store full-page evidence, visual comparisons."""
import hashlib
import json
import re
import shutil

import allure
from .visual import VisualObservation, compare_images, write_comparison_image

from playwright.sync_api import Error as BrowserError


class BrowserEvidence:
    def __init__(self, evidence, ui, dns_name, reference_dir=None):
        self.evidence = evidence
        self.ui = ui
        self.dns_name = dns_name
        self.reference_dir = reference_dir.resolve() if reference_dir is not None else None
        self.reference_run = None
        if self.reference_dir is not None:
            metadata = self.reference_dir.parent / "run.json"
            if metadata.is_file():
                run = json.loads(metadata.read_text())
                self.reference_run = run.get("started_utc")
        self.page_sequence = 0

    @allure.step("{label}")
    def checkpoint(self, label, *, controls=None, nodeid=None):
        attribution = {"nodeid": nodeid} if nodeid else {}
        return self.capture_page(label, attribution)

    def capture_page(self, label, attribution):
        if self.ui.context is None or self.ui.editor is None:
            self.unavailable(label, "Full page", "Authenticated page unavailable", attribution)
            return VisualObservation()
        run = self.evidence.path.parent
        case = (attribution.get("nodeid") or self.evidence.nodeid or self.evidence.case).split("::")[-1]
        name = re.sub(r"[^a-z0-9_-]+", "-", f"{case}-{label}".lower()).strip("-")
        self.page_sequence += 1
        image_name = f"{self.page_sequence:04d}-{name}"
        actual = run / "screenshots" / (image_name + "-page.png")
        candidate = run / "visual-candidates" / (name + ".png")
        if candidate.exists():
            candidate = candidate.with_name(image_name + ".png")
        actual.parent.mkdir(exist_ok=True)
        candidate.parent.mkdir(exist_ok=True)
        try:
            page = self.ui.page
            if "failure" not in label.lower():
                page.mouse.move(0, 0)
                page.locator("#toast").wait_for(state="hidden", timeout=12000)
                page.locator('#refresh-button[aria-busy="true"]').wait_for(state="hidden", timeout=20000)
            page.evaluate("document.fonts.ready.then(() => true)")
            page.screenshot(path=actual, full_page=True, animations="disabled", caret="hide", timeout=10000)
            self.attach_image(actual, label, "Full page", attribution)
            if page.locator("#view-dns").is_visible() and "failure" not in label.lower():
                # This second image is for the portfolio. It retains the page geometry,
                # while covering private hostnames, addresses, text fields and notifications.
                private_values = page.locator(
                    "#device-name:visible, #dns-table tr td:nth-child(-n+2):visible, "
                    "#view-dns input:not([type=checkbox]):visible, #view-dns textarea:visible, #toast:visible"
                )
                public_page = actual.with_name(image_name + "-masked-page.png")
                page.screenshot(path=public_page, full_page=True, animations="disabled", caret="hide",
                                mask=[private_values], mask_color="#64748b", timeout=10000)
                self.attach_image(public_page, label, "Full page (private values masked)", attribution)
            # Dynamic content stays visible in the original. Only these rectangles are
            # neutralized for comparison. Page coordinates include the document scroll.
            masks = ["#last-sync", "#refresh-glyph", "#notice-detail"]
            rectangles = page.locator(",".join(masks)).evaluate_all("""elements => elements
                .filter(el => el.getClientRects().length).map(el => {
                  const r = el.getBoundingClientRect();
                  return [Math.floor(r.left+scrollX), Math.floor(r.top+scrollY),
                          Math.ceil(r.right+scrollX), Math.ceil(r.bottom+scrollY)];
                }).filter(r => r[2]>r[0] && r[3]>r[1])""")
            write_comparison_image(actual, candidate, rectangles)
            observation = VisualObservation(actual=actual, candidate=candidate)
            if self.reference_dir is not None:
                reference = self.reference_dir / (name + ".png")
                observation = compare_images(candidate, reference, actual.with_name(image_name + "-diff.png"))
                observation.actual = actual
                if reference.is_file():
                    reference_copy = actual.with_name(image_name + "-reference.png")
                    shutil.copyfile(reference, reference_copy)
                    self.attach_image(reference_copy, label, "Reference", attribution)
                    if observation.difference is not None:
                        self.attach_image(observation.difference, label, "Pixel difference", attribution)
            comparison = dict(masks=masks, rectangles=rectangles, reference_requested=self.reference_dir is not None,
                              reference_run=self.reference_run, reference_size=observation.reference_size,
                              changed_pixels=observation.changed_pixels)
            self.evidence.log("visual_comparison", label=label, **comparison, **attribution)
            allure.attach(json.dumps(comparison, indent=2), name="Pixel comparison",
                          attachment_type=allure.attachment_type.JSON)
            return observation
        except (BrowserError, OSError) as error:
            self.unavailable(label, "Full page", type(error).__name__, attribution)
            return VisualObservation()

    def attach_image(self, path, label, component, attribution):
        self.evidence.log("screenshot", label=label, component=component,
                          path="screenshots/" + path.name, sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                          **attribution)
        allure.attach.file(str(path), name=f"{label} · {component}", attachment_type=allure.attachment_type.PNG)

    def unavailable(self, label, component, reason, attribution):
        self.evidence.log("screenshot_unavailable", label=label, component=component, reason=reason, **attribution)
