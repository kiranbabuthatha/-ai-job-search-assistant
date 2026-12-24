"""The language models this app can use. Pick one in config.yaml under llm > provider.

  claude_code   Claude Code with your Claude login (Pro, Max, ...). No API key, no extra cost
  anthropic     Claude API                                  pip install anthropic
  openai, gemini, mistral, groq, openrouter, deepseek       API key in .env
  ollama, lmstudio                                          models on your own computer, free
  custom        any other service with an OpenAI-style API  base_url in config.yaml
  command       any command-line tool that reads the prompt from standard input and prints the answer

Every provider returns (answer, usage). answer is a dict, or text that llm.py turns into checked JSON.
usage is a list of (model, input tokens, cached input tokens, output tokens).
"""
import glob
import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import time

import requests


class LimitReached(Exception):
    """The usage limit is reached. Unfinished work waits for the next run."""


class LLMError(Exception):
    pass


class LLMSetup(LLMError):
    """Something only you can fix: a missing key, an unknown model, a program that is not running."""


HTTP = {  # name: (address, name of the API key in .env)
    "openai": ("https://api.openai.com/v1", "OPENAI_API_KEY"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY"),
    "mistral": ("https://api.mistral.ai/v1", "MISTRAL_API_KEY"),
    "groq": ("https://api.groq.com/openai/v1", "GROQ_API_KEY"),
    "openrouter": ("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY"),
    "deepseek": ("https://api.deepseek.com", "DEEPSEEK_API_KEY"),
    "lmstudio": ("http://localhost:1234/v1", ""),
    "custom": ("", "LLM_API_KEY"),
}
WEB_SEARCH = {"claude_code", "anthropic"}                   # the others skip the two web search steps


def in_words(schema):
    return f"\n\nAnswer with one JSON object only, no other text. It must match this JSON schema:\n{json.dumps(schema)}"


# Claude Code ----------------------------------------------------------------------
def find_claude():
    path = shutil.which("claude")
    if path:
        return path
    spots = [os.path.expanduser("~/.local/bin/claude"), "/opt/homebrew/bin/claude", "/usr/local/bin/claude"]
    spots += sorted(glob.glob(os.path.expanduser("~/.nvm/versions/node/*/bin/claude")), reverse=True)
    for p in spots:
        if os.path.exists(p):
            return p
    raise LLMSetup("Claude Code is not installed: https://code.claude.com/docs")


def claude_code(cfg, model, system, prompt, schema, web_search, timeout):
    """Headless Claude Code on your own login. Tools, plugins, settings and project files are switched off, so a call only
    contains our prompt. API keys are removed from the environment, so a run can never be billed to an API account."""
    exe = find_claude()
    cmd = [exe, "-p", "--model", model, "--system-prompt", system, "--tools", "WebSearch" if web_search else "",
           "--strict-mcp-config", "--setting-sources", "", "--disable-slash-commands", "--no-session-persistence",
           "--output-format", "json", "--json-schema", json.dumps(schema)] + (["--allowedTools", "WebSearch"] if web_search else [])
    env = {k: v for k, v in os.environ.items() if not k.startswith("ANTHROPIC_") and k != "CLAUDECODE"}
    env["PATH"] = os.path.dirname(exe) + ":" + env.get("PATH", "/usr/bin:/bin")
    with tempfile.TemporaryDirectory() as empty:            # empty folder: no CLAUDE.md or project files
        p = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=timeout, cwd=empty, env=env)
    try:
        out = json.loads(p.stdout)
        out = out[-1] if isinstance(out, list) else out
    except json.JSONDecodeError:
        raise LLMError(f"no JSON from Claude: {(p.stdout or p.stderr)[:300]}")
    usage = [(name, u["inputTokens"] + u["cacheCreationInputTokens"], u["cacheReadInputTokens"], u["outputTokens"]) for name, u in (out.get("modelUsage") or {}).items()]
    if out.get("is_error") or not out.get("structured_output"):
        message = str(out.get("result"))[:300]
        if re.search(r"limit|quota|resets", message, re.I):
            raise LimitReached(message)
        raise LLMError(message)
    return out["structured_output"], usage


# Claude API -----------------------------------------------------------------------
def anthropic_api(cfg, model, system, prompt, schema, web_search, timeout):
    try:
        import anthropic
    except ImportError:
        raise LLMSetup("The Claude API needs one more package: pip install anthropic")
    ask = {"model": model, "max_tokens": 16000, "system": system}
    if web_search:                                          # answers with sources cannot be combined with a fixed schema
        ask["tools"] = [{"type": "web_search_20260318", "name": "web_search", "max_uses": 10}]
        prompt += in_words(schema)
    else:
        ask["output_config"] = {"format": {"type": "json_schema", "schema": schema}}
    messages, usage = [{"role": "user", "content": prompt}], []
    try:
        client = anthropic.Anthropic(timeout=timeout, **({"base_url": cfg["base_url"]} if cfg.get("base_url") else {}))
        for _ in range(5):
            r = client.messages.create(messages=messages, **ask)
            u = r.usage
            usage.append((model, u.input_tokens + (u.cache_creation_input_tokens or 0), u.cache_read_input_tokens or 0, u.output_tokens))
            if r.stop_reason != "pause_turn":
                break
            messages.append({"role": "assistant", "content": r.content})      # a long search continues where it stopped
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as e:
        raise LLMSetup(f"The Claude API refused the login: {e.message}")
    except anthropic.NotFoundError:
        raise LLMSetup(f"The Claude API does not know the model '{model}'")
    except anthropic.RateLimitError as e:
        raise LimitReached(e.message)
    except anthropic.APIStatusError as e:
        raise (LimitReached if "credit balance" in str(e.message) else LLMError)(f"Claude API: {e.message}")
    except anthropic.APIConnectionError as e:
        raise LLMError(f"Claude API not reachable: {e}")
    except anthropic.AnthropicError as e:                   # no key and no login found
        raise LLMSetup(f"Claude API: {e}")
    if r.stop_reason != "end_turn":
        raise LLMError(f"Claude API stopped early: {r.stop_reason}")
    return next((b.text for b in reversed(r.content) if b.type == "text"), ""), usage


