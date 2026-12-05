"""换热计算模块：关联式库、能量积分与温度场求解器。"""

from flowturbine.core.thermal.correlations import (
    CorrelationLibrary,
    RibCorrelationSet,
    RibResult,
    RibTerm,
    evaluate_rib,
    rib_channel_friction,
    rib_channel_nusselt,
    ribbed_wall_fraction,
)

__all__ = [
    "CorrelationLibrary",
    "RibCorrelationSet",
    "RibResult",
    "RibTerm",
    "evaluate_rib",
    "rib_channel_friction",
    "rib_channel_nusselt",
    "ribbed_wall_fraction",
]
