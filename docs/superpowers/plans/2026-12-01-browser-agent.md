# Browser Agent Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Voice commands ("browse to <site> and <task>", "on the web, <task>") start a local-model browser agent that drives Toboki's own Chromium profile and speaks the result.

**Architecture:** `toboki/browser_agent.py` holds pure policy helpers, a pluggable `decide()` backend (Ollama), a `BrowserAgent` loop that enforces every safety rule in Python, and a thin `PageTools` Playwright layer. The loop talks to the browser only through `PageTools`, so it is tested with a fake. `VoiceBot` runs the agent on its own thread and answers its questions from a queue serviced by the main loop.

**Tech Stack:** Python 3.10+, Playwright sync API (Chromium), `ollama` Python package, pytest.

**Spec:** `docs/superpowers/specs/2026-12-01-browser-agent-design.md`

## Global Constraints

- **Do not commit or push.** Every task ends with changes left in the working tree. (Replaces the usual commit step.)
- `toboki/browser_agent.py` must not import `ctypes`, `speech_recognition`, `toboki.core`; `playwright` and `ollama` are imported inside functions only.
- Plain classes, existing code style; no new frameworks.
- Existing voice commands keep their behaviour; only the new top-of-list patterns and the `handle()` fallback change.
- Config defaults: `enabled True, headless False, backend "ollama", model "qwen2.5:7b", num_ctx 8192, max_steps 15, allowed_domains ["google.com", "wikipedia.org", "github.com", "youtube.com"]`.
- Labels truncated to 80 chars; max 150 elements per snapshot; `read_page` truncated to 4000 chars; logged results truncated to 500 chars; `ask_owner` timeout 20 s.
- Profile dir `DATA_DIR / "browser_profile"`; logs `DATA_DIR / "browser_logs" / "%Y-%m-%d_%H-%M-%S.json"`.
- Run tests from repo root: `python -m pytest tests -q`.

## Review Focus

1. **Model sends a bad element id** (string `"12"`, an id not in the snapshot, a missing arg) → a `"Error: ..."` tool result and the loop continues; never a crash. Test: Task 2 (`parse_tool_call`), Task 4 (`test_unknown_id_returns_error`).
2. **The page throws mid-action** (navigation destroys the JS context, timeout) → the exception becomes `"Error: <msg>"` for the model. Test: Task 4 (`test_tool_exception_becomes_error_text`).
3. **Owner closes the Chromium window mid-task** → the loop stops at once with "The browser window was closed." and doesn't burn the remaining steps. Test: Task 4 (`test_closed_window_stops`).
4. **Owner says "stop browsing" while the agent is waiting on a question** → the question returns False within a second and the task ends with no further actions. Test: Task 6 (`test_ask_owner_returns_false_on_cancel`).
5. **Ollama is not running or the model isn't pulled** → spoken "I can't reach Ollama. Make sure it's running and the model <model> is pulled." Test: Task 4 (`test_backend_connection_error_message`).

---

### Task 1: Config defaults, dependencies, test scaffold

**Files:**
- Modify: `toboki/config.py` (add `"browser_agent"` to `DEFAULT_CONFIG` after `"websites"`)
- Modify: `requirements.txt` (append `playwright`, `ollama`, `pytest  # tests only`)
- Create: `tests/test_config.py`

**Interfaces:**
- Produces: `DEFAULT_CONFIG["browser_agent"]` with the keys/values in Global Constraints.

- [ ] **Step 1: Write the failing test**

```python
from toboki.config import DEFAULT_CONFIG

def test_browser_agent_defaults():
    ba = DEFAULT_CONFIG["browser_agent"]
    assert ba == {"enabled": True, "headless": False, "backend": "ollama",
                  "model": "qwen2.5:7b", "num_ctx": 8192, "max_steps": 15,
                  "allowed_domains": ["google.com", "wikipedia.org", "github.com", "youtube.com"]}
```

