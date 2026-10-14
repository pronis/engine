"""``jarvis serve`` builds an energy monitor only when ``telemetry.gpu_metrics``.

An unconditional monitor opens NVML, which holds /dev/nvidia* for the process
lifetime and keeps the dGPU from runtime-suspending (PATCHES #25).
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from tests.cli.test_serve_single_build import _run_serve


@pytest.mark.parametrize("flag", [False, True])
def test_serve_creates_energy_monitor_only_when_gpu_metrics(
    tmp_path, monkeypatch, flag
):
    from openjarvis.core import config as config_mod

    real = config_mod.JarvisConfig

    def with_flag():
        cfg = real()
        cfg.telemetry.gpu_metrics = flag
        return cfg

    monkeypatch.setattr(config_mod, "JarvisConfig", with_flag)
    create = MagicMock(return_value=None)
    monkeypatch.setattr(
        "openjarvis.telemetry.energy_monitor.create_energy_monitor", create
    )
    monkeypatch.setattr(
        "openjarvis.cli.serve.inject_credentials", MagicMock(), raising=False
    )

    result = _run_serve(
        tmp_path, monkeypatch, build_spy=MagicMock(), set_system_spy=MagicMock()
    )

    assert result.exit_code == 0, result.output
    assert create.called is flag
