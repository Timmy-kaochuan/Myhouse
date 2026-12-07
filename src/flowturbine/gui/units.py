"""界面显示单位换算：内部数据与工程文件统一使用 SI（Pa / K），
界面输入与结果显示使用工程常用单位（bar / ℃）。

None 原样透传，便于直接套用在"可能缺省"的结果字段上。
"""

PA_PER_BAR = 1e5
K_OFFSET = 273.15


def pa_to_bar(p: float | None) -> float | None:
    """Pa -> bar（压强与压降通用）。"""
    return None if p is None else p / PA_PER_BAR


def bar_to_pa(p: float | None) -> float | None:
    """bar -> Pa。"""
    return None if p is None else p * PA_PER_BAR


def k_to_c(t: float | None) -> float | None:
    """K -> ℃。"""
    return None if t is None else t - K_OFFSET


def c_to_k(t: float | None) -> float | None:
    """℃ -> K。"""
    return None if t is None else t + K_OFFSET