- [ ] **Step 2: Run, expect FAIL** — `python -m pytest tests/test_config.py -q` → `KeyError: 'browser_agent'`
- [ ] **Step 3: Add the dict and the three requirement lines.** Then `pip install playwright ollama pytest`.
- [ ] **Step 4: Run, expect PASS.**

---

### Task 2: Pure policy helpers

**Files:**
- Create: `toboki/browser_agent.py`
- Create: `tests/test_browser_agent.py`

**Interfaces:**
- Produces (all in `toboki/browser_agent.py`):
  - `TOOL_NAMES = ("goto", "click", "type_text", "read_page", "finish")`
  - `RISKY` — regex from spec, `re.I`.
  - `host_of(url: str) -> str` — lowercase host with leading `www.` stripped; `""` for non-http(s).
  - `domain_allowed(url: str, allowed) -> bool`
  - `needs_confirmation(action: str, args: dict, element: dict | None) -> str | None` — returns a spoken question.
  - `redact(step: dict, elements: list[dict]) -> dict` — copy; `args["text"]` → `"[redacted]"` when the target element has `type == "password"`.
  - `parse_tool_call(raw: dict) -> tuple[str, dict]` — reads `raw["tool_calls"][0]["function"]`; `arguments` dict or JSON string; coerces `id` to `int`; raises `ValueError` on no call, unknown name, missing required arg (`goto: url`, `click: id`, `type_text: id, text`, `finish: answer`).
  - `format_snapshot(snap: dict) -> str` — `snap = {"url", "title", "elements": [{"id","tag","type","label","value","href","in_form"}]}`.
  - `trim_history(messages: list[dict]) -> list[dict]` — every message with `"_page": True` except the last one gets `content = "[older page content removed]"`.
  - `parse_browse(text: str, websites: dict) -> tuple[str, str | None]` — `"github and find X"` → `("go to github and find X", "https://github.com")`; site resolved from `websites` keys or the `cmd_open` domain rule (`" dot "` → `"."`); otherwise `(text, None)`.

- [ ] **Step 1: Write the failing tests**

```python
import pytest
from toboki.browser_agent import *

ALLOWED = ["google.com", "github.com"]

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
    assert needs_confirmation("type_text", {"id": 2, "text": "x", "submit": True}, {"tag": "input", "type": "search", "label": "q"})
    assert needs_confirmation("read_page", {}, None) is None

def test_redact():
    els = [{"id": 3, "type": "password"}, {"id": 4, "type": "text"}]
    assert redact({"tool": "type_text", "args": {"id": 3, "text": "hunter2"}}, els)["args"]["text"] == "[redacted]"
    assert redact({"tool": "type_text", "args": {"id": 4, "text": "hi"}}, els)["args"]["text"] == "hi"

def test_parse_tool_call():
    call = lambda name, args: {"tool_calls": [{"function": {"name": name, "arguments": args}}]}
    assert parse_tool_call(call("click", {"id": "12"})) == ("click", {"id": 12})
    assert parse_tool_call(call("goto", '{"url": "github.com"}')) == ("goto", {"url": "github.com"})
    for bad in ({"content": "hi"}, call("hack", {}), call("click", {}), call("click", {"id": "x"})):
        with pytest.raises(ValueError):
            parse_tool_call(bad)

def test_format_snapshot_truncates_and_hides_passwords():
    snap = {"url": "u", "title": "t", "elements": [
        {"id": 1, "tag": "a", "type": "", "label": "x" * 200, "value": "", "href": "", "in_form": False},
        {"id": 2, "tag": "input", "type": "password", "label": "Password", "value": "secret", "href": "", "in_form": True}]}
    out = format_snapshot(snap)
    assert "x" * 81 not in out and "secret" not in out and "[2] input[type=password]" in out

def test_trim_history_keeps_latest_page_only():
    msgs = [{"role": "user", "content": "task"},
            {"role": "user", "content": "page1", "_page": True},
            {"role": "tool", "content": "page2", "_page": True}]
    out = trim_history(msgs)
    assert out[1]["content"] == "[older page content removed]" and out[2]["content"] == "page2"

def test_parse_browse():
    sites = {"github": "https://github.com"}
    assert parse_browse("github and find the help page", sites) == ("go to github and find the help page", "https://github.com")
    assert parse_browse("bbc dot co dot uk and read the headlines", {})[1] == "https://bbc.co.uk"
    assert parse_browse("find cheap flights", sites) == ("find cheap flights", None)
```

