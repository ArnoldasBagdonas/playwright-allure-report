import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from scripts.harness.baseline import digest, read_reference
from scripts.harness.router import Router


def test_commissioned_reference_is_required_and_never_learnt_by_pytest(tmp_path):
    profile = tmp_path / "bench.local.json"
    manifest = tmp_path / "bench.baseline.json"

    with pytest.raises(RuntimeError, match="Commissioned baseline missing"):
        read_reference(profile, {})
    assert not manifest.exists()

    manifest.write_text(json.dumps({"name": "commissioned"}))
    assert read_reference(profile, {})["name"] == "commissioned"


def test_removing_the_fixture_record_keeps_other_settings_in_the_digest():
    transport = Mock()
    bench = SimpleNamespace(management=transport, dns_name="qa.test")
    clean = {"DNS_RECORDS": "other.test,192.0.2.6", "mode": "commissioned"}
    transport.public_settings.return_value = dict(clean, DNS_RECORDS=clean["DNS_RECORDS"] + ";qa.test,192.0.2.1")

    with_owned_record = Router.neutral_settings_digest(bench)
    assert with_owned_record == digest(clean)

    transport.public_settings.return_value = dict(clean, mode="changed")
    after_external_change = Router.neutral_settings_digest(bench)
    assert after_external_change != digest(clean)
