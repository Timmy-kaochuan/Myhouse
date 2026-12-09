"""流体物性：CoolProp 后端，随温度与压力变化（变物性换热用）。"""

from typing import ClassVar

from CoolProp.CoolProp import PropsSI

_ATM = 101325.0  # 默认参考压力 [Pa]（向后兼容：旧工程未存压力时用它）


class Fluid:
    """管网工质流体，物性由 CoolProp 提供，随温度、压力变化。

    name 为 CoolProp 纯流体名，如 "Water"、"Air"、"R134a"。
    压力为物性评估点；换热模块按元件当地温度/压力构造 Fluid 实例。
    """

    # 进程级物性缓存：热求解每轮迭代新建 Fluid 实例，实例级缓存会
    # 全部失效——同一 (流体, T, P, 物性码) 全局只算一次 PropsSI。
    # 400 节点网格算例实测：无此缓存时单次求解 170 万次 CoolProp
    # 调用（约 40 分钟），命中后同规模降至秒级。
    _GLOBAL_CACHE: ClassVar[dict] = {}

    def __init__(self, name: str, temperature: float = 293.15,
                 pressure: float = _ATM) -> None:
        self.name = name
        self.temperature = temperature  # K
        self.pressure = pressure        # Pa
        self._prop_cache: tuple | None = None  # ((T, P), {物性码: 值})

    def _props(self, key: str) -> float:
        """取物性：实例级 (T, P) 缓存 + 进程级全局缓存。

        CoolProp 单次调用约 2-4 ms，水力求解要访问物性上万次。
        物性是 (流体名, T, P) 的纯函数，二者任一变更自动失效。
        """
        state = (self.temperature, self.pressure)
        if self._prop_cache is None or self._prop_cache[0] != state:
            self._prop_cache = (state, {})
        values = self._prop_cache[1]
        if key in values:
            return values[key]
        gkey = (self.name, self.temperature, self.pressure, key)
        cached = Fluid._GLOBAL_CACHE.get(gkey)
        if cached is None:
            cached = PropsSI(key, "T", self.temperature,
                             "P", self.pressure, self.name)
            Fluid._GLOBAL_CACHE[gkey] = cached
        values[key] = cached
        return cached

    @property
    def density(self) -> float:
        """密度 [kg/m^3]。"""
        return self._props("D")

    @property
    def viscosity(self) -> float:
        """动力粘度 [Pa·s]。"""
        return self._props("V")

    @property
    def kinematic_viscosity(self) -> float:
        """运动粘度 [m^2/s]。"""
        return self.viscosity / self.density

    @property
    def cp(self) -> float:
        """定压比热容 [J/(kg·K)]。"""
        return self._props("C")

    @property
    def conductivity(self) -> float:
        """导热系数 [W/(m·K)]。"""
        return self._props("L")

    @property
    def prandtl(self) -> float:
        """普朗特数 [-]。"""
        return self.viscosity * self.cp / self.conductivity

    @property
    def molar_mass(self) -> float:
        """摩尔质量 [kg/mol]。"""
        return self._props("M")

    @property
    def gas_constant(self) -> float:
        """比气体常数 R = Ru/M [J/(kg·K)]。"""
        return 8.31446 / self.molar_mass

    @property
    def gamma(self) -> float:
        """比热比 cp/(cp−R) [-]（液体约 1.0，空气约 1.4）。"""
        cp = self.cp
        return cp / (cp - self.gas_constant)

    @property
    def sound_speed(self) -> float:
        """声速 sqrt(γRT) [m/s]。"""
        return (self.gamma * self.gas_constant * self.temperature) ** 0.5