- [ ] **Step 2: Run, expect FAIL** — `ImportError`.
- [ ] **Step 3: Implement the helpers.** `domain_allowed` uses `urllib.parse.urlsplit`; scheme must be `http`/`https`; `host == d or host.endswith("." + d)` for each `d` lowercased. Submit-control rule: `(tag == "button" and in_form and type != "button") or (tag == "input" and type in ("submit", "image"))`. Question copy: `"I'm about to {click|submit} '{label}'. Go ahead?"`.
- [ ] **Step 4: Run, expect PASS.**

---

### Task 3: Decision backend

**Files:**
- Modify: `toboki/browser_agent.py`, `tests/test_browser_agent.py`

**Interfaces:**
- Produces:
  - `SYSTEM_PROMPT: str` — module constant with the content listed in the spec's "System prompt"; login hint reads "ask the user to say 'open Toboki browser' and log in".
  - `TOOLS: list[dict]` — Ollama function schemas for the five tools; `type_text.submit` boolean, default false.
  - `class OllamaBackend: __init__(self, cfg: dict)`; `decide(self, messages: list[dict], tools: list[dict], system: str) -> tuple[str, dict, dict]` — calls `ollama.chat(model=cfg["model"], messages=[{"role": "system", "content": system}] + <messages without "_page" keys>, tools=tools, options={"num_ctx": cfg["num_ctx"]})`; converts the response message to a plain dict (`model_dump()` when available); returns `(*parse_tool_call(raw), raw)`.
  - `make_backend(cfg: dict)` — `"ollama"` → `OllamaBackend(cfg)`; else `ValueError(f"Unknown browser agent backend: {name}")`.

- [ ] **Step 1: Write the failing tests** — `test_make_backend_unknown_raises` (`{"backend": "nope"}` → `ValueError`). `test_ollama_decide_uses_config(monkeypatch)`: `monkeypatch.setitem(sys.modules, "ollama", fake)` where `fake.chat(**kw)` records `kw` and returns `{"message": {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "read_page", "arguments": {}}}]}}`; assert result `[0] == "read_page"`, `kw["model"] == "qwen2.5:7b"`, `kw["options"] == {"num_ctx": 8192}`, `kw["messages"][0] == {"role": "system", "content": "SYS"}`, and no message in `kw["messages"]` has key `"_page"`.
- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run, expect PASS.**

---

### Task 4: Agent loop with safety gates

**Files:**
- Modify: `toboki/browser_agent.py`, `tests/test_browser_agent.py`

**Interfaces:**
- Consumes: Task 2 helpers; Task 3 `make_backend`, `SYSTEM_PROMPT`, `TOOLS`.
- Produces:
  - `PageTools` contract (implemented in Task 5 as `PlaywrightPage`, faked in tests): `open() -> None`, `close() -> None`, `closed: bool`, `snapshot() -> dict`, `goto(url: str) -> None`, `click(id: int) -> None`, `type_text(id: int, text: str, submit: bool) -> None`, `read_text() -> str`, `current_url() -> str`, `go_back() -> None`.
  - `class BrowserAgent: __init__(self, cfg: dict, ask, say, log, save_domain=None, backend=None, page_factory=None)` — `cfg` is `cfg["browser_agent"]`; `ask(str) -> bool`; `say(str)`; `log(str)`; `save_domain(host: str) -> None`; `page_factory(cfg) -> PageTools` (default `PlaywrightPage`, imported lazily).
  - `BrowserAgent.cancel: threading.Event`
  - `BrowserAgent.run(self, task: str, start_url: str | None = None) -> str`
  - `BrowserAgent.execute(self, name: str, args: dict) -> str`
  - `OLLAMA_DOWN = "I can't reach Ollama. Make sure it's running and the model {model} is pulled."`

