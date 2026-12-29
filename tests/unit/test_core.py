from __future__ import annotations

import pytest
from pydantic import ValidationError

from somi.core import GuardRejectionError, Quantity, SchemaError, SchemaId, Unit, VersionedModel
from somi.core.errors import ConfigError
from somi.core.workspace.config import Settings


class Charter(VersionedModel):
    SCHEMA_KIND = "charter"
    name: str


def test_schema_id_roundtrip() -> None:
    sid = SchemaId.parse("somi.interface/v1")
    assert (sid.kind, sid.major, str(sid)) == ("interface", 1, "somi.interface/v1")


@pytest.mark.parametrize("bad", ["interface/v1", "somi.Interface/v1", "somi.x/v0", "somi.x"])
def test_schema_id_invalid(bad: str) -> None:
    with pytest.raises(SchemaError):
        SchemaId.parse(bad)


def test_versioned_model_accepts_matching_schema() -> None:
    assert Charter.model_validate({"schema": "somi.charter/v1", "name": "home"}).name == "home"


@pytest.mark.parametrize(
    "data",
    [
        {"schema": "somi.memory/v1", "name": "x"},  # wrong kind
        {"schema": "somi.charter/v2", "name": "x"},  # unsupported major
        {"schema": "somi.charter/v1", "name": "x", "typo": 1},  # unknown field
    ],
)
def test_versioned_model_rejects(data: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        Charter.model_validate(data)


def test_quantity_to_si() -> None:
    q = Quantity(value=90, unit=Unit.DEGREE, frame="wrist").to_si()
    assert q.unit is Unit.RADIAN and q.frame == "wrist"
    assert q.value == pytest.approx(1.5707963)
    assert Quantity(value=20, unit=Unit.MILLIMETER).to_si().value == pytest.approx(0.02)


def test_guard_rejection_payload() -> None:
    err = GuardRejectionError("z below table", rule="workspace.z.min", z=0.0)
    assert err.to_dict() == {
        "code": "GUARD_REJECTED",
        "message": "z below table",
        "details": {"rule": "workspace.z.min", "z": 0.0},
    }


def test_settings_from_env() -> None:
    s = Settings.from_env({"SOMI_LANG": "zh_CN.UTF-8", "SOMI_LOG_LEVEL": "debug"})
    assert (s.lang, s.log_level) == ("zh-CN", "DEBUG")
    assert Settings.from_env({}).lang == "en"


def test_settings_invalid() -> None:
    with pytest.raises(ConfigError):
        Settings().with_lang("fr")
    with pytest.raises(ConfigError):
        Settings().with_log_level("loud")
