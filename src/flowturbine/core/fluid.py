"""流体物性模型（密度、粘度等，可后续扩展温度相关物性）。"""


class Fluid:
    """管网工质流体及其物性。"""

    def __init__(self, name: str, density: float, viscosity: float) -> None:
        self.name = name
        self.density = density      # kg/m^3
        self.viscosity = viscosity  # Pa·s
