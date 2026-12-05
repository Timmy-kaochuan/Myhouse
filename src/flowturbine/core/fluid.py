"""流体物性：CoolProp 后端，随温度与压力变化（变物性换热用）。"""

from CoolProp.CoolProp import PropsSI

_ATM = 101325.0  # 默认参考压力 [Pa]（向后兼容：旧工程未存压力时用它）


class Fluid:
    """管网工质流体，物性由 CoolProp 提供，随温度、压力变化。

    name 为 CoolProp 纯流体名，如 "Water"、"Air"、"R134a"。
    压力为物性评估点；换热模块按元件当地温度/压力构造 Fluid 实例。
    """

    def __init__(self, name: str, temperature: float = 293.15,
                 pressure: float = _ATM) -> None:
        self.name = name
        self.temperature = temperature  # K
        self.pressure = pressure        # Pa

    @property
    def density(self) -> float:
        """密度 [kg/m^3]。"""
        return PropsSI("D", "T", self.temperature, "P", self.pressure, self.name)

    @property
    def viscosity(self) -> float:
        """动力粘度 [Pa·s]。"""
        return PropsSI("V", "T", self.temperature, "P", self.pressure, self.name)

    @property
    def kinematic_viscosity(self) -> float:
        """运动粘度 [m^2/s]。"""
        return self.viscosity / self.density

    @property
    def cp(self) -> float:
        """定压比热容 [J/(kg·K)]。"""
        return PropsSI("C", "T", self.temperature, "P", self.pressure, self.name)

    @property
    def conductivity(self) -> float:
        """导热系数 [W/(m·K)]。"""
        return PropsSI("L", "T", self.temperature, "P", self.pressure, self.name)

    @property
    def prandtl(self) -> float:
        """普朗特数 [-]。"""
        return self.viscosity * self.cp / self.conductivity
