# SPDX-License-Identifier: GPL-2.0-or-later
"""rounds.yaml: what is in a round, and when it may start by itself."""

from datetime import UTC, datetime, timedelta

import pytest

from dvb_testfarm.schedule import PlanError, claim, due, read_plan

EVERY_NIGHT = """\
sources:
  alpha: [dish, "docker:shared"]
rounds:
  every-night:
    devices: [alpha, beta]
    options: [tests, --dut-impact=reversible]
    schedule: {at: "06:15", timezone: Europe/Amsterdam, runner: receivers, enabled: true}
"""
WINTER = datetime(2027, 1, 6, 5, 15, tzinfo=UTC)  # a Wednesday, 06:15 there
SUMMER = datetime(2027, 7, 7, 4, 15, tzinfo=UTC)


def names(plan, moment, runner="receivers", late=60):
    return [one.name for one, _ in due(plan, runner, moment, late)]


# What is in the file


def test_a_round(farm):
    farm.plan(EVERY_NIGHT)
    plan = read_plan("rounds.yaml")
    (one,) = plan.rounds
    assert (one.name, one.devices) == ("every-night", ("alpha", "beta"))
    assert one.options == ("tests", "--dut-impact=reversible")
    assert (one.priority, one.wait) == ("low", 1800)
    assert plan.queue == farm.queue


def test_a_device_is_a_source_itself(farm):
    farm.plan(EVERY_NIGHT)
    plan = read_plan("rounds.yaml")
    assert plan.needs("alpha") == ["alpha", "dish", "docker:shared"]
    assert plan.needs("beta") == ["beta"]


def test_the_queue_is_in_the_folder_that_a_runner_keeps(farm, tmp_path):
    farm.write("rounds.yaml", "rounds: {a: {devices: [desk]}}")
    assert read_plan("rounds.yaml").queue == tmp_path / "state/dvb-testfarm/queue"


@pytest.mark.parametrize(
    ("wrong", "message"),
    [
        ("rounds: {a: {}}", "rounds.a.devices: is missing"),
        ("rounds: {a: {devices: []}}", "rounds.a.devices: must name at least one device"),
        ("rounds: {a: {devices: [desk, desk]}}", "rounds.a.devices: has a device twice"),
        ("rounds: {a b: {devices: [desk]}}", "rounds: the name of a round"),
        ("rounds: {a: {devices: [desk], prio: low}}", "rounds.a.prio: unknown field"),
        ("rounds: {a: {devices: [desk], priority: urgent}}", "rounds.a.priority: must be one"),
        ("rounds: {a: {devices: [desk], options: [--dut=desk]}}", "is filled in by the round"),
        ("rounds: {a: {devices: [desk], options: [--dut, desk]}}", "is filled in by the round"),
        ("rounds: {a: {devices: [desk], options: [--junitxml=x]}}", "is filled in by the round"),
        ("rounds: {a: {devices: [desk], options: ['@more']}}", "options in another file"),
        ("sources: {desk: [two words]}\nrounds: {}", "sources.desk: "),
        ("sources: {desk: [desk]}\nrounds: {}", "sources.desk: "),
        ("rounds: {a: {devices: [desk]}}\nrounds: {}", "the key is there twice"),
        ("rounds: {a: [", "this is not valid YAML"),
    ],
)
def test_mistakes(farm, wrong, message):
    farm.write("rounds.yaml", wrong)
    with pytest.raises(PlanError) as error:
        read_plan("rounds.yaml")
    assert str(error.value).startswith("rounds.yaml: ")
    assert message in str(error.value)


def test_a_plan_cannot_agree_that_a_receiver_in_use_is_disturbed(farm):
    """That consent is for one run, by somebody who types it."""
    for options in ("[--dut-allow-in-use=alpha]", "[--dut-allow-in-use, alpha]"):
        farm.plan(f"rounds: {{a: {{devices: [alpha], options: {options}}}}}")
        with pytest.raises(PlanError, match="consent is for one round"):
            read_plan("rounds.yaml")


def test_a_receiver_stays_with_one_runner(farm):
    """Another runner does not have its backups."""
    schedule = 'schedule: {{at: "06:15", timezone: UTC, runner: {}}}'
    farm.plan(
        "rounds:\n"
        f"  a: {{devices: [alpha], {schedule.format('one')}}}\n"
        f"  b: {{devices: [beta, alpha], {schedule.format('two')}}}\n"
    )
    with pytest.raises(PlanError, match="rounds.b.schedule.runner: alpha is already used by one"):
        read_plan("rounds.yaml")


# When


def test_nothing_starts_by_itself_until_it_is_enabled(farm):
    farm.plan(EVERY_NIGHT.replace(", enabled: true", ""))
    assert names(read_plan("rounds.yaml"), WINTER) == []
    farm.plan(EVERY_NIGHT)
    assert names(read_plan("rounds.yaml"), WINTER) == ["every-night"]


def test_a_round_without_a_schedule_never_starts_by_itself(farm):
    farm.plan("rounds: {a: {devices: [alpha]}}")
    assert names(read_plan("rounds.yaml"), WINTER) == []


@pytest.mark.parametrize("moment", [WINTER, SUMMER])
def test_the_clock_on_the_wall_decides(farm, moment):
    farm.plan(EVERY_NIGHT)
    plan = read_plan("rounds.yaml")
    assert names(plan, moment) == ["every-night"]
    assert names(plan, moment - timedelta(seconds=1)) == []
    assert names(plan, moment + timedelta(minutes=60)) == ["every-night"]
    assert names(plan, moment + timedelta(minutes=61)) == []
    assert names(plan, moment + timedelta(minutes=61), late=90) == ["every-night"]


def test_only_the_rounds_of_this_runner(farm):
    farm.plan(EVERY_NIGHT)
    assert names(read_plan("rounds.yaml"), WINTER, runner="containers") == []


def test_only_on_its_days_also_just_after_midnight(farm):
    farm.plan(EVERY_NIGHT.replace('at: "06:15"', 'at: "23:50", days: [tue]'))
    plan = read_plan("rounds.yaml")
    wednesday = datetime(2027, 1, 5, 23, 10, tzinfo=UTC)  # 00:10 there
    assert names(plan, wednesday) == ["every-night"]
    assert names(plan, wednesday + timedelta(days=1)) == []


def test_a_moment_is_used_once(farm):
    farm.plan(EVERY_NIGHT)
    plan = read_plan("rounds.yaml")
    ((one, moment),) = due(plan, "receivers", WINTER, 60)
    assert claim(plan, one, moment)
    assert not claim(plan, one, moment)
    assert claim(plan, one, moment + timedelta(days=1))
    assert not claim(plan, one, moment + timedelta(days=1))
    assert len(list((farm.queue / "started").iterdir())) == 1  # it does not grow


def test_the_lines_for_a_workflow_cover_summer_and_winter(farm):
    farm.plan(EVERY_NIGHT)
    (one,) = read_plan("rounds.yaml").rounds
    assert one.schedule.crons(WINTER) == ["15 4,5 * * *"]
    farm.plan(EVERY_NIGHT.replace("Europe/Amsterdam", "UTC"))
    (one,) = read_plan("rounds.yaml").rounds
    assert one.schedule.crons(WINTER) == ["15 6 * * *"]
