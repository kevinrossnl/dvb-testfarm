# SPDX-License-Identifier: GPL-2.0-or-later
"""A scan over more satellites, with a dish and a motor that only pretend."""

import pytest

from dvb_testfarm import si
from dvb_testfarm.modules import tables
from dvb_testfarm.modules.dish import Dish, DishRefused, Layout, PretendDish, PretendMotor
from dvb_testfarm.outcome import NoResult, Reason


def carrier(frequency=11000000, polarisation="h", **more):
    return {
        "frequency": frequency,
        "polarisation": polarisation,
        "symbol_rate": 22000000,
        "generation": 2,
        "modulation": "8psk",
        **more,
    }


def stream(transport, *names):
    services = [tables.Service(number, name) for number, name in enumerate(names, 1)]
    return tables.stream(tables.basic(transport, 9, services), 2)


EAST, WEST = "10.0E", "20.0W"
ON_AIR = {
    EAST: [(carrier(), stream(7, "News")), (carrier(12000000, "v"), stream(8, "Sport"))],
    WEST: [(carrier(), stream(20, "Films"))],
}
SWITCHED = Layout({"satellites": {EAST: {"port": 1}, WEST: {"port": 2, "second_port": 3}}})
TURNING = Layout(
    {
        "motor": {
            "home": EAST,
            "degrees_per_second": 1.5,
            "check": {**carrier(), "network": 9, "transport": 7},
        },
        "satellites": {EAST: {"stored": 1}, WEST: {"angle": -22}},
    }
)


def motor(**change):
    settings = {"stored": {1: 11.0}, "at": 11.0, "degrees_per_second": 1.5, **change}
    return PretendMotor(**settings)


def turning(**change):
    """A dish of which the satellites are seen at these angles of the motor."""
    return PretendDish(ON_AIR, seen_at={EAST: 11.0, WEST: -22.0}, motor=motor(**change))


def names(reception):
    return [
        service["name"]
        for name, table in reception.found.tables.items()
        if name.startswith("sdt actual")
        for service in table["services"].values()
    ]


# A switch


def test_scan_behind_a_switch():
    pretend = PretendDish(ON_AIR, ports={EAST: (1, None), WEST: (2, 3)})
    dish = Dish(pretend, SWITCHED)

    east = dish.scan(EAST, [carrier(), carrier(12000000, "v")])
    west = dish.scan(WEST, [carrier()])

    assert [names(each) for each in east + west] == [["News"], ["Sport"], ["Films"]]
    assert all(each.lock is not None for each in east + west)
    assert not dish.moved


def test_twice_the_same():
    dish = Dish(PretendDish(ON_AIR, ports={EAST: (1, None), WEST: (2, 3)}), SWITCHED)
    first, second = (dish.scan(EAST, [carrier()])[0].found for _ in range(2))
    assert first.as_json() == second.as_json()


def test_nothing_on_air_there():
    dish = Dish(PretendDish(ON_AIR, ports={EAST: (1, None), WEST: (2, 3)}), SWITCHED)
    (nothing,) = dish.scan(EAST, [carrier(11200000)])
    assert (nothing.lock, nothing.found) == (None, None)


def test_a_satellite_that_is_not_in_the_layout():
    pretend = PretendDish(ON_AIR)
    with pytest.raises(DishRefused, match="30.0E is not in the description of the dish"):
        Dish(pretend, SWITCHED).scan("30.0E", [carrier()])
    assert pretend.commands == []


def test_a_list_can_be_scanned():
    source = b"""<satellites><sat position="100"><transponder frequency="11000000"
      symbol_rate="22000000" polarization="0" system="1" modulation="2" fec_inner="0"/>
      </sat></satellites>"""
    dish = Dish(PretendDish(ON_AIR, ports={EAST: (1, None)}), SWITCHED)
    assert names(dish.scan(EAST, si.read_list(source)[EAST])[0]) == ["News"]


@pytest.mark.parametrize(
    "change", [{"modulation": "9psk"}, {"polarisation": "x"}, {"frequency": 5000000}]
)
def test_a_wrong_carrier_is_refused_before_anything_moves(change):
    pretend = turning()
    with pytest.raises(ValueError, match=next(iter(change))):
        Dish(pretend, TURNING).scan(WEST, [carrier(), {**carrier(), **change}])
    assert pretend.commands == []


# A motor


def test_turn_scan_and_go_home():
    pretend = turning()
    dish = Dish(pretend, TURNING)

    assert names(dish.scan(WEST, [carrier()])[0]) == ["Films"]
    assert pretend.motor.angle == pytest.approx(-22)
    dish.go_home()

    assert pretend.motor.angle == pytest.approx(11)
    assert dish.at == EAST
    assert not dish.moved
    assert [each for each in pretend.commands if each.startswith("e0316")] == [
        "e0316ed160",
        "e0316b01",
    ]


def test_it_only_turns_when_it_has_to():
    pretend = turning()
    dish = Dish(pretend, TURNING)
    dish.scan(WEST, [carrier()])
    dish.scan(WEST, [carrier()])
    assert pretend.commands.count("e0316ed160") == 1


def test_the_first_time_it_is_told_where_to_go():
    """Nobody knows where the dish is: a motor does not answer."""
    pretend = turning(at=-22.0)
    assert names(Dish(pretend, TURNING).scan(EAST, [carrier()])[0]) == ["News"]


