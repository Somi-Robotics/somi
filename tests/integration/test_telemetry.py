from time import monotonic_ns

import pytest
import yaml

from somi.sdk import (
    ConfigError,
    HardwareSample,
    PluginCatalog,
    PluginError,
    SomiRuntime,
    TelemetryBackend,
    scaffold_plugin,
)


class Buffer:
    closed = False

    def __init__(self, **changes):
        self.changes = changes

    def read(self):
        if self.closed:
            raise TimeoutError
        return HardwareSample(
            **(
                dict(
                    robot_id="desk",
                    embodiment_id="ext_probe_v1",
                    session_id="boot",
                    seq=1,
                    received_ns=monotonic_ns(),
                    frame="base_link",
                    position_m=(0.0, 0.0, 0.0),
                    joints_rad=(0.0, 0.0, 0.0),
                    estop=False,
                    interlock=True,
                    watchdog_ok=True,
                    drives_enabled=False,
                )
                | self.changes
            )
        )

    def close(self):
        self.closed = True


def adapter(reader):
    return TelemetryBackend(
        reader, robot_id="desk", embodiment_id="ext_probe_v1", session_id="boot", joint_count=3
    )


@pytest.mark.parametrize(
    "changes",
    [
        dict(seq=-1),
        dict(robot_id="unknown"),
        dict(session_id="restart"),
        dict(received_ns=0),
        dict(received_ns=10**19),
        dict(interlock=False),
        dict(estop=True),
        dict(watchdog_ok=False),
        dict(drives_enabled=True),
        dict(joints_rad=(float("nan"), 0.0, 0.0)),
        dict(joints_rad=(0.0,)),
        dict(frame="world"),
    ],
)
def test_fault_latches(changes):
    reader = Buffer(**changes)
    b = adapter(reader)
    with pytest.raises(PluginError):
        b.state()
    reader.changes = {}
    with pytest.raises(PluginError, match="stopped"):
        b.state()


def test_disconnect_replay_and_local_stop():
    reader = Buffer()
    b = adapter(reader)
    assert b.state()["read_only"]
    with pytest.raises(PluginError, match="unordered"):
        b.state()
    b = adapter(reader)
    b.estop()
    with pytest.raises(PluginError, match="stopped"):
        b.state()
    reader.closed = True
    with pytest.raises(PluginError, match="unavailable"):
        adapter(reader).state()


def test_hardware_profile(tmp_path):
    path = scaffold_plugin(tmp_path, "probe")
    body = path / "body.yaml"
    body.write_text(body.read_text().replace("environment: simulation", "environment: hardware"))
    (path / "backend.py").write_text("raise AssertionError('factory imported')")

    def build(b=None):
        return SomiRuntime.build(
            space_dir=tmp_path / "vault",
            body="probe",
            robot_id="desk",
            catalog=PluginCatalog.discover(extra_roots=[tmp_path]),
            backend_override=b,
            brain_mode="disabled",
        )

    reader = Buffer()
    b = adapter(reader)
    with pytest.raises(ConfigError, match="telemetry"):
        build()
    with pytest.raises(ConfigError, match="only expose"):
        build(b)
    interface = path / "interface.yaml"
    spec = yaml.safe_load(interface.read_text())
    spec["tools"] = spec["tools"][-1:]
    interface.write_text(yaml.safe_dump(spec))
    rt = build(b)
    try:
        assert [t.name for t in rt.registry.list_tools()] == ["get_body_state"]
        assert rt.arbiter.dispatch("get_body_state", {})["read_only"]
        with pytest.raises(PluginError):
            b.execute("move_to_pose", {})
    finally:
        rt.close()
    assert reader.closed
