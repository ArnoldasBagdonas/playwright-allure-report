"""Approved firmware packages and restoration of the commissioned bank."""
from dataclasses import dataclass
import hashlib
import http.client
import json
import logging
from pathlib import Path
import re
import time

from .bench import attach_observation
from .serial_control import active_image_fingerprints


LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class FirmwareRelease:
    package: Path
    version: str
    uid: str
    sha256: str
    size: int
    expected_linux_release: str | None = None

    @classmethod
    def load(cls, directory):
        manifest = json.loads((directory / "build-manifest.json").read_text())
        update = manifest.get("firmware_update", {})
        if (update.get("enabled") is not True or update.get("format") != 1
                or update.get("file") != "firmware-update.bin"):
            raise ValueError(f"{directory.name} requires a Buildroot A/B update manifest")
        if (not re.fullmatch(r"[a-f0-9]{12}", update["uid"])
                or not re.fullmatch(r"[a-f0-9]{64}", update["sha256"])
                or not update["version"]):
            raise ValueError(f"{directory.name} contains invalid firmware release metadata")
        release = cls(directory / update["file"], update["version"], update["uid"],
                      update["sha256"], update["size"], manifest.get("expected_linux_release"))
        release.verify()
        return release

    def verify(self):
        with self.package.open("rb") as image:
            checksum = hashlib.file_digest(image, "sha256").hexdigest()
        if self.size <= 0 or self.package.stat().st_size != self.size or checksum != self.sha256:
            raise ValueError(f"{self.package.parent.name} firmware package differs from its manifest")


def verify_expected_firmware(router):
    reference = router.reference
    actual = router.management.get("/api/firmware/status")
    if (actual.get("state"), actual.get("active_bank"), actual.get("version")) != (
            "idle", reference["active_bank"], reference["firmware_version"]):
        raise RuntimeError("The commissioned firmware bank and version could not be restored")
    if active_image_fingerprints(router.config) != reference["partition_sha256"]:
        raise RuntimeError("The commissioned firmware partition hashes could not be restored")
    attach_observation("Restored firmware", {
        "bank": actual["active_bank"], "version": actual["version"],
        "partition_sha256": reference["partition_sha256"],
    })


class FirmwareLoginRejected(RuntimeError):
    """The running release did not accept the registered bench credentials."""


class FirmwareUpdate:
    def __init__(self, router, starting, target):
        self.router, self.starting, self.target = router, starting, target
        self.confirmation_requested = False
        self.starting_bank = router.reference["active_bank"]
        if self.starting_bank not in {"A", "B"}:
            raise ValueError("The commissioned device must have A/B firmware banks")
        self.target_bank = "B" if self.starting_bank == "A" else "A"

    def check_device(self):
        self.router.web_ui.diagnostics.open()
        uid = self.router.web_ui.diagnostics.read_device_id().strip().replace(":", "").lower()
        if uid != self.starting.uid:
            raise RuntimeError("The update packages are provisioned for a different DUT")

    def wait(self, states, *, bank=None, version=None, timeout=180, watching_upload=False, recovering=False):
        deadline = time.monotonic() + timeout
        progress_at = next_progress_log = time.monotonic()
        uploaded = -1
        last = {}
        while time.monotonic() < deadline:
            try:
                response = self.router.management.read_response("/api/firmware/status")
            except (OSError, http.client.HTTPException):
                pass  # The HTTPS service can be unavailable during reboot.
            else:
                if response["http_status"] in {401, 403} and not recovering:
                    raise FirmwareLoginRejected("The running firmware rejected the registered bench login")
                if response["http_status"] == 200:
                    last = response["body"]
                    state = last.get("state")
                    if (state in states and (bank is None or last.get("active_bank") == bank)
                            and (version is None or last.get("version") == version)):
                        return last
                    if watching_upload and state == "idle":
                        raise RuntimeError("The firmware upload ended before the target bank entered a trial. Check the router's upload notice.")
                    if watching_upload and state == "uploading":
                        now = time.monotonic()
                        current = last.get("uploaded", 0)
                        if current > uploaded:
                            uploaded, progress_at = current, now
                        elif now - progress_at > 90:
                            raise TimeoutError(f"Firmware upload stopped progressing at {max(uploaded, 0):,} bytes")
                        if now >= next_progress_log:
                            LOG.info("Firmware upload: %s of %s bytes", f"{current:,}", f"{last.get('total', 0):,}")
                            next_progress_log = now + 60
            time.sleep(5 if watching_upload else 2)
        raise TimeoutError(f"Firmware did not reach {', '.join(states)} on bank {bank or 'A/B'} "
                           f"(last state: {last.get('state', 'unavailable')})")

    def select(self, release):
        release.verify()
        self.router.web_ui.administration.open()
        self.router.web_ui.administration.select_firmware_package(release.package)

    def start_upload(self):
        self.router.web_ui.administration.start_firmware_upload()

    def join_trial(self, release, bank):
        status = self.wait(("trial",), bank=bank, version=release.version, timeout=1800, watching_upload=True)
        self.router.web_ui.sign_in()
        self.router.web_ui.administration.open()
        return status

    def decide_trial(self, decision):
        if decision == "confirm":
            self.confirmation_requested = True
        self.router.web_ui.administration.decide_firmware_trial(decision)
        if decision == "confirm":
            bank, release = self.target_bank, self.target
        else:
            bank, release = self.starting_bank, self.starting
        status = self.wait(("idle",), bank=bank, version=release.version)
        self.router.web_ui.sign_in()
        return status

    def restore(self):
        ui = self.router.web_ui
        # End any browser-owned upload. The device expires incomplete uploads
        # and reports rebooting while activating a completed one.
        ui.close()
        try:
            current = self.wait(("idle", "trial"))
        except FirmwareLoginRejected:
            if self.confirmation_requested:
                raise
            # The bootloader restores the previous bank after a reset of an unconfirmed trial.
            LOG.info("The new release rejected the bench login. Resetting the unconfirmed firmware trial.")
            self.router.reboot()
            self.wait(("idle",), bank=self.starting_bank, version=self.starting.version, recovering=True)
            verify_expected_firmware(self.router)
            return
        starting = ("idle", self.starting_bank, self.starting.version)
        target = (self.target_bank, self.target.version)
        if (current["active_bank"], current["version"]) == target:
            ui.sign_in()
            # A trial can expire while the browser is reconnecting.
            current = self.wait(("idle", "trial"))
        identity = (current["state"], current["active_bank"], current["version"])
        if identity == ("trial", *target):
            ui.administration.decide_firmware_trial("revert")
        elif identity == ("idle", *target):
            self.select(self.starting)
            self.start_upload()
            self.join_trial(self.starting, self.starting_bank)
            ui.administration.decide_firmware_trial("confirm")
        elif identity != starting:
            raise RuntimeError("Unexpected firmware during teardown. Inspect the recovery marker.")
        self.wait(("idle",), bank=self.starting_bank, version=self.starting.version)
        verify_expected_firmware(self.router)
