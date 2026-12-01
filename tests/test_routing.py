import copy
import re
import threading
import time

import pytest

from toboki.config import DEFAULT_CONFIG
from toboki.core import UI, VoiceBot


def bot():
    b = VoiceBot(copy.deepcopy(DEFAULT_CONFIG), voice=None, ui=UI(), listener=None)
    b.say = lambda t: None
    return b


def first_handler(b, text):
    return next(h for p, h in b.commands if re.search(p, text))


@pytest.mark.parametrize("text,name", [
    ("browse to github and find the help page", "cmd_browse"),
    ("browse to github and open the time page", "cmd_browse"),
    ("on the web, search for cheap flights", "cmd_browse"),
    ("on the web find cheap flights", "cmd_browse"),
    ("stop browsing", "cmd_stop_browsing"), ("cancel", "cmd_stop_browsing"),
    ("open toboki browser", "cmd_open_agent_browser"),
    ("open the toboki browser", "cmd_open_agent_browser"),
    ("open github", "cmd_open"), ("search for cats", "cmd_search"),
    ("search youtube for cats", "cmd_youtube"),
    ("help", "cmd_help"), ("what time is it", "cmd_time"), ("exit", "cmd_exit"),
])
def test_routing(text, name):
    assert first_handler(bot(), text).__name__ == name


def ask_in_thread(b, timeout):
    out = []
    t = threading.Thread(target=lambda: out.append(b.ask_owner("ok?", timeout=timeout)))
    t.start()
    return t, out


def test_ask_owner_serviced_by_main_loop():
    b = bot()
    b.listener = object()                                          # voice path needs a mic
    b.confirm_strict = lambda: True
    t, out = ask_in_thread(b, 5)
    while not b.service_question():
        time.sleep(0.01)
    t.join()
    assert out == [True]


def test_service_question_idle_returns_false():
    assert bot().service_question() is False


def test_ask_owner_times_out_false():
    assert bot().ask_owner("ok?", timeout=0.2) is False


def test_ask_owner_returns_false_on_cancel():
    b = bot()
    t, out = ask_in_thread(b, 20)
    time.sleep(0.05)
    b.agent_cancel.set()
    t.join(timeout=2)
    assert out == [False]


def test_typed_answer():
    b = bot()
    t, out = ask_in_thread(b, 5)
    while not b.answer_typed("yes"):
        time.sleep(0.01)
    t.join()
    assert out == [True]


def test_typed_text_not_consumed_without_question():
    assert bot().answer_typed("yes") is False


def test_browse_rejected_while_busy():
    b = bot()
    said = []
    b.say = said.append
    b.agent_thread = threading.Thread(target=time.sleep, args=(0.5,))
    b.agent_thread.start()
    b.handle("browse to github and do x")
    assert "already working on a browser task" in said[-1]


def test_browse_disabled():
    b = bot()
    said = []
    b.say = said.append
    b.cfg["browser_agent"]["enabled"] = False
    b.handle("on the web, find x")
    assert said[-1] == "The browser agent is turned off in settings."


def test_browse_starts_task_with_start_url():
    b = bot()
    started = []
    b.start_browser_task = lambda task, start_url=None: started.append((task, start_url))
    b.handle("browse to github and find the help page")
    assert started == [("go to github and find the help page", "https://github.com")]


def test_stop_browsing_sets_cancel():
    b = bot()
    said = []
    b.say = said.append
    b.agent_thread = threading.Thread(target=time.sleep, args=(0.3,))
    b.agent_thread.start()
    b.handle("stop browsing")
    assert b.agent_cancel.is_set() and said[-1] == "Stopping the browser task."


def test_fallback_offers_browser_first():
    b = bot()
    said, started, answers = [], [], [True]
    b.say = said.append
    b.confirm = lambda: answers.pop(0)
    b.start_browser_task = lambda task, start_url=None: started.append(task)
    b.handle("find me a pizza place")
    assert "try it in the browser" in said[0] and started == ["find me a pizza place"]


def strict_bot(verdicts, replies):
    b = bot()
    b.auth = type("Auth", (), {"enrolled": True})()
    verdicts, replies = list(verdicts), list(replies)
    b.hear = lambda timeout=None: replies.pop(0)
    b.owner_check = lambda: verdicts.pop(0)
    return b


@pytest.mark.parametrize("verdicts,replies,expected", [
    ([True], ["yes"], True),                    # owner says yes
    ([None, True], ["yes", "yes go ahead"], True),   # too short, then verified
    ([None, None], ["yes", "yes"], False),      # never verified -> no
    ([False], ["yes"], False),                  # someone else -> no
    ([True], ["no"], False),
])
def test_confirm_strict(verdicts, replies, expected):
    assert strict_bot(verdicts, replies).confirm_strict() is expected


def test_confirm_strict_lock_off_plain_yes():
    b = strict_bot([], ["yes"])
    b.cfg["voice_lock"] = False
    assert b.confirm_strict() is True


# ---- final-review fixes ----
def test_stop_said_as_answer_cancels_task():                       # I1 (voice)
    b = strict_bot([True], ["toboki stop browsing"])
    assert b.confirm_strict() is False and b.agent_cancel.is_set()


def test_stop_typed_as_answer_cancels_task():                      # I1 (typed)
    b = bot()
    t, out = ask_in_thread(b, 5)
    while not b.answer_typed("stop browsing"):
        time.sleep(0.01)
    t.join()
    assert out == [False] and b.agent_cancel.is_set()


def test_no_mic_question_waits_for_typed_answer():                 # I3
    b = bot()
    said = []
    b.say = said.append
    t, out = ask_in_thread(b, 5)
    time.sleep(0.05)
    assert b.service_question() is False and b.service_question() is False
    assert said == ["ok?"]                                         # announced once, still pending
    assert b.answer_typed("yes") is True
    t.join()
    assert out == [True]


def test_typed_yes_during_voice_confirm():                         # I3
    b = strict_bot([], [""])
    b.typed.append("yes")
    assert b.confirm_strict() is True and b.typed == []


def test_timeout_not_counted_while_owner_is_being_asked():         # I4
    b = bot()
    b.listener = object()                                          # pretend a mic exists

    def slow_confirm():
        time.sleep(0.6)
        return True
    b.confirm_strict = slow_confirm
    t, out = ask_in_thread(b, 0.3)
    while not b.service_question():
        time.sleep(0.01)
    t.join()
    assert out == [True]


def test_fallback_then_google(monkeypatch):
    b = bot()
    said, opened, answers = [], [], [False, True]
    b.say = said.append
    b.confirm = lambda: answers.pop(0)
    monkeypatch.setattr("toboki.core.webbrowser.open", opened.append)
    b.handle("find me a pizza place")
    assert "Google" in said[1] and opened and "pizza" in opened[0]
