import json
import sys
import types

import pytest

from toboki.browser_agent import (domain_allowed, format_snapshot, needs_confirmation,
                                  parse_browse, parse_tool_call, redact, trim_history)

ALLOWED = ["google.com", "github.com"]


# --------------------------------------------------------------------------- #
# Pure helpers
# --------------------------------------------------------------------------- #
def test_domain_allowed():
    assert domain_allowed("https://github.com/x", ALLOWED)
    assert domain_allowed("https://WWW.Google.com", ALLOWED)
    assert domain_allowed("https://gist.github.com", ALLOWED)
    assert not domain_allowed("https://evilgoogle.com", ALLOWED)
    assert not domain_allowed("https://google.com.evil.io", ALLOWED)
    for bad in ("file:///c:/x", "javascript:alert(1)", "data:text/html,x", "chrome://settings"):
        assert not domain_allowed(bad, ALLOWED)


def test_needs_confirmation():
    btn = {"tag": "button", "type": "", "label": "Add to cart", "in_form": False}
    assert needs_confirmation("click", {"id": 1}, btn) is None
    assert needs_confirmation("click", {"id": 1}, {**btn, "label": "Place your order"})
    assert needs_confirmation("click", {"id": 1}, {**btn, "in_form": True})          # submit button
    assert needs_confirmation("click", {"id": 1}, {**btn, "in_form": True, "type": "button"}) is None
    assert needs_confirmation("click", {"id": 1}, {"tag": "input", "type": "submit", "label": "Go", "in_form": True})
    assert needs_confirmation("type_text", {"id": 2, "text": "x", "submit": True},
                              {"tag": "input", "type": "search", "label": "q"})
    assert needs_confirmation("type_text", {"id": 2, "text": "x"},
                              {"tag": "input", "type": "search", "label": "q"}) is None
    assert needs_confirmation("read_page", {}, None) is None


def test_redact():
    els = [{"id": 3, "type": "password"}, {"id": 4, "type": "text"}]
    assert redact({"tool": "type_text", "args": {"id": 3, "text": "hunter2"}}, els)["args"]["text"] == "[redacted]"
    assert redact({"tool": "type_text", "args": {"id": 4, "text": "hi"}}, els)["args"]["text"] == "hi"


def test_parse_tool_call():
    def call(name, args):
        return {"tool_calls": [{"function": {"name": name, "arguments": args}}]}
    assert parse_tool_call(call("click", {"id": "12"})) == ("click", {"id": 12})
    assert parse_tool_call(call("goto", '{"url": "github.com"}')) == ("goto", {"url": "github.com"})
    for bad in ({"content": "hi"}, call("hack", {}), call("click", {}), call("click", {"id": "x"})):
        with pytest.raises(ValueError):
            parse_tool_call(bad)


def test_format_snapshot_truncates_and_hides_passwords():
    snap = {"url": "u", "title": "t", "elements": [
        {"id": 1, "tag": "a", "type": "", "label": "x" * 200, "value": "", "href": "", "in_form": False},
        {"id": 2, "tag": "input", "type": "password", "label": "Password", "value": "secret",
         "href": "", "in_form": True}]}
    out = format_snapshot(snap)
    assert "x" * 81 not in out and "secret" not in out and "[2] input[type=password]" in out


def test_trim_history_keeps_latest_page_only():
    msgs = [{"role": "user", "content": "task"},
            {"role": "user", "content": "page1", "_page": True},
            {"role": "tool", "content": "page2", "_page": True}]
    out = trim_history(msgs)
    assert out[1]["content"] == "[older page content removed]" and out[2]["content"] == "page2"
    assert msgs[1]["content"] == "page1"                                  # input not mutated


def test_parse_browse():
    sites = {"github": "https://github.com"}
    assert parse_browse("github and find the help page", sites) == \
        ("go to github and find the help page", "https://github.com")
    assert parse_browse("bbc dot co dot uk and read the headlines", {})[1] == "https://bbc.co.uk"
    assert parse_browse("find cheap flights", sites) == ("find cheap flights", None)