Behaviour the tests pin:
- Allowlist `allow_domain(url) -> bool`: allowed list ∪ per-task set; else `ask("This wants to open {host}, which isn't on my list. Allow it for this task?")`; yes → add to per-task set, then `ask("Should I always allow {host}?")`; yes → `save_domain(host)`. Applied in `goto`, before `click` on an element with an `href`, and after every action on `current_url()` (on no → `go_back()` and `"Error: the user didn't allow {host}."`).
- Gate: `needs_confirmation` → `ask(question)`; no → `"Error: the user declined this action."`, page method not called.
- `type_text` into a `password` element → `"Error: I don't type passwords. Ask the user to say 'open Toboki browser' and log in."`, page method not called.
- Unknown id → `"Error: no element with id {id}. Use an id from the latest page snapshot."`
- Any exception from a page method → `"Error: {exc}"`.
- `page.closed` true at the top of a step → return `"The browser window was closed."`
- `cancel` set at the top of a step → return `"Stopped."`
- `ValueError` from `decide` → tool message `"Error: {exc}. Call exactly one tool."`, step consumed.
- `ConnectionError`, or any exception whose class name contains `"Connect"` (httpx), from `decide` or backend construction → return `OLLAMA_DOWN.format(model=cfg["model"])`.
- Out of steps → `"I ran out of steps before finishing."`
- After each step, rewrite the JSON log (`cfg.get("_log_dir")` overrides `DATA_DIR / "browser_logs"` for tests); step args go through `redact`.
- `page.close()` always called (`finally`).

- [ ] **Step 1: Write the failing tests** with a `FakePage` (records `gotos`, `clicks`, `typed`; settable `elements`, `url`, `closed`, `raise_on`) and `ScriptedBackend(steps: list[tuple[str, dict]])` that records the messages it saw:
  - `test_finish_returns_answer` — `[("finish", {"answer": "42"})]` → `run("q") == "42"` and the page was closed.
  - `test_declined_confirmation_skips_click` — element label `"Delete account"`, `ask` → False → `page.clicks == []`; next backend turn contains `"Error: the user declined this action."`.
  - `test_password_typing_refused` — `page.typed == []`, error text returned.
  - `test_offlist_goto_asks_and_saves` — `ask` answers `[True, True]` → `saved == ["example.com"]`, `page.gotos == ["https://example.com"]`.
  - `test_offlist_goto_denied` — `ask` → False → `page.gotos == []`, error text.
  - `test_unknown_id_returns_error`.
  - `test_tool_exception_becomes_error_text` — `raise_on={"click": RuntimeError("boom")}` → `"Error: boom"`.
  - `test_closed_window_stops` — `closed = True` → `"The browser window was closed."`, backend called 0 times.
  - `test_cancel_stops` — `agent.cancel.set()` first → `"Stopped."`.
  - `test_max_steps` — `max_steps=2`, backend always `read_page` → `"I ran out of steps before finishing."`, 2 decide calls.
  - `test_backend_connection_error_message` — backend raises `ConnectionError` → `OLLAMA_DOWN.format(model="qwen2.5:7b")`.
  - `test_log_written_and_redacted(tmp_path)` — after a run that attempts `type_text` into a password element with `"hunter2"`, the one JSON file in `tmp_path` parses and doesn't contain `"hunter2"`.
- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement `BrowserAgent`.** Each step appends `{"role": "user", "content": "<page_snapshot>\n…\n</page_snapshot>", "_page": True}`; `read_page` results are tagged `"_page": True` and wrapped in `<page_text>…</page_text>`. Call `trim_history` before every `decide`. Log each step via `log(f"step {n}: {name} {args}")` (redacted).
- [ ] **Step 4: Run, expect PASS.**

