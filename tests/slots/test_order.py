# SPDX-License-Identifier: GPL-2.0-or-later
"""Who may start: the priority decides, and then who asked first."""

import itertools

import pytest

from dvb_testfarm.queue import Ticket, may_start, needs


def ticket(number, *sources, priority="normal", running=False):
    return Ticket(
        id=str(number),
        name=f"round {number}",
        sources=needs(sources),
        priority=priority,
        number=number,
        asked=0,
        begin=0 if running else None,
        end=100,
    )


def starting(*tickets):
    """Return the numbers that may start, whatever the order in which the tickets are given."""
    answers = {
        tuple(one.number for one in may_start(order)) for order in itertools.permutations(tickets)
    }
    assert len(answers) == 1
    return list(answers.pop())


def test_who_asked_first_goes_first():
    assert starting(ticket(2, "dish"), ticket(1, "dish"), ticket(3, "dish")) == [1]


def test_the_priority_goes_before_that():
    low = ticket(1, "dish", priority="low")
    normal = ticket(2, "dish")
    high = ticket(3, "dish", priority="high")
    assert starting(low, normal, high) == [3]
    assert starting(low, normal) == [2]


def test_other_sources_do_not_wait_for_each_other():
    assert starting(ticket(1, "dish"), ticket(2, "receiver"), ticket(3, "dish")) == [1, 2]


def test_nothing_starts_on_a_source_that_is_used():
    running = ticket(1, "dish", priority="low", running=True)
    assert starting(running, ticket(2, "dish", priority="high")) == []


def test_a_round_needs_all_of_its_sources():
    assert starting(ticket(1, "dish", running=True), ticket(2, "dish", "receiver")) == []


def test_passing_one_that_waits_for_something_else():
    """The first cannot start now, so its other source is not kept empty for it."""
    running = ticket(1, "dish", running=True)
    assert starting(running, ticket(2, "dish", "receiver"), ticket(3, "receiver")) == [3]


def test_not_passing_one_that_can_start():
    assert starting(ticket(2, "dish", "receiver"), ticket(3, "receiver")) == [2]


def test_sharing_a_source():
    running = ticket(1, "docker:shared", running=True)
    assert starting(running, ticket(2, "docker:shared"), ticket(3, "docker:shared")) == [2, 3]


def test_sharing_only_when_both_do():
    assert starting(ticket(1, "docker:shared", running=True), ticket(2, "docker")) == []
    assert starting(ticket(1, "docker", running=True), ticket(2, "docker:shared")) == []


def test_those_who_share_do_not_keep_somebody_waiting_forever():
    """Without this, a new light round could always join, and the docker is never free."""
    running = ticket(1, "docker:shared", running=True)
    alone = ticket(2, "docker")
    assert starting(running, alone, ticket(3, "docker:shared")) == []
    assert starting(running, alone, ticket(3, "docker:shared", priority="high")) == [3]


def test_joining_when_the_one_who_wants_it_alone_waits_for_something_else():
    docker = ticket(1, "docker:shared", running=True)
    dish = ticket(2, "dish", running=True)
    assert starting(docker, dish, ticket(3, "docker", "dish"), ticket(4, "docker:shared")) == [4]


@pytest.mark.parametrize(
    "wrong",
    [[], [""], ["two words"], ["../up"], ["dish", "dish"], ["dish", "dish:shared"], ["dish:maybe"]],
)
def test_names_that_are_refused(wrong):
    with pytest.raises(ValueError, match="source"):
        needs(wrong)
