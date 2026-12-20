
from scripts.harness.router import StatusObserver


def test_reboot_for_explicit_revert_can_be_distinguished_from_natural_expiry():
    # Arrange three observed idle replies, including an old boot and natural expiry.
    observer = StatusObserver(None, None)
    observer.samples = [
        dict(state="idle", when=115, boot=40, boot_high=41),
        dict(state="idle", when=140, boot=124, boot_high=125),
        dict(state="idle", when=175, boot=159, boot_high=160),
    ]
    trial_deadline = 160

    # Act. Select replies after the click and require a subsequent boot.
    explicit = observer.wait("idle", since=110, after_boot=40)
    natural = observer.wait("idle", since=145, after_boot=124)

    # Assert. Only the earlier boot can establish an explicit revert before expiry.
    assert explicit["when"] == 140
    assert explicit["boot_high"] < trial_deadline
    assert natural["when"] == 175
    assert natural["boot_high"] >= trial_deadline
