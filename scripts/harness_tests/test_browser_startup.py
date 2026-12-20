from unittest.mock import Mock

from playwright.sync_api import Error
import pytest

from scripts.harness.browser import launch_chromium


def test_process_crash_can_recover_before_the_first_page_opens():
    browser = object()
    chromium = Mock()
    chromium.launch.side_effect = [Error("Received signal 11"), browser]

    result = launch_chromium(chromium, headless=True)

    assert result is browser
    assert chromium.launch.call_count == 2
    assert chromium.launch.call_args.kwargs["headless"] is True


def test_invalid_browser_configuration_is_visible_on_the_first_attempt():
    chromium = Mock()
    chromium.launch.side_effect = Error("Executable does not exist")

    with pytest.raises(Error, match="Executable does not exist"):
        launch_chromium(chromium)

    assert chromium.launch.call_count == 1
