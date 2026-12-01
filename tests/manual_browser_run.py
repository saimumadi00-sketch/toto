"""Manual end-to-end run: real Chromium + real Ollama against a local test page.

    python tests/manual_browser_run.py

Needs Ollama running with the configured model pulled. Every confirmation is
asked on the console. A temporary browser profile is used, so your Toboki
logins are untouched. Expected: you're asked to confirm the "Search" submit,
and the printed answer mentions 42.
"""
import functools
import http.server
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from toboki.browser_agent import BrowserAgent  # noqa: E402
from toboki.config import DEFAULT_CONFIG  # noqa: E402

PORT = 8765


def main():
    handler = functools.partial(http.server.SimpleHTTPRequestHandler,
                                directory=str(Path(__file__).parent / "fixtures"))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", PORT), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    cfg = {**DEFAULT_CONFIG["browser_agent"], "allowed_domains": ["127.0.0.1"],
           "_profile_dir": tempfile.mkdtemp(prefix="toboki-agent-")}
    agent = BrowserAgent(cfg, ask=lambda q: input(f"{q} [y/N] ").strip().lower().startswith("y"),
                         say=lambda t: print("SAY:", t), log=lambda t: print("LOG:", t))
    answer = agent.run("Search this page for the answer and tell me what it is.",
                       f"http://127.0.0.1:{PORT}/agent_test.html")
    print("\nANSWER:", answer)
    server.shutdown()


if __name__ == "__main__":
    main()
