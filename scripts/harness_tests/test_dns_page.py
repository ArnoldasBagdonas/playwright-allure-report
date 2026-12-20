"""Exercise the same DNS page object used by fixture preparation and operator journeys."""
from playwright.sync_api import sync_playwright

from scripts.harness.browser import launch_chromium
from scripts.harness.webui import RouterWebUi


def test_dns_editor_can_add_change_and_remove_a_record_independently_of_the_published_table(request):
    with sync_playwright() as playwright:
        browser = launch_chromium(playwright.chromium, headless=True,
                                  executable_path=request.config.getoption("--chromium-executable"))
        ui = RouterWebUi(lambda: browser, None, "https://router.test")
        with browser.new_context() as context:
            ui.page = context.new_page()
            ui.page.set_content("""
                <div id="edit-DNS_RECORDS"><button id="add">Add entry</button></div>
                <template><div class="entry-row"><input><input><button>Remove</button></div></template>
                <table id="dns-table"><tr><td>service.test</td><td>192.0.2.1</td></tr></table>
                <script>
                const editor = document.querySelector('#edit-DNS_RECORDS');
                document.querySelector('#add').onclick = () => {
                    const row = document.querySelector('template').content.firstElementChild.cloneNode(true);
                    row.querySelector('button').onclick = () => row.remove();
                    editor.appendChild(row);
                };
                </script>
            """)
            ui.editor = ui.page.locator("#edit-DNS_RECORDS")
            assert ui.dns.read_edited_address("service.test") is None

            ui.dns.edit_record("service.test", "192.0.2.1")
            assert ui.dns.read_edited_address("service.test") == "192.0.2.1"
            ui.dns.set_record_address("service.test", "192.0.2.2")
            assert ui.dns.read_edited_address("service.test") == "192.0.2.2"
            assert ui.dns.read_published_address("service.test") == "192.0.2.1"
            ui.dns.edit_record("service.test", None)
            assert ui.dns.read_edited_address("service.test") is None
            assert ui.dns.read_published_address("service.test") == "192.0.2.1"
        browser.close()