def test_a_slow_motor_is_noticed():
    """It stops when the power goes: then it is not home, and that must be told."""
    pretend = turning(degrees_per_second=0.2)
    dish = Dish(pretend, TURNING)
    assert dish.scan(WEST, [carrier()])[0].lock is None
    pretend.motor.angle = -22.0
    with pytest.raises(NoResult, match="the dish may not be at 10.0E") as caught:
        dish.go_home()
    assert caught.value.reason is Reason.NOT_RESTORED
    assert dish.moved


def test_another_satellite_at_home_is_noticed():
    """A lock is not enough: another satellite can send at the same frequency."""
    pretend = turning(stored={1: -22.0})
    dish = Dish(pretend, TURNING)
    dish.scan(WEST, [carrier()])
    with pytest.raises(NoResult, match="received 9:20 instead of 9:7"):
        dish.go_home()


def test_forbidden():
    def refuse():
        raise PermissionError("no")

    pretend = turning()
    with pytest.raises(PermissionError):
        Dish(pretend, TURNING, allowed=refuse).scan(WEST, [carrier()])
    assert pretend.commands == []


def test_a_switch_does_not_ask_to_turn():
    def refuse():
        raise PermissionError("no")

    pretend = PretendDish(ON_AIR, ports={EAST: (1, None)})
    assert Dish(pretend, SWITCHED, allowed=refuse).scan(EAST, [carrier()])[0].lock is not None


def test_after_a_failure_nobody_knows_where_it_is():
    pretend = turning()
    dish = Dish(pretend, TURNING)
    dish.scan(WEST, [carrier()])
    working, pretend.carry_out = pretend.carry_out, lambda steps: 1 / 0
    with pytest.raises(ZeroDivisionError):
        dish.scan(EAST, [carrier()])
    assert (dish.at, dish.moved) == (None, True)

    pretend.carry_out = working
    dish.go_home()
    assert pretend.motor.angle == pytest.approx(11)


# The fixture


CONFTEST = """
import pytest
from dvb_testfarm.modules.dish import PretendDish, PretendMotor
from dvb_testfarm.modules import tables
from dvb_testfarm.places.base import ForbiddenAction

pytest_plugins = ["dvb_testfarm.modules.dish"]
ROW = {"frequency": 11000000, "polarisation": "h", "symbol_rate": 22000000}
DATA = {
    name: tables.stream(tables.basic(number, 9, [tables.Service(1, "News")]), 2)
    for name, number in (("10.0E", 7), ("20.0W", 20))
}

class Dut:
    receiver = True
    def check_allowed(self, action):
        if action in FORBIDDEN:
            raise ForbiddenAction(f"tv forbids {action}")

@pytest.fixture
def dut():
    return Dut()

@pytest.fixture
def dish_control():
    pretend = PretendDish(
        {name: [(ROW, data)] for name, data in DATA.items()},
        seen_at={"10.0E": 11.0, "20.0W": -22.0},
        motor=PretendMotor(stored={1: 11.0, 2: -22.0}, at=11.0),
    )
    yield pretend
    with open("dish.txt", "w") as file:
        file.write(f"{pretend.motor.angle:.0f} {len(pretend.commands)}")
"""
LAYOUT = """
motor:
  home: 10.0E
  degrees_per_second: 1
  check: {frequency: 11000000, polarisation: h, symbol_rate: 22000000, network: 9, transport: 7}
satellites:
  10.0E: {stored: 1}
  20.0W: {stored: 2}
"""


@pytest.fixture
def run(pytester):
    def run(impact, layout=LAYOUT, conftest=CONFTEST, body="assert 0", forbidden=()):
        if layout:
            (pytester.path / "dish.yaml").write_text(layout)
        pytester.makeconftest(f"FORBIDDEN = {forbidden!r}\n{conftest}")
        pytester.makepyfile(
            f"""
import pytest

ROW = {{"frequency": 11000000, "polarisation": "h", "symbol_rate": 22000000}}

@pytest.mark.dut(impact="{impact}")
def test_it(dut, dish):
    assert dish.scan("20.0W", [ROW])[0].found.own_ids == (9, 20)
    {body}
"""
        )
        result = pytester.runpytest_subprocess("-rs", timeout=60)
        path = pytester.path / "dish.txt"
        return result, path.read_text() if path.exists() else None

    return run


def test_the_dish_goes_home_after_a_test_that_failed(run):
    result, dish = run("reversible")
    result.stdout.fnmatch_lines(["*assert 0*"])
    result.assert_outcomes(failed=1)
    assert dish.startswith("11 ")


def test_no_result_when_it_does_not_come_home(run):
    """The motor stands still after the test: the device is not as it was."""
    stuck = "dish._control.motor.speed = 0"
    result, dish = run("reversible", body=stuck)
    result.stdout.fnmatch_lines(
        ["*::test_it: not restored: the dish may not be at 10.0E: received 9:20*"]
    )
    assert dish.startswith("-22 ")


def test_a_safe_test_may_not_turn_it(run):
    result, dish = run("safe")
    result.stdout.fnmatch_lines(['*dish-motor*impact="reversible"*'])
    assert dish == "11 0"


def test_a_device_can_forbid_it(run):
    result, dish = run("reversible", forbidden=("dish-motor",))
    result.stdout.fnmatch_lines(["*forbids dish-motor*"])
    assert dish == "11 0"


def test_without_a_description_the_test_is_skipped(run):
    result, _ = run("reversible", layout=None)
    result.assert_outcomes(skipped=1)
    result.stdout.fnmatch_lines(["*there is no dish.yaml*"])


def test_without_a_dish_the_test_is_skipped(run):
    without = CONFTEST.replace("def dish_control", "def another")
    result, _ = run("reversible", conftest=without)
    result.assert_outcomes(skipped=1)
    result.stdout.fnmatch_lines(["*no dish is connected*"])