# --------------------------------------------------------------------------- #
# Backend
# --------------------------------------------------------------------------- #
from toboki.browser_agent import TOOLS, OllamaBackend, make_backend  # noqa: E402
from toboki.config import DEFAULT_CONFIG  # noqa: E402

CFG = DEFAULT_CONFIG["browser_agent"]


def test_make_backend_unknown_raises():
    with pytest.raises(ValueError):
        make_backend({**CFG, "backend": "nope"})


def test_ollama_decide_uses_config(monkeypatch):
    seen = {}

    def chat(**kw):
        seen.update(kw)
        return {"message": {"role": "assistant", "content": "",
                            "tool_calls": [{"function": {"name": "read_page", "arguments": {}}}]}}
    monkeypatch.setitem(sys.modules, "ollama", types.SimpleNamespace(chat=chat))
    name, args, raw = make_backend(CFG).decide(
        [{"role": "user", "content": "page", "_page": True}], TOOLS, "SYS")
    assert (name, args) == ("read_page", {})
    assert raw["role"] == "assistant"
    assert seen["model"] == "qwen2.5:7b" and seen["options"] == {"num_ctx": 8192}
    assert seen["messages"][0] == {"role": "system", "content": "SYS"}
    assert all("_page" not in m for m in seen["messages"])
    assert seen["tools"] is TOOLS


# --------------------------------------------------------------------------- #
# Agent loop (fake browser + scripted model)
# --------------------------------------------------------------------------- #
from toboki.browser_agent import OLLAMA_DOWN, BrowserAgent  # noqa: E402

BTN = {"id": 1, "tag": "button", "type": "", "label": "Next", "value": "", "href": "", "in_form": False}
DEL = {**BTN, "id": 2, "label": "Delete account"}
PWD = {"id": 3, "tag": "input", "type": "password", "label": "Password", "value": "", "href": "", "in_form": True}


class FakePage:
    def __init__(self, elements=(BTN, DEL, PWD), url="https://github.com/", raise_on=None):
        self.elements, self.url, self.raise_on = list(elements), url, raise_on or {}
        self.closed = False
        self.closed_called = False
        self.gotos, self.clicks, self.typed, self.backs = [], [], [], 0

    def _maybe_raise(self, name):
        if name in self.raise_on:
            raise self.raise_on[name]

    def open(self): pass
    def close(self): self.closed_called = True
    def snapshot(self): return {"url": self.url, "title": "T", "elements": self.elements}
    def current_url(self): return self.url
    def read_text(self): return "hello world"
    def go_back(self): self.backs += 1

    def goto(self, url):
        self._maybe_raise("goto"); self.gotos.append(url); self.url = url

    def click(self, id):
        self._maybe_raise("click"); self.clicks.append(id)

    def type_text(self, id, text, submit):
        self._maybe_raise("type_text"); self.typed.append((id, text, submit))


class ScriptedBackend:
    def __init__(self, steps):
        self.steps, self.seen = list(steps), []

    def decide(self, messages, tools, system):
        self.seen.append(messages)
        step = self.steps.pop(0) if len(self.steps) > 1 else self.steps[0]
        if isinstance(step, Exception):
            raise step
        name, args = step
        return name, dict(args), {"role": "assistant", "content": "",
                                  "tool_calls": [{"function": {"name": name, "arguments": args}}]}


def make_agent(tmp_path, script, page=None, answers=(), **cfg):
    answers, asked, saved = list(answers), [], []

    def ask(q):
        asked.append(q)
        return answers.pop(0) if answers else False
    page = page or FakePage()
    backend = ScriptedBackend(script)
    agent = BrowserAgent({**CFG, "_log_dir": str(tmp_path), **cfg}, ask, say=lambda t: None,
                         log=lambda t: None, save_domain=saved.append, backend=backend,
                         page_factory=lambda c: page)
    return agent, page, backend, asked, saved


def tool_results(messages):
    return [m["content"] for m in messages if m["role"] in ("tool", "user")]


def test_finish_returns_answer(tmp_path):
    agent, page, *_ = make_agent(tmp_path, [("finish", {"answer": "42"})])
    assert agent.run("q") == "42"
    assert page.closed_called


