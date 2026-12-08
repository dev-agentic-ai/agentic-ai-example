"""Tests for the terminal approval prompt in main.py."""

import pytest

from ci_triage_agent import main

REVIEW = {"job": "j", "build": 7, "category": "code_bug", "culprit_sha": "abc1234", "root_cause": "rc",
          "suggested_fix": "sf", "needs_human_review": False}


@pytest.fixture
def tty(monkeypatch):
    answers = []
    monkeypatch.setattr(main.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: answers.pop(0))
    return answers


OFFERED = {**REVIEW, "actions": ["reject", "email", "repair"]}
NOT_OFFERED = {**REVIEW, "actions": ["reject", "email"], "repair_eligible_reason": "category 'infra' isn't caused"}


@pytest.mark.parametrize("answer, action", [("a", "repair"), ("e", "email"), ("r", "reject"),
                                            ("repair", "repair"), ("  E ", "email"), ("reject", "reject")])
def test_three_choices_when_repair_is_offered(tty, capsys, answer, action):
    tty.append(answer)
    assert main._ask_for_approval(OFFERED) == {"action": action}
    assert "Repair:     available" in capsys.readouterr().out


def test_unrecognised_answer_asks_again(tty, capsys):
    """Regression: typing "Fix" used to reject silently."""
    tty.extend(["Fix", "a"])
    assert main._ask_for_approval(OFFERED) == {"action": "repair"}
    assert "Please answer one of: a, e, r." in capsys.readouterr().out


def test_three_bad_answers_reject(tty, capsys):
    tty.extend(["Fix", "", "please"])
    assert main._ask_for_approval(OFFERED) == {"action": "reject"}
    assert "No valid answer; rejecting." in capsys.readouterr().out


@pytest.mark.parametrize("answers, action", [(["y"], "email"), (["n"], "reject"), (["a", "yes"], "email")])
def test_yes_no_when_repair_is_not_offered(tty, capsys, answers, action):
    tty.extend(answers)
    assert main._ask_for_approval(NOT_OFFERED) == {"action": action}
    assert "Repair:     not offered (category 'infra'" in capsys.readouterr().out


def test_non_interactive_rejects(monkeypatch):
    monkeypatch.setattr(main.sys.stdin, "isatty", lambda: False)
    assert main._ask_for_approval({**REVIEW, "actions": ["reject", "email", "repair"]}) == {"action": "reject"}