---

### Task 5: Playwright layer, first-run install, manual test

**Files:**
- Modify: `toboki/browser_agent.py`
- Create: `tests/manual_browser_run.py`, `tests/fixtures/agent_test.html`

**Interfaces:**
- Produces:
  - `PROFILE_DIR = DATA_DIR / "browser_profile"`
  - `class PlaywrightPage(cfg: dict, say=print)` implementing the `PageTools` contract.
  - `ensure_chromium(pw, say) -> None` — the spec's "First-run Chromium install"; check `compute_driver_executable()`'s return shape in the installed Playwright first.
  - `open_profile_window(say) -> None` — blocking; launches the persistent profile headful on `about:blank` and returns when the user closes it.

- [ ] **Step 1: Implement `PlaywrightPage`.** `open()`: `sync_playwright().start()`, `ensure_chromium`, `chromium.launch_persistent_context(str(PROFILE_DIR), headless=cfg["headless"])`, reuse its first page. `snapshot()`: one `page.evaluate` with the spec's perception JS (never read `.value` of password inputs); retry once on "Execution context was destroyed". `click`: `page.click(f'[data-agent-id="{id}"]', timeout=5000)` then `wait_for_load_state("domcontentloaded", timeout=5000)`, ignoring that timeout. `closed`: true after the context's `close` event or when `page.is_closed()`.
- [ ] **Step 2: Write the fixture** — a search `<form>` (input `name=q`, submit button "Search") whose JS handler shows "The answer is 42"; a password field; a "Delete account" button; a link to `https://example.com`.
- [ ] **Step 3: Write `tests/manual_browser_run.py`** — serves `tests/fixtures` with `http.server` on `127.0.0.1:8765` in a thread; `cfg = {**DEFAULT_CONFIG["browser_agent"], "allowed_domains": ["127.0.0.1"]}`; `ask = lambda q: input(q + " [y/N] ").lower().startswith("y")`; runs `BrowserAgent(cfg, ask, print, print).run("Search for the answer on this page and tell me what it is", "http://127.0.0.1:8765/agent_test.html")` and prints the result. (Not collected by pytest.)
- [ ] **Step 4: Run it** — `python tests/manual_browser_run.py`. Expected: Chromium opens, the console asks to confirm the "Search" submit, the printed answer contains `42`. If Ollama or the model is missing, report that rather than claim it ran.

---

### Task 6: VoiceBot integration

**Files:**
- Modify: `toboki/core.py`
- Modify: `toboki/webapp.py` (`quit`: call `self.bot.stop_browsing()` before `self.bot.running = False`)
- Create: `tests/test_routing.py`

**Interfaces:**
- Consumes: `BrowserAgent`, `parse_browse`, `open_profile_window` (imported inside methods); `save_config` from `toboki.config`.
- Produces on `VoiceBot`:
  - attrs `agent_questions: queue.Queue`, `agent_thread`, `agent_cancel: threading.Event`, `login_thread`
  - `is_browsing` (property)
  - `ask_owner(self, question: str, timeout: float = 20) -> bool`
  - `service_question(self) -> bool` — pops one pending question, `say`s it, answers with `confirm_strict()`; True if one was serviced.
  - `answer_typed(self, text: str) -> bool` — if a question is pending, answers it from typed text (yes-words regex from `confirm()`) and returns True.
  - `confirm_strict(self) -> bool`
  - `start_browser_task(self, task: str, start_url: str | None = None) -> None`
  - `stop_browsing(self) -> None`
  - `cmd_browse`, `cmd_stop_browsing`, `cmd_open_agent_browser`
  - New patterns at the **top** of `self.commands`, in order: `r"^open (?:the )?toboki browser$"`, `r"^(?:stop browsing|cancel(?: browsing| that| the task)?)$"`, `r"^(?:browse to|browse) (.+)|^on the web,? (.+)"`.

