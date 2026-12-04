"""流体物性：CoolProp 后端（试点版，等温模型）。"""

from CoolProp.CoolProp import PropsSI


class Fluid:
    """管网工质流体，物性由 CoolProp 提供，随温度变化。

    name 为 CoolProp 纯流体名，如 "Water"、"Air"、"R134a"。
    """

    def __init__(self, name: str, temperature: float = 293.15) -> None:
        self.name = name
        self.temperature = temperature  # K

    @property
    def density(self) -> float:
        """密度 [kg/m^3]。"""
        return PropsSI("D", "T", self.temperature, "P", 101325, self.name)

    @property
    def viscosity(self) -> float:
        """动力粘度 [Pa·s]。"""
        return PropsSI("V", "T", self.temperature, "P", 101325, self.name)

    @property
    def kinematic_viscosity(self) -> float:
        """运动粘度 [m^2/s]。"""
        return self.viscosity / self.density
