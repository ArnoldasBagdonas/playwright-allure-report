"""Independent USB reset, directly or through a single-device Linux container."""
import argparse
import os
import json
import re
import termios
import subprocess
import time
from pathlib import Path

import serial


class Console(serial.Serial):
    def _update_dtr_state(self):
        # Deassert RTS first. Deasserting DTR first can reset a native USB target.
        if not self._dtr_state and not self._rts_state:
            self._update_rts_state()
        super()._update_dtr_state()


def reset(port):
    connection = Console(port=None, baudrate=115200, timeout=0.1, exclusive=True)
    connection.dtr = False
    connection.rts = False
    connection.port = port
    with connection:
        connection.rts = True
        time.sleep(0.1)
        connection.rts = False


def read_partition_fingerprints(port):
    """Read active Linux image partitions through the bench's serial console."""
    connection = Console(port=None, baudrate=115200, timeout=0.25, write_timeout=2, exclusive=True)
    connection.rts = connection.dtr = False
    connection.port = port
    with connection:
        attributes = termios.tcgetattr(connection.fileno())
        attributes[2] &= ~termios.HUPCL
        termios.tcsetattr(connection.fileno(), termios.TCSANOW, attributes)
        prompt = b""
        logged_in = False
        next_enter = 0
        deadline = time.monotonic() + 35
        while time.monotonic() < deadline:
            if time.monotonic() >= next_enter:
                connection.write(b"\r\n")
                next_enter = time.monotonic() + 4
            prompt += connection.read(4096).replace(b"\r", b"")
            if re.search(rb"(?:^|\n)[^\n]*#\s*$", prompt):
                break
            if b"login:" in prompt:
                connection.write(b"root\n")
                prompt = b""
                logged_in = True
        else:
            raise TimeoutError("Serial diagnostic shell unavailable")
        try:
            # Hash only the active read-only kernel and root filesystem. Print no configuration.
            connection.write(b'for p in /sys/class/mtd/mtd*; do n=$(cat "$p/name"); '
                             b'case "$n" in linux|rootfs) d=/dev/$(basename "$p"); '
                             b'echo QA_PART "$n" $(sha256sum "$d" | cut -d" " -f1);; esac; done\n'
                             b'echo QA_PARTS_DONE\n')
            transcript = b""
            deadline = time.monotonic() + 100
            while time.monotonic() < deadline:
                transcript += connection.read(4096).replace(b"\r", b"")
                if re.search(rb"^QA_PARTS_DONE$", transcript, re.M):
                    return dict(re.findall(r"^QA_PART (linux|rootfs) ([a-f0-9]{64})$",
                                           transcript.decode(errors="replace"), re.M))
            raise TimeoutError("USB partition readback did not finish")
        finally:
            if logged_in:
                connection.write(b"exit\n")


def _usb_action(config, action):
    port = Path(config["usb_port"]).resolve(strict=True)
    image = config.get("usb_container_image")
    if not image:
        return read_partition_fingerprints(str(port)) if action == "fingerprints" else reset(str(port))
    if not image.startswith("sha256:") or len(image) != 71:
        raise ValueError("Specify a locally installed USB adapter image by its immutable image ID")
    script = Path(__file__).resolve()
    package = Path(serial.__file__).resolve().parent
    completed = subprocess.run(["docker", "run", "--rm", "--pull=never", "--network=none", "--read-only",
                    "--cap-drop=ALL", "--security-opt=no-new-privileges",
                    f"--user={os.getuid()}:{os.getgid()}", f"--group-add={port.stat().st_gid}",
                    f"--device={port}:/dev/bench-console:rw",
                    f"--mount=type=bind,src={script},dst=/probe.py,readonly",
                    f"--mount=type=bind,src={package},dst=/serial,readonly",
                    "--entrypoint=python3", image, "-B", "/probe.py", "/dev/bench-console", action],
                   timeout=150 if action == "fingerprints" else 20, check=True, capture_output=True, text=True)
    if action == "fingerprints":
        return json.loads(completed.stdout)


def reboot(config):
    _usb_action(config, "reset")


def active_image_fingerprints(config):
    return _usb_action(config, "fingerprints")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("port")
    parser.add_argument("action", choices=("reset", "fingerprints"), nargs="?", default="reset")
    args = parser.parse_args()
    if args.action == "fingerprints":
        print(json.dumps(read_partition_fingerprints(args.port)))
    else:
        reset(args.port)
