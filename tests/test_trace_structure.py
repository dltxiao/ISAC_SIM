"""TraceService 结构约束：God class 已按 store/projectors/stepper 拆分。"""
from __future__ import annotations

from pathlib import Path

from isacsim.trace.projectors.iov import IovProjector
from isacsim.trace.projectors.lowalt import LowAltProjector
from isacsim.trace.service import TraceService
from isacsim.trace.stepper import StepperMixin

TRACE = Path(__file__).resolve().parent.parent / "isacsim/trace"


def test_trace_service_is_composed_from_mixins():
    assert issubclass(TraceService, LowAltProjector)
    assert issubclass(TraceService, IovProjector)
    assert issubclass(TraceService, StepperMixin)
    for name in ("_update_lowalt_targets", "_update_vehicles", "begin_step", "incremental_state"):
        assert hasattr(TraceService, name), name


def test_service_file_is_no_longer_a_god_class():
    service_lines = len((TRACE / "service.py").read_text(encoding="utf-8").splitlines())
    assert service_lines < 800, f"service.py 仍有 {service_lines} 行"
    assert (TRACE / "common.py").is_file()
    assert (TRACE / "store.py").is_file()
    assert (TRACE / "stepper.py").is_file()
