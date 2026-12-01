from toboki.config import DEFAULT_CONFIG


def test_browser_agent_defaults():
    ba = DEFAULT_CONFIG["browser_agent"]
    assert ba == {"enabled": True, "headless": False, "backend": "ollama",
                  "model": "qwen2.5:7b", "num_ctx": 8192, "max_steps": 15,
                  "allowed_domains": ["google.com", "wikipedia.org", "github.com", "youtube.com"]}
