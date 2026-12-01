"""
The assistant's brain: listens, checks the wake word and voice lock,
matches commands and carries them out. UI-agnostic - it reports what it is
doing through the `ui` callbacks so the desktop window can show it.
"""

import ctypes
import datetime
import os
import random
import re
import subprocess
import threading
import time
import urllib.parse
import webbrowser
from pathlib import Path

import psutil
import speech_recognition as sr

from .paths import SCREENSHOT_DIR

JOKES = [
    "Why do programmers prefer dark mode? Because light attracts bugs.",
    "I told my computer I needed a break. It said: no problem, I'll go to sleep.",
    "There are ten kinds of people: those who understand binary, and those who don't.",
    "I would tell you a UDP joke, but you might not get it.",
    "I'm not saying I'm perfect. I'm saying I was built that way.",
]

YES = re.compile(r"\b(yes|yeah|yep|sure|do it|confirm|ok|okay|affirmative)\b")
STOP = re.compile(r"\b(stop browsing|cancel)\b")


class UI:
    """Callbacks the bot uses to talk to whatever front-end is attached."""
    def log(self, who: str, text: str) -> None: print(f"{who}: {text}")
    def state(self, name: str) -> None: pass
    def confirm_ui(self) -> None: pass


# --------------------------------------------------------------------------- #
# Microphone
# --------------------------------------------------------------------------- #
class Listener:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.recognizer = sr.Recognizer()
        self.recognizer.dynamic_energy_threshold = True
        self.recognizer.pause_threshold = 0.7
        self.mic_lock = threading.Lock()
        self.mic = sr.Microphone(device_index=cfg.get("mic_index"))

    def calibrate(self) -> None:
        with self.mic_lock, self.mic as source:
            self.recognizer.adjust_for_ambient_noise(source, duration=1.2)

    def record(self, timeout=None, phrase_time_limit=None):
        with self.mic_lock, self.mic as source:
            try:
                return self.recognizer.listen(
                    source,
                    timeout=timeout if timeout is not None else self.cfg["listen_timeout"],
                    phrase_time_limit=phrase_time_limit or self.cfg["phrase_time_limit"],
                )
            except sr.WaitTimeoutError:
                return None

    def transcribe(self, audio) -> str:
        try:
            return self.recognizer.recognize_google(audio, language=self.cfg["language"]).lower()
        except sr.UnknownValueError:
            return ""


# --------------------------------------------------------------------------- #
# Windows helpers
# --------------------------------------------------------------------------- #
VK = {"vol_up": 0xAF, "vol_down": 0xAE, "mute": 0xAD, "next": 0xB0, "prev": 0xB1, "play_pause": 0xB3}


def press_key(vk: int, times: int = 1) -> None:
    for _ in range(times):
        ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
        ctypes.windll.user32.keybd_event(vk, 0, 2, 0)
        time.sleep(0.02)


def launch(target: str) -> None:
    if target.endswith(":") or Path(target).exists():
        os.startfile(target)
    else:
        subprocess.Popen(f'start "" "{target}"', shell=True,
                         creationflags=subprocess.CREATE_NO_WINDOW)


