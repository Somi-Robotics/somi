"""Generate the Relay bench in metres. The cup and peg are independent bodies."""

from math import cos, pi, sin, tan


def bench(diameter_mm: int = 34, *, aligned: bool = False) -> str:
    if diameter_mm not in (31, 34, 40):
        raise ValueError("Choose a 31, 34 or 40 mm bore")
    radius = diameter_mm / 2000
    n = 48
    center = radius + 0.002
    width = (radius + 0.004) * tan(pi / n)
    walls = []
    for i in range(n):
        a = 2 * pi * i / n
        walls.append(
            f'<geom type="box" pos="{center * cos(a)} {center * sin(a)} .045" '
            f'euler="0 0 {a}" size=".002 {width} .04" mass="{0.08 / n}"/>'
        )
    peg = "0 0 .147" if aligned else ".105 0 .061"
    return f"""
<mujoco model="Relay bench">
  <compiler angle="radian"/>
  <option timestep=".0005" cone="elliptic"/>
  <worldbody>
    <light pos="0 0 1"/>
    <geom name="tray" type="box" size=".21 .15 .008" pos="0 0 -.008" rgba=".15 .2 .26 1"/>
    <body name="cup" pos="0 0 .0001">
      <freejoint/>
      <geom type="cylinder" pos="0 0 .0025" size="{radius + 0.004} .0025" mass=".04"/>
      {"".join(walls)}
    </body>
    <body name="peg" pos="{peg}">
      <freejoint/>
      <geom type="cylinder" size=".015 .06" mass=".06" rgba=".95 .48 .1 1"/>
    </body>
  </worldbody>
</mujoco>"""


if __name__ == "__main__":
    print(bench())