# Everything with a web address ------------------------------------------------------
def post(url, body, key, timeout):
    """One request, repeated for short outages. A limit that stays for a minute ends the run cleanly."""
    for n in range(4):
        try:
            r = requests.post(url, json=body, headers={"Authorization": f"Bearer {key}"} if key else {}, timeout=timeout)
        except requests.ConnectionError:
            raise LLMSetup(f"Nothing answers at {url}. Is the program running, and is the address right?")
        except requests.Timeout:
            raise LLMError(f"no answer within {timeout} seconds")
        if r.status_code not in (429, 500, 502, 503, 504, 529) or "quota" in r.text or n == 3:
            return r
        wait = r.headers.get("Retry-After", "")
        time.sleep(min(int(wait) if wait.isdigit() else 5 * 3 ** n, 60))


def refused(r, url, model):
    text = r.text[:300]
    if r.status_code == 429 or r.status_code == 402:
        return LimitReached(text)
    if r.status_code in (401, 403):
        return LLMSetup(f"The API key was refused ({r.status_code}): {text}")
    if r.status_code == 404:
        return LLMSetup(f"Address or model not found: {url}, model '{model}': {text}")
    return LLMError(f"{r.status_code}: {text}")


MODES = {}      # address + model -> how strictly it can follow a schema, found out once per run


def openai_style(cfg, model, system, prompt, schema, web_search, timeout):
    address, key_name = HTTP[cfg["provider"]]
    address = (cfg.get("base_url") or address).rstrip("/")
    key_name = cfg.get("api_key_env") or key_name
    if not address:
        raise LLMSetup("Set llm > base_url in config.yaml")
    key = os.environ.get(key_name, "") if key_name else ""
    if key_name and not key and cfg["provider"] != "custom":
        raise LLMSetup(f"Put your key into .env: {key_name}=...")
    url, body = f"{address}/chat/completions", {"model": model, "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt + in_words(schema)}]}
    formats = [{"type": "json_schema", "json_schema": {"name": "answer", "strict": True, "schema": schema}}, {"type": "json_object"}, None]
    for n in range(MODES.get((address, model), 0), 3):      # not every service knows every format, so step down until one is accepted
        r = post(url, {**body, **({"response_format": formats[n]} if formats[n] else {})}, key, timeout)
        if r.status_code not in (400, 422) or n == 2:
            break
    if r.status_code != 200:
        raise refused(r, url, model)
    MODES[address, model] = n
    out = r.json()
    text, u = ((out.get("choices") or [{}])[0].get("message") or {}).get("content") or "", out.get("usage") or {}
    tokens = u.get("prompt_tokens") or 0
    if tokens and tokens < len(system + prompt) / 9:
        raise LLMSetup(f"The model only read {tokens} tokens of a longer text. Give it a larger context window (32,000 tokens or more)")
    cached = (u.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
    return text, [(model, tokens - cached, cached, u.get("completion_tokens") or 0)]


def ollama(cfg, model, system, prompt, schema, web_search, timeout):
    """Ollama's own API, because only there the context size can be set per request. Its default would cut long job posts.
    Thinking is off unless you set think: true, because it makes small computers many times slower."""
    address = (cfg.get("base_url") or "http://localhost:11434").rstrip("/").removesuffix("/v1")
    r = post(f"{address}/api/chat", {"model": model, "stream": False, "think": bool(cfg.get("think")), "format": schema, "options": {"num_ctx": cfg.get("context") or 32768, "temperature": 0.2},
                                     "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt + in_words(schema)}]}, "", timeout)
    if r.status_code != 200:
        raise refused(r, address, model)
    out = r.json()
    return out["message"]["content"], [(model, out.get("prompt_eval_count") or 0, 0, out.get("eval_count") or 0)]


# Any command-line tool ----------------------------------------------------------------
def command(cfg, model, system, prompt, schema, web_search, timeout):
    if not cfg.get("command"):
        raise LLMSetup("Set llm > command in config.yaml, for example: ollama run {model} --think=false --hidethinking")
    args = [a.replace("{model}", model) for a in shlex.split(cfg["command"])]      # a list, so nothing passes through a shell
    with tempfile.TemporaryDirectory() as empty:
        try:
            p = subprocess.run(args, input=f"{system}\n\n{prompt}{in_words(schema)}", capture_output=True, text=True, timeout=timeout, cwd=empty)
        except FileNotFoundError:
            raise LLMSetup(f"Program not found: {args[0]}")
    if p.returncode:
        message = (p.stderr or p.stdout)[-300:]
        raise (LimitReached if re.search(r"rate.?limit|quota|usage limit", message, re.I) else LLMError)(message)
    return p.stdout, [(model, 0, 0, 0)]


def find(name):
    if name in HTTP:
        return openai_style
    known = {"claude_code": claude_code, "anthropic": anthropic_api, "ollama": ollama, "command": command}
    if name not in known:
        raise LLMSetup(f"Unknown llm > provider '{name}'. Choose one of: {', '.join([*known, *HTTP])}")
    return known[name]
