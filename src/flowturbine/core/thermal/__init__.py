"""换热计算模块：关联式库、能量积分与温度场求解器。"""

from flowturbine.core.thermal.correlations import (
    GLOBAL_LIBRARY,
    CorrelationLibrary,
    RibCorrelationSet,
    RibResult,
    RibTerm,
    evaluate_rib,
    rib_channel_friction,
    rib_channel_nusselt,
    ribbed_wall_fraction,
    smooth_db_nusselt,
)
from flowturbine.core.thermal.integrator import ElementThermal, integrate_element
from flowturbine.core.thermal.solver import ThermalResults, ThermalSolver

__all__ = [
    "GLOBAL_LIBRARY",
    "CorrelationLibrary",
    "ElementThermal",
    "RibCorrelationSet",
    "RibResult",
    "RibTerm",
    "ThermalResults",
    "ThermalSolver",
    "evaluate_rib",
    "integrate_element",
    "rib_channel_friction",
    "rib_channel_nusselt",
    "ribbed_wall_fraction",
    "smooth_db_nusselt",
]