def test_declined_confirmation_skips_click(tmp_path):
    agent, page, backend, asked, _ = make_agent(
        tmp_path, [("click", {"id": 2}), ("finish", {"answer": "done"})], answers=[False])
    agent.run("q")
    assert page.clicks == [] and "Delete account" in asked[0]
    assert "Error: the user declined this action." in tool_results(backend.seen[1])


def test_confirmed_click_runs(tmp_path):
    agent, page, *_ = make_agent(tmp_path, [("click", {"id": 2}), ("finish", {"answer": "ok"})], answers=[True])
    agent.run("q")
    assert page.clicks == [2]


def test_password_typing_refused(tmp_path):
    agent, page, backend, *_ = make_agent(
        tmp_path, [("type_text", {"id": 3, "text": "hunter2"}), ("finish", {"answer": "x"})])
    agent.run("q")
    assert page.typed == []
    assert any("I don't type passwords" in r for r in tool_results(backend.seen[1]))


def test_offlist_goto_asks_and_saves(tmp_path):
    agent, page, _, asked, saved = make_agent(
        tmp_path, [("goto", {"url": "example.com"}), ("finish", {"answer": "x"})], answers=[True, True])
    agent.run("q")
    assert page.gotos == ["https://example.com"] and saved == ["example.com"]
    assert "example.com" in asked[0] and "always" in asked[1]


def test_offlist_goto_allowed_once_not_saved(tmp_path):
    agent, page, _, _, saved = make_agent(
        tmp_path, [("goto", {"url": "example.com"}), ("finish", {"answer": "x"})], answers=[True, False])
    agent.run("q")
    assert page.gotos == ["https://example.com"] and saved == []


def test_offlist_goto_denied(tmp_path):
    agent, page, backend, *_ = make_agent(
        tmp_path, [("goto", {"url": "https://example.com/x"}), ("finish", {"answer": "x"})])
    agent.run("q")
    assert page.gotos == []
    assert any("didn't allow example.com" in r for r in tool_results(backend.seen[1]))


def test_non_http_goto_refused(tmp_path):
    agent, page, *_ = make_agent(tmp_path, [("goto", {"url": "file:///c:/secret.txt"}), ("finish", {"answer": "x"})])
    agent.run("q")
    assert page.gotos == []


def test_redirect_offlist_goes_back(tmp_path):
    page = FakePage()
    page.click = lambda id: setattr(page, "url", "https://evil.io/")
    agent, page, backend, *_ = make_agent(tmp_path, [("click", {"id": 1}), ("finish", {"answer": "x"})], page=page)
    agent.run("q")
    assert page.backs == 1


def test_unknown_id_returns_error(tmp_path):
    agent, _, backend, *_ = make_agent(tmp_path, [("click", {"id": 99}), ("finish", {"answer": "x"})])
    agent.run("q")
    assert any("no element with id 99" in r for r in tool_results(backend.seen[1]))


def test_tool_exception_becomes_error_text(tmp_path):
    page = FakePage(raise_on={"click": RuntimeError("boom")})
    agent, _, backend, *_ = make_agent(tmp_path, [("click", {"id": 1}), ("finish", {"answer": "x"})], page=page)
    assert agent.run("q") == "x"
    assert any("Error: boom" in r for r in tool_results(backend.seen[1]))


def test_bad_tool_call_fed_back(tmp_path):
    agent, _, backend, *_ = make_agent(tmp_path, [ValueError("no tool call"), ("finish", {"answer": "x"})])
    assert agent.run("q") == "x"
    assert any("Call exactly one tool" in r for r in tool_results(backend.seen[1]))


def test_read_page_text_survives_next_snapshot(tmp_path):
    agent, _, backend, *_ = make_agent(tmp_path, [("read_page", {}), ("finish", {"answer": "x"})])
    agent.run("q")
    assert any("hello world" in r for r in tool_results(backend.seen[1]))


def test_only_latest_snapshot_in_context(tmp_path):
    agent, _, backend, *_ = make_agent(
        tmp_path, [("click", {"id": 1}), ("click", {"id": 1}), ("finish", {"answer": "x"})])
    agent.run("q")
    assert sum("<page_snapshot>" in r for r in tool_results(backend.seen[2])) == 1


