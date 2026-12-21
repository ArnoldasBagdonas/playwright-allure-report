"""Verify the commissioned bench state and archive its recovery marker."""
import argparse
from datetime import datetime, timezone
import http.client
import json
import os
from pathlib import Path

from .baseline import describe_recovery_operation, digest, lock_device, read_reference
from .bench_profile import read_bench_profile
from .router import ManagementApi
from .serial_control import active_image_fingerprints


def describe_settings_difference(settings, saved, reference, management_ip):
    name = saved.get("name")
    if not name or "dns_hash" not in saved:
        return "Saved router settings differ from the commissioned reference. Inspect the settings changed by the recorded operation."

    records = settings.get("DNS_RECORDS", "").split(";")
    other_records = ";".join(record for record in records if record.partition(",")[0] != name)
    neutral = dict(settings)
    if "DNS_RECORDS" in neutral:
        neutral["DNS_RECORDS"] = other_records
    if digest(neutral) == reference["settings_sha256"]:
        return (
            f"Temporary DNS record {name} is still present on the DUT.\n"
            f"1. Sign in to the EDGE Router UI at https://{management_ip}/.\n"
            "2. In DNS, select Remove next to that test record, then select Save and reboot.\n"
            "3. Sign in again and select Keep these settings before the confirmation period ends.\n"
            "4. Retry the recovery command."
        )

    changed = []
    if digest(other_records) != saved["dns_hash"]:
        changed.append(f"DNS records other than {name}")
    if digest({key: value for key, value in settings.items() if key != "DNS_RECORDS"}) != saved.get("other"):
        changed.append("settings outside the DNS record list")
    return "Saved router settings differ from the commissioned reference. Check " + (
        " and ".join(changed) if changed else "the DNS page and the recorded operation"
    ) + "."


def read_over_management(management, description, read):
    try:
        return read()
    except (OSError, http.client.HTTPException) as problem:
        raise RuntimeError(
            f"Could not read {description} over HTTPS at {management.ip}. "
            f"Check the management link and retry after any reboot. ({problem})"
        ) from problem


def verify_idle_settings(management, config, reference, saved):
    status = read_over_management(management, "router settings status", management.status)
    state = status.get("state", "unknown")
    if state == "awaiting_confirmation":
        remaining = status.get("confirm_remaining")
        countdown = f" ({remaining}s remaining when checked)" if isinstance(remaining, int) and remaining > 0 else ""
        raise RuntimeError(
            f"An unconfirmed router settings trial is active{countdown}. "
            "Check the confirmation banner on the router Overview. "
            "Wait for automatic rollback, then run make recover-bench again."
        )
    if state != "idle":
        raise RuntimeError(
            f"Router settings are {state!r}. Check the router Overview and wait for idle settings."
        )

    link = config["management_link"]
    address = status.get(link, {}).get("address") or "no address"
    if address != management.ip:
        raise RuntimeError(
            f"Management link {link!r} reports {address}. The bench expects {management.ip}. "
            "Check the link on the router Overview."
        )

    settings = read_over_management(management, "router settings", management.public_settings)
    if digest(settings) != reference["settings_sha256"]:
        raise RuntimeError(describe_settings_difference(settings, saved, reference, management.ip))

    firmware = read_over_management(management, "firmware status", lambda: management.get("/api/firmware/status"))
    if firmware.get("state") != "idle":
        state = firmware.get("state", "unknown")
        raise RuntimeError(
            f"Firmware is {state!r}. Check firmware status on the router Administration page."
        )
    if firmware.get("active_bank") != reference["active_bank"]:
        raise RuntimeError(f"Active firmware bank is {firmware.get('active_bank')}; expected {reference['active_bank']}.")
    if firmware.get("version") != reference["firmware_version"]:
        raise RuntimeError(f"Firmware version is {firmware.get('version')}; expected {reference['firmware_version']}.")


def recover(profile):
    profile = profile.resolve()
    config = read_bench_profile(profile)
    with lock_device(profile, config) as marker:
        if not marker.exists():
            return None
        reference = read_reference(profile, config)
        saved = json.loads(marker.read_text())
        try:
            if saved.get("before") != reference["settings_sha256"]:
                raise RuntimeError("The recovery marker refers to a different commissioned state.")
            management = ManagementApi(config)
            if "ip" in saved and (saved["ip"], saved.get("name")) != (management.ip, config["dns_name"]):
                raise RuntimeError("The saved DNS recovery marker refers to a different bench.")
            verify_idle_settings(management, config, reference, saved)
            expected = reference["partition_sha256"]
            if set(expected) != {"linux", "rootfs"}:
                raise RuntimeError("The commissioned reference must identify both kernel and root filesystem hashes.")
            measured = active_image_fingerprints(config)
            mismatches = [partition for partition in expected if measured.get(partition) != expected[partition]]
            if mismatches or measured.keys() != expected.keys():
                partitions = ", ".join(sorted(set(mismatches) | (measured.keys() - expected.keys())))
                raise RuntimeError(f"USB partition hashes differ from the commissioned state. Check {partitions}.")
            verify_idle_settings(management, config, reference, saved)
        except (OSError, ValueError, KeyError, RuntimeError, http.client.HTTPException) as failure:
            raise RuntimeError(
                f"{failure}\nRecorded operation: {describe_recovery_operation(saved)}"
                f"\nRecovery marker retained: {marker}"
            ) from failure
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        archive = marker.with_name(f"{marker.name.removesuffix('.recovery.json')}.recovered-{timestamp}.json")
        if archive.exists():
            raise FileExistsError(archive)
        marker.rename(archive)
        return archive


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bench", type=Path, default=Path(os.getenv("EDGE_QA_PROFILE", ".bench/bench.json")))
    args = parser.parse_args()
    try:
        archived = recover(args.bench)
    except (OSError, ValueError, KeyError, RuntimeError, http.client.HTTPException) as failure:
        parser.exit(1, f"Bench recovery blocked.\n{failure}\n")
    if archived is None:
        print("No recovery marker is pending.")
    else:
        print(f"Bench verified. Recovery marker archived at {archived}")


if __name__ == "__main__":
    main()