# --------------------------------------------------------------------------- #
# The bot
# --------------------------------------------------------------------------- #
class VoiceBot:
    def __init__(self, cfg: dict, voice, ui: UI, listener: Listener | None):
        self.cfg = cfg
        self.voice = voice
        self.ui = ui
        self.listener = listener
        self.auth = None                  # set by the app once the voice lock model loads
        self.last_audio = None
        self.running = True
        self.paused = threading.Event()
        self.idle = threading.Event()     # set while paused and not touching the mic
        self.typed = []                   # commands typed in the window
        self.on_exit = lambda: None
        self.agent_questions = []              # pending questions from the agent thread (dicts)
        self._questions_lock = threading.Lock()
        self.agent_thread = None
        self.agent_cancel = threading.Event()
        self.login_thread = None

        self.commands = [
            # Browser agent first, anchored at the start: "browse to github and find the
            # help page" would otherwise hit the help / open / search patterns below.
            (r"^open (?:the )?toboki browser$", self.cmd_open_agent_browser),
            (r"^(?:stop browsing|cancel(?: browsing| that| the task)?)$", self.cmd_stop_browsing),
            (r"^(?:browse to|browse) (.+)|^on the web,? (.+)", self.cmd_browse),
            (r"\b(exit|quit|goodbye|shut yourself down|go offline)\b", self.cmd_exit),
            (r"\b(help|what can you do)\b", self.cmd_help),
            (r"search youtube for (.+)|youtube search (.+)|play (.+) on youtube", self.cmd_youtube),
            (r"(?:search|google|look up)(?: for)? (.+)", self.cmd_search),
            (r"^type (.+)", self.cmd_type),
            (r"(?:open|launch|start|run) (.+)", self.cmd_open),
            (r"(?:close|kill) (.+)", self.cmd_close),
            (r"\b(time)\b", self.cmd_time),
            (r"\b(date|day is it|today)\b", self.cmd_date),
            (r"volume up|louder|increase (?:the )?volume", lambda m: self.cmd_volume("up")),
            (r"volume down|quieter|decrease (?:the )?volume|lower (?:the )?volume", lambda m: self.cmd_volume("down")),
            (r"\b(unmute|mute)\b", lambda m: self.cmd_volume("mute")),
            (r"next (?:song|track)", lambda m: press_key(VK["next"])),
            (r"previous (?:song|track)", lambda m: press_key(VK["prev"])),
            (r"\b(pause|resume|play music|play)\b", lambda m: press_key(VK["play_pause"])),
            (r"screenshot|screen shot", self.cmd_screenshot),
            (r"\b(battery)\b", self.cmd_battery),
            (r"\b(cpu|memory|ram|system status|diagnostics)\b", self.cmd_system),
            (r"lock (?:the )?(?:pc|computer|screen)", self.cmd_lock),
            (r"(?:shut ?down|turn off) (?:the )?(?:pc|computer)", lambda m: self.cmd_power("shut down")),
            (r"restart (?:the )?(?:pc|computer)", lambda m: self.cmd_power("restart")),
            (r"\bsleep\b", lambda m: self.cmd_power("sleep")),
            (r"\b(joke)\b", self.cmd_joke),
            (r"\b(hello|hi|hey)\b", lambda m: self.say("Hello. What do you need?")),
            (r"how are you", lambda m: self.say("All systems are running smoothly. Better than ever, actually.")),
            (r"your name|who are you", lambda m: self.say("I'm Toboki. I run this machine, for you.")),
        ]

    # ---------------- helpers ----------------
    @property
    def wake_words(self):
        return [self.cfg["wake_word"].lower()] + [w.lower() for w in self.cfg["wake_word_aliases"]]

    def say(self, text: str) -> None:
        self.ui.log("toboki", text)
        self.ui.state("speaking")
        try:
            self.voice.say(text)
        except Exception as exc:
            self.ui.log("system", f"Audio output failed: {exc}")
        self.ui.state("standby")

    def hear(self, timeout=None) -> str:
        """Record + transcribe one phrase. Remembers the audio for the voice lock."""
        if self.listener is None:                   # no microphone: typed commands only
            self.last_audio = None
            time.sleep(0.15)
            return ""
        audio = self.listener.record(timeout)
        self.last_audio = audio
        if audio is None:
            return ""
        self.ui.state("processing")
        try:
            text = self.listener.transcribe(audio)
        except sr.RequestError as exc:
            self.ui.log("system", f"Speech service unreachable - check your internet. ({exc})")
            time.sleep(3)
            text = ""
        self.ui.state("standby")
        return text

    def strip_wake_word(self, text: str):
        for word in self.wake_words:
            m = re.search(rf"\b{re.escape(word)}\b[\s,.!?]*(.*)", text)
            if m:
                return m.group(1).strip()
        return None

    def owner_check(self):
        """True owner / False someone else / None too short. True when the lock is off."""
        if (self.auth is None or not self.auth.enrolled or not self.cfg["voice_lock"]
                or self.last_audio is None):
            return True
        score = self.auth.score(self.last_audio)
        if score is None:
            return None
        ok = score >= self.auth.threshold
        self.ui.log("lock", f"voice match {score:.2f} / {self.auth.threshold:.2f} - "
                            f"{'owner' if ok else 'REJECTED'}")
        return ok

    def reject(self, verdict) -> None:
        self.ui.state("denied")
        if verdict is None:
            self.say("I couldn't verify your voice. Say the full command.")
        else:
            self.say("You're not my owner. I don't take orders from you.")

    def confirm(self) -> bool:
        self.ui.state("awake")
        answer = self.hear(timeout=6)
        if answer:
            self.ui.log("you", answer)
        if answer and self.owner_check() is False:
            self.say("That wasn't my owner's voice.")
            return False
        return bool(YES.search(answer or ""))

    def confirm_strict(self) -> bool:
        """confirm() for the browser agent: with the voice lock on, the reply must
        positively match the owner - a too-short 'yes' doesn't count."""
        lock_on = self.auth is not None and self.auth.enrolled and self.cfg["voice_lock"]
        for attempt in range(2):
            self.ui.state("awake")
            answer = self.hear(timeout=6)
            if self.typed:                       # typed in the window while listening: trusted
                text = self.typed.pop(0)
                self.ui.log("you", text)
                return self._reply(text)
            if answer:
                self.ui.log("you", answer)
            if answer and STOP.search(answer):   # "stop browsing" said as the answer
                return self._reply(answer)
            verdict = self.owner_check() if (answer and lock_on) else True
            if verdict is None and attempt == 0:
                self.say("I couldn't verify your voice. Say 'yes, go ahead'.")
                continue
            if verdict is not True:
                if verdict is False:
                    self.say("That wasn't my owner's voice.")
                return False
            return bool(YES.search(answer or ""))
        return False

    # ---------------- browser agent ----------------
    @property
    def is_browsing(self) -> bool:
        return self.agent_thread is not None and self.agent_thread.is_alive()

    def ask_owner(self, question: str, timeout: float = 20) -> bool:
        """Called on the agent thread. The main loop asks the question by voice, so
        only one thread ever touches the microphone. Unanswered = no."""
        item = {"q": question, "done": threading.Event(), "answer": False,
                "taken": False, "asked": None}
        with self._questions_lock:
            self.agent_questions.append(item)
        start = time.monotonic()
        while not item["done"].wait(0.2):
            if self.agent_cancel.is_set():
                item["done"].set()
                return False
            if item["taken"]:                    # owner is being asked right now: no timeout
                continue
            if time.monotonic() - (item["asked"] or start) > timeout:
                item["done"].set()               # a late reply is ignored
                return False
        return item["answer"]

    def _pending_question(self):
        with self._questions_lock:
            self.agent_questions = [q for q in self.agent_questions if not q["done"].is_set()]
            return self.agent_questions[0] if self.agent_questions else None

    def _reply(self, text: str) -> bool:
        """Typed or spoken reply to an agent question; 'stop browsing' cancels the task."""
        if STOP.search(text.lower()):
            self.stop_browsing()
            self.say("Stopping the browser task.")
            return False
        return bool(YES.search(text.lower()))

    def service_question(self) -> bool:
        item = self._pending_question()
        if item is None:
            return False
        if self.listener is None:                # no microphone: announce, wait for typing
            if item["asked"] is None:
                item["asked"] = time.monotonic()
                self.say(item["q"])
            return False
        item["taken"] = True
        self.say(item["q"])
        item["answer"] = self.confirm_strict()
        item["done"].set()
        return True

    def answer_typed(self, text: str) -> bool:
        """A pending agent question is answered by the next thing typed in the window."""
        item = self._pending_question()
        if item is None:
            return False
        self.ui.log("you", text)
        item["answer"] = self._reply(text)
        item["done"].set()
        return True

    def start_browser_task(self, task: str, start_url: str | None = None) -> None:
        from .browser_agent import BrowserAgent
        from .config import save_config
        ba = self.cfg["browser_agent"]

        def save_domain(host):
            if host not in ba["allowed_domains"]:
                ba["allowed_domains"].append(host)
                save_config(self.cfg)

        def work():
            agent = BrowserAgent(ba, ask=self.ask_owner, say=self.say,
                                 log=lambda t: self.ui.log("agent", t), save_domain=save_domain)
            agent.cancel = self.agent_cancel
            try:
                answer = agent.run(task, start_url)
            except Exception as exc:
                self.ui.log("system", f"Browser agent error: {exc!r}")
                answer = f"The browser task failed: {str(exc).splitlines()[0] if str(exc) else type(exc).__name__}."
            if answer != "Stopped.":             # "stop browsing" already said so
                self.say(answer)

        self.agent_cancel.clear()
        self.say("On it.")
        self.agent_thread = threading.Thread(target=work, daemon=True)
        self.agent_thread.start()

    def stop_browsing(self) -> None:
        self.agent_cancel.set()

    # ---------------- main loop ----------------
    def run(self) -> None:
        while self.running:
            if self.typed:
                entry = self.typed.pop(0)
                if not self.answer_typed(entry):
                    self.handle(entry)
                continue
            if self.paused.is_set():
                self.idle.set()
                self.ui.state("paused")
                time.sleep(0.15)
                continue
            self.idle.clear()
            if self.service_question():
                continue
            self.ui.state("standby")

            heard = self.hear(timeout=3)
            if not heard or not self.running:
                continue
            command = self.strip_wake_word(heard)
            if command is None:
                if self.cfg["require_wake_word"]:
                    continue
                command = heard
            self.ui.log("you", heard)

            verdict = self.owner_check()
            if verdict is False or (verdict is None and command):
                self.reject(verdict)
                continue

            if not command:
                self.say(random.choice(["Yes?", "I'm listening.", "Go ahead."]))
                self.ui.state("awake")
                command = self.hear(timeout=6)
                if not command:
                    continue
                self.ui.log("you", command)
                follow_up = self.owner_check()
                if follow_up is False or (follow_up is None and verdict is None):
                    self.reject(follow_up)
                    continue
            self.handle(command)
        self.idle.set()

    def handle(self, command: str) -> None:
        command = command.lower().strip()
        self.ui.state("processing")
        for pattern, handler in self.commands:
            m = re.search(pattern, command)
            if m:
                try:
                    handler(m)
                except Exception as exc:
                    self.ui.log("system", f"Error: {exc}")
                    self.say("Something went wrong with that.")
                self.ui.state("standby")
                return
        if self.cfg["browser_agent"]["enabled"] and not self.is_browsing:
            self.say(f"I don't know how to {command} yet. Should I try it in the browser?")
            if self.confirm():
                self.start_browser_task(command)
                self.ui.state("standby")
                return
            self.say("Should I search Google for it instead?")
        else:
            self.say(f"I don't know how to {command} yet. Should I search the web for it?")
        if self.confirm():
            webbrowser.open("https://www.google.com/search?q=" + urllib.parse.quote(command))
        self.ui.state("standby")

    @staticmethod
    def first_group(m):
        return next((g for g in m.groups() if g), "").strip()

    # ---------------- commands ----------------
    def cmd_exit(self, m):
        self.say("Going offline.")
        self.on_exit()

    def cmd_help(self, m):
        self.say("I can open and close apps and websites, search Google or YouTube, tell the time, "
                 "control volume and music, take screenshots, check battery and system status, "
                 "type for you, lock, sleep, restart or shut down this machine, "
                 "and do tasks on the web for you.")

    def cmd_browse(self, m):
        if not self.cfg["browser_agent"]["enabled"]:
            self.say("The browser agent is turned off in settings.")
        elif self.is_browsing:
            self.say("I'm already working on a browser task. Say stop browsing to cancel it.")
        elif self.login_thread is not None and self.login_thread.is_alive():
            self.say("Close the Toboki browser first.")
        else:
            from .browser_agent import parse_browse
            text = m.group(1) or m.group(2)
            if m.group(1):                         # "browse to <site> and <task>"
                task, start_url = parse_browse(text, self.cfg["websites"])
            else:                                  # "on the web, <task>"
                task, start_url = text.strip(), None
            self.start_browser_task(task, start_url)

    def cmd_stop_browsing(self, m):
        if self.is_browsing:
            self.stop_browsing()
            self.say("Stopping the browser task.")
        else:
            self.say("There's no browser task running.")

    def cmd_open_agent_browser(self, m):
        if self.is_browsing:
            self.say("I'm using that browser for a task right now. Say stop browsing first.")
            return
        if self.login_thread is not None and self.login_thread.is_alive():
            self.say("The Toboki browser is already open.")
            return
        from .browser_agent import open_profile_window

        def work():
            try:
                open_profile_window(self.say)
            except Exception as exc:
                self.ui.log("system", f"Toboki browser error: {exc!r}")
                self.say("I couldn't open the Toboki browser.")
        self.say("Log in to the sites you want me to use, then close the window.")
        self.login_thread = threading.Thread(target=work, daemon=True)
        self.login_thread.start()

    def cmd_time(self, m):
        self.say("It's " + datetime.datetime.now().strftime("%I:%M %p").lstrip("0") + ".")

    def cmd_date(self, m):
        self.say("Today is " + datetime.datetime.now().strftime("%A, %B %d, %Y") + ".")

    def cmd_search(self, m):
        q = self.first_group(m)
        self.say(f"Searching for {q}.")
        webbrowser.open("https://www.google.com/search?q=" + urllib.parse.quote(q))

    def cmd_youtube(self, m):
        q = self.first_group(m)
        self.say(f"Searching YouTube for {q}.")
        webbrowser.open("https://www.youtube.com/results?search_query=" + urllib.parse.quote(q))

    def cmd_open(self, m):
        name = self.first_group(m).removeprefix("the ").strip()
        apps, sites = self.cfg["apps"], self.cfg["websites"]
        if name in apps:
            self.say(f"Opening {name}.")
            launch(apps[name])
        elif name in sites:
            self.say(f"Opening {name}.")
            webbrowser.open(sites[name])
        elif re.fullmatch(r"[\w-]+(\.[\w-]+)+", name.replace(" dot ", ".")):
            site = name.replace(" dot ", ".")
            self.say(f"Opening {site}.")
            webbrowser.open("https://" + site)
        else:
            self.say(f"Trying to open {name}.")
            launch(name)

    def cmd_close(self, m):
        name = self.first_group(m).removeprefix("the ").strip()
        exe = Path(self.cfg["apps"].get(name, name)).stem.lower()
        killed = 0
        for proc in psutil.process_iter(["name"]):
            pname = (proc.info["name"] or "").lower().removesuffix(".exe")
            if pname in (exe, name.replace(" ", "")):
                try:
                    proc.terminate()
                    killed += 1
                except psutil.Error:
                    pass
        self.say(f"Closed {name}." if killed else f"{name} isn't running.")

    def cmd_volume(self, action):
        if action == "up":
            press_key(VK["vol_up"], 5)
        elif action == "down":
            press_key(VK["vol_down"], 5)
        else:
            press_key(VK["mute"])

    def cmd_screenshot(self, m):
        from PIL import ImageGrab
        SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
        path = SCREENSHOT_DIR / datetime.datetime.now().strftime("screenshot_%Y-%m-%d_%H-%M-%S.png")
        ImageGrab.grab(all_screens=True).save(path)
        self.ui.log("system", f"Saved {path}")
        self.say("Screenshot saved.")

    def cmd_battery(self, m):
        b = psutil.sensors_battery()
        if b is None:
            self.say("This machine has no battery. It runs on wall power.")
        else:
            self.say(f"Battery at {b.percent:.0f} percent, {'charging' if b.power_plugged else 'on battery'}.")

    def cmd_system(self, m):
        cpu = psutil.cpu_percent(interval=0.5)
        ram = psutil.virtual_memory().percent
        self.say(f"CPU at {cpu:.0f} percent. Memory at {ram:.0f} percent.")

    def cmd_lock(self, m):
        self.say("Locking the system.")
        ctypes.windll.user32.LockWorkStation()

    def cmd_power(self, action):
        self.say(f"Are you sure you want me to {action} the computer?")
        if not self.confirm():
            self.say("Cancelled.")
            return
        self.say(f"Understood. {action.capitalize()} in five seconds.")
        flags = subprocess.CREATE_NO_WINDOW
        if action == "shut down":
            subprocess.Popen("shutdown /s /t 5", shell=True, creationflags=flags)
        elif action == "restart":
            subprocess.Popen("shutdown /r /t 5", shell=True, creationflags=flags)
        else:
            subprocess.Popen("rundll32.exe powrprof.dll,SetSuspendState 0,1,0", shell=True, creationflags=flags)

    def cmd_type(self, m):
        text = self.first_group(m)
        subprocess.run(["powershell", "-NoProfile", "-Command", "$input | Set-Clipboard"],
                       input=text, text=True, check=False, creationflags=subprocess.CREATE_NO_WINDOW)
        time.sleep(0.4)
        u = ctypes.windll.user32
        u.keybd_event(0x11, 0, 0, 0); u.keybd_event(0x56, 0, 0, 0)
        u.keybd_event(0x56, 0, 2, 0); u.keybd_event(0x11, 0, 2, 0)

    def cmd_joke(self, m):
        self.say(random.choice(JOKES))
