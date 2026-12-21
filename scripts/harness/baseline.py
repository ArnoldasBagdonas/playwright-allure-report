"""Record a named commissioned bench configuration once, outside pytest."""
import argparse
import hashlib
import fcntl
from contextlib import contextmanager
import json
from pathlib import Path
import re
from shlex import quote

from .bench_profile import read_bench_profile
from .serial_control import active_image_fingerprints


DEFAULT_BENCH_PROFILE = Path(__file__).resolve().parents[2] / ".bench/bench.json"


class BenchBlocked(RuntimeError):
    """The bench cannot safely start or continue a test run."""


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


@contextmanager
def lock_device(profile, config):
    # Existing commissioned benches retain the same device lock and recovery marker.
    old_state = profile.parent / "artifacts" / "state"
    default_state = profile.parent / "state" if profile.parent.name == ".bench" else profile.parent / ".bench"
    state_dir = Path(config.get("state_dir", old_state if old_state.is_dir() else default_state))
    state_dir.mkdir(parents=True, exist_ok=True)
    identity = hashlib.sha256(config["certificate_name"].lower().encode()).hexdigest()[:24]
    with (state_dir / (identity + ".lock")).open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as failure:
            raise BenchBlocked("Bench busy. Wait for the active run to finish, then retry.") from failure
        yield state_dir / (identity + ".recovery.json")


def describe_recovery_operation(record):
    if isinstance(record, dict):
        if record.get("operation"):
            return record["operation"]
        if record.get("name") and "dns_hash" in record:
            return f"DNS test record {record['name']}"
    return "Unknown operation"


def require_recovered_bench(profile, marker):
    if marker.exists():
        try:
            operation = describe_recovery_operation(json.loads(marker.read_text()))
        except (OSError, ValueError):
            operation = "Unavailable (recovery marker could not be read)"
        command = "make recover-bench"
        if profile != DEFAULT_BENCH_PROFILE:
            command += f" EDGE_QA_PROFILE={quote(str(profile))}"
        raise BenchBlocked(
            f"Bench recovery required. Router tests stopped.\n"
            f"Recorded operation: {operation}\n"
            f"Recovery marker: {marker}\n"
            f"In the devcontainer, run {command} to see which check is blocking recovery."
        )


def check_bench(profile):
    profile = profile.resolve()
    if not profile.is_file():
        return
    try:
        config = read_bench_profile(profile)
        with lock_device(profile, config) as marker:
            require_recovered_bench(profile, marker)
    except (OSError, ValueError, KeyError) as problem:
        raise BenchBlocked(f"Cannot check bench profile {profile}. {problem}") from problem


def read_reference(profile, config):
    location = profile.parent / config.get("baseline_file", "bench.baseline.json")
    if not location.is_file():
        raise RuntimeError(f"Commissioned baseline missing: {location}. See README, Expected DUT state.")
    return json.loads(location.read_text())


def main():
    from .router import ManagementApi

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bench", type=Path, required=True)
    parser.add_argument("--firmware-record", type=Path, required=True, help="Previously measured firmware JSON")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--name", required=True, help="Name of this explicitly chosen configuration")
    args = parser.parse_args()
    config = read_bench_profile(args.bench)
    with lock_device(args.bench.resolve(), config) as recovery_marker:
        if recovery_marker.exists():
            raise SystemExit("Recover the interrupted bench operation before commissioning")
        firmware_record = json.loads(args.firmware_record.read_text())["firmware"]
        management = ManagementApi(config)
        identity = management.get("/api/firmware/status")
        settings = management.public_settings()
        if (identity["version"], identity["active_bank"]) != (firmware_record["reported_version"], firmware_record["active_bank"]):
            raise SystemExit("Commissioning image does not match the specified firmware record")
        if management.status()["state"] != "idle" or any(
            record.split(",")[0] == config["dns_name"] for record in settings.get("DNS_RECORDS", "").split(";")
        ):
            raise SystemExit("Commissioning requires idle settings and an unused test DNS name")
        recorded = firmware_record["observed_partition_sha256"]
        measured = active_image_fingerprints(config)
        if set(measured) != {"linux", "rootfs"} or measured != recorded:
            raise SystemExit("Active image readback differs from the selected firmware record")
        manifest = dict(partition_sha256=measured, name=args.name, firmware_version=identity["version"], active_bank=identity["active_bank"],
                        settings_sha256=digest(settings), firmware_record_sha256=hashlib.sha256(
                            args.firmware_record.read_bytes()).hexdigest())
        update_hash = firmware_record.get("update_package_sha256")
        if update_hash is not None:
            if not isinstance(update_hash, str) or not re.fullmatch(r"[a-f0-9]{64}", update_hash):
                raise SystemExit("The firmware record contains an invalid update package SHA-256")
            manifest["update_package_sha256"] = update_hash
        # An existing reference is never refreshed by a test or silently overwritten.
        with args.output.open("x") as output:
            json.dump(manifest, output, indent=2)
            output.write("\n")


if __name__ == "__main__":
    main()