Behaviour:
- `run()`: if `self.typed` and `answer_typed(self.typed[0])` → pop and `continue`; else existing typed handling. Then paused check, then `if self.service_question(): continue`, then listen.
- `confirm_strict`: like `confirm()`, but when the voice lock is active (`auth` enrolled and `cfg["voice_lock"]`) it requires `owner_check() is True`; on `None` says "I couldn't verify your voice. Say 'yes, go ahead'." and listens once more; still not True → False.
- `handle()` fallback exactly as the spec's pseudocode. `cmd_help` appends "and do tasks on the web for you".
- `start_browser_task`: says "On it."; agent gets `ask=self.ask_owner`, `say=self.say`, `log=lambda t: self.ui.log("agent", t)`, `save_domain` that appends to `cfg["browser_agent"]["allowed_domains"]` and calls `save_config(self.cfg)`; `agent.cancel = self.agent_cancel`; the thread speaks the result unless it is `"Stopped."`; any exception → `ui.log("system", ...)` and "The browser task failed: {exc}".
- Busy / disabled / login-window-open copy exactly as in the spec.

- [ ] **Step 1: Write the failing tests**

```python
import copy, re, threading, time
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
    ("on the web, search for cheap flights", "cmd_browse"),
    ("stop browsing", "cmd_stop_browsing"), ("cancel", "cmd_stop_browsing"),
    ("open toboki browser", "cmd_open_agent_browser"),
    ("open github", "cmd_open"), ("search for cats", "cmd_search"),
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
    b = bot(); b.confirm_strict = lambda: True
    t, out = ask_in_thread(b, 5)
    while not b.service_question(): time.sleep(0.01)
    t.join(); assert out == [True]

def test_ask_owner_times_out_false():
    assert bot().ask_owner("ok?", timeout=0.2) is False

def test_ask_owner_returns_false_on_cancel():
    b = bot(); t, out = ask_in_thread(b, 20)
    b.agent_cancel.set(); t.join(timeout=2)
    assert out == [False]

def test_typed_answer():
    b = bot(); t, out = ask_in_thread(b, 5)
    while not b.answer_typed("yes"): time.sleep(0.01)
    t.join(); assert out == [True]

def test_browse_rejected_while_busy():
    b = bot(); said = []; b.say = said.append
    b.agent_thread = threading.Thread(target=time.sleep, args=(0.5,)); b.agent_thread.start()
    b.handle("browse to github and do x")
    assert "already working on a browser task" in said[-1]
```

- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement.** Queue items `(question, threading.Event(), [])`; `ask_owner` waits in 0.2 s slices, checking `agent_cancel`.
- [ ] **Step 4: Run the full suite, expect PASS** — `python -m pytest tests -q`.

---

### Task 7: Packaging

**Files:**
- Modify: `Toboki.spec` — `tmp_ret = collect_all('playwright')` merged into `datas`/`binaries`/`hiddenimports` the same way as `webview`; `hiddenimports += ['ollama']`.
- Modify: `build.ps1` — add `--collect-all playwright --hidden-import ollama` to the PyInstaller line.
- `installer.iss` — no change.

- [ ] **Step 1: Make both edits.**
- [ ] **Step 2: Verify** — `python -c "import ast; ast.parse(open('Toboki.spec').read())"` exits 0. A full `build.ps1` run is optional (slow); if run, `dist\Toboki\_internal\playwright\driver\` exists.

---

### Task 8: Final check

- [ ] **Step 1:** `python -m pytest tests -q` → all pass.
- [ ] **Step 2:** `grep -nE "^(import|from) (playwright|ollama|ctypes|speech_recognition)|toboki.core" toboki/browser_agent.py` → no output.
- [ ] **Step 3:** `git status` and `git diff --stat`; include both in the summary. No commit.
- [ ] **Step 4:** Summary: files changed, how to run tests, how to try by voice ("Toboki, open Toboki browser" → log in → close → "Toboki, browse to github and tell me what's trending"), installer note (profile and `ms-playwright` left on uninstall), open decision (model), risks from the spec.
