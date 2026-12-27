"""Offline acceptance for a generated external driver and a stateless Python tool."""

import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml

from somi.sdk import (
    SDK_API,
    ConfigError,
    GuardRejectionError,
    PluginError,
    SomiRuntime,
    install_plugin,
    scaffold_plugin,
)


def check(root: Path) -> None:
    os.environ["SOMI_HOME"] = str(root / "home")
    os.environ.pop("SOMI_PLUGIN_PATH", None)
    os.environ["SOMI_WORKER_TEST"] = "private"
    plugin = scaffold_plugin(root, "external_arm")
    manifest = plugin / "plugin.yaml"
    spec = yaml.safe_load(manifest.read_text(encoding="utf8"))
    assert spec["sdk_api"] == SDK_API
    spec["robots"][0]["capabilities"] = ["sample"]
    spec["capabilities"] = [
        dict(id="sample", interface="sample.yaml", entrypoint="sample.py:build", permissions=[])
    ]
    manifest.write_text(yaml.safe_dump(spec), encoding="utf8")
    (plugin / "sample.yaml").write_text(
        """schema: somi.interface/v1
plugin: {id: sample, kind: capability, version: 0.1.0}
tools:
  - name: compute
    summary: Stateless calculation
    params:
      mode: {type: int, range: [0, 4]}
    safety: {risk: low, requires_trust: L1, read_only: true}
""",
        encoding="utf8",
    )
    (plugin / "sample.py").write_text(
        f"marker = {str(root / 'running')!r}\n"
        """import os, time
def build(*,context):
    def compute(args):
        if "SOMI_WORKER_TEST" in os.environ:
            raise RuntimeError("Host environment inherited")
        if args["mode"] == 4:
            with open(marker,"w") as out:
                out.write(str(os.getpid()))
            time.sleep(30)
        if args["mode"] == 1:
            os._exit(9)
        if args["mode"] == 2:
            time.sleep(30)
        if args["mode"] == 3:
            return context.observe()
        return {"pid":os.getpid(),"inherited":"SOMI_WORKER_TEST" in os.environ}
    return {"compute":compute}
""",
        encoding="utf8",
    )
    install_plugin(plugin)
    vault = root / "vault"
    try:
        SomiRuntime.build(space_dir=vault, body="external_arm", brain_mode="disabled")
    except ConfigError as exc:
        assert "denied" in str(exc)
    else:
        raise AssertionError("Expected a grant denial")
    (vault / "plugin_grants.yaml").write_text(
        "sample: {plugin: external_arm, version: 0.1.0, permissions: [], execution: process}",
        encoding="utf8",
    )
    rt = SomiRuntime.build(space_dir=vault, body="external_arm", brain_mode="disabled")
    try:
        for mode in (1, 3, 2):
            try:
                rt.arbiter.dispatch("compute", {"mode": mode})
            except PluginError as exc:
                assert ("timed out" if mode == 2 else "worker failed") in str(exc)
            else:
                raise AssertionError("Unexpected worker success")
        result = rt.arbiter.dispatch("compute", {"mode": 0})
        assert result["pid"] != os.getpid() and not result["inherited"]
        with ThreadPoolExecutor(max_workers=1) as pool:
            task = pool.submit(rt.arbiter.dispatch, "compute", {"mode": 4})
            deadline = time.monotonic() + 4
            while not (root / "running").exists():
                assert not task.done() and time.monotonic() < deadline
                time.sleep(0.01)
            rt.revoke_capability("sample")
            assert isinstance(task.exception(timeout=2), PluginError)
            assert "cancel" in str(task.exception()).lower()
        try:
            rt.arbiter.dispatch("compute", {"mode": 0})
        except GuardRejectionError:
            pass
        else:
            raise AssertionError("Revoked tool ran")
        assert any(e.rule == "plugin.revoke" for e in rt.audit.read_all())
    finally:
        rt.close()


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        check(Path(tmp))
    print("External SDK acceptance OK")