def test_closed_window_stops(tmp_path):
    page = FakePage()
    page.closed = True
    agent, _, backend, *_ = make_agent(tmp_path, [("finish", {"answer": "x"})], page=page)
    assert agent.run("q") == "The browser window was closed."
    assert backend.seen == []


def test_cancel_stops(tmp_path):
    agent, *_ = make_agent(tmp_path, [("finish", {"answer": "x"})])
    agent.cancel.set()
    assert agent.run("q") == "Stopped."


def test_max_steps(tmp_path):
    agent, _, backend, *_ = make_agent(tmp_path, [("read_page", {})], max_steps=2)
    assert agent.run("q") == "I ran out of steps before finishing."
    assert len(backend.seen) == 2


def test_backend_connection_error_message(tmp_path):
    agent, *_ = make_agent(tmp_path, [ConnectionError("refused")])
    assert agent.run("q") == OLLAMA_DOWN.format(model="qwen2.5:7b")


def test_start_url_offlist_asks(tmp_path):
    agent, page, _, asked, _ = make_agent(tmp_path, [("finish", {"answer": "x"})])
    agent.run("q", start_url="https://example.com")
    assert page.gotos == [] and "example.com" in asked[0]


def test_cancel_during_decide_skips_action(tmp_path):             # I2
    agent, page, backend, *_ = make_agent(tmp_path, [("click", {"id": 1}), ("finish", {"answer": "x"})])
    real = backend.decide

    def decide(*a):
        agent.cancel.set()
        return real(*a)
    backend.decide = decide
    assert agent.run("q") == "Stopped."
    assert page.clicks == []


def test_offlist_redirect_checked_even_when_action_fails(tmp_path):  # I6
    page = FakePage()

    def goto(url):
        page.url = "https://evil.io/"
        raise TimeoutError("timed out")
    page.goto = goto
    agent, _, backend, *_ = make_agent(tmp_path, [("goto", {"url": "github.com/x"}), ("finish", {"answer": "x"})],
                                       page=page)
    agent.run("q")
    assert page.backs == 1
    assert any("didn't allow evil.io" in r for r in tool_results(backend.seen[1]))


class FakePW:
    """Minimal stand-in for a Playwright page, for PlaywrightPage tab handling."""
    def __init__(self, opener=None, url="https://github.com/"):
        self._opener, self.url, self._closed = opener, url, False

    def opener(self): return self._opener
    def is_closed(self): return self._closed
    def close(self): self._closed = True


def tabs():
    from toboki.browser_agent import PlaywrightPage
    p = PlaywrightPage({})
    main = FakePW()
    p._pages = [main]
    return p, main


def test_popup_from_agent_page_followed_and_falls_back():         # I5
    p, main = tabs()
    pop = FakePW(opener=main)
    p._on_new_page(pop)
    assert p._page is pop
    pop._closed = True
    assert p.closed is False and p._page is main


def test_unrelated_tab_ignored():                                  # I5
    p, main = tabs()
    p._on_new_page(FakePW(opener=None))
    assert p._page is main


def test_go_back_closes_offlist_popup():                           # I5
    p, main = tabs()
    pop = FakePW(opener=main, url="https://evil.io/")
    p._on_new_page(pop)
    p.go_back()
    assert pop._closed and p._page is main


def test_log_written_and_redacted(tmp_path):
    page = FakePage(elements=(BTN, {**PWD, "type": "text", "id": 4}, PWD))
    agent, *_ = make_agent(tmp_path, [("type_text", {"id": 3, "text": "hunter2"}),
                                      ("type_text", {"id": 4, "text": "lamp"}),
                                      ("finish", {"answer": "x"})], page=page)
    agent.run("find a lamp")
    files = list(tmp_path.glob("*.json"))
    assert len(files) == 1
    text = files[0].read_text(encoding="utf-8")
    data = json.loads(text)
    assert "hunter2" not in text and data["task"] == "find a lamp" and data["answer"] == "x"
    assert [s["tool"] for s in data["steps"]] == ["type_text", "type_text", "finish"]
