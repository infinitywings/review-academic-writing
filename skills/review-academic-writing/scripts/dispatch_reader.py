#!/usr/bin/env python3
"""Dispatch reader and auditor packets to a stateless model call and keep every byte.

Python standard library only. Three runtime adapters, selected with --runtime: `claude`
(the `claude -p` command with tools, MCP, and settings disabled; the default), `codex`
(the `codex exec` command with the user's config ignored, no saved thread, and a read-only
sandbox; a call in which the model ran any command is rejected), and `http` (one
OpenAI-compatible POST /v1/chat/completions request per call, described by a JSON file
given as --config; the API key comes from the environment variable the file names).
There is no built-in model: claude and codex need --model NAME, or --model default to use
the command's own configured default, so the person running the review chooses it.
Subcommands:

  prefix   build or take a prefix packet, dispatch it, run review_packets check-observation.
  prefix-batch
           dispatch every prefix entry of a checkpoint plan, several at a time (--jobs). The
           plan is the one a journal records (--journal) or, without a journal, a file
           (--plan, with the reader profile as --profile). Each packet ends right after its
           plan entry's anchor quote. The results are indexed in <events>/prefix-batch.json;
           a rerun keeps the readers that passed and calls only the others.
  masked   drive a masked_reader run to completion: packet, dispatch, record, repeat. With
           --recall-every N and --recall-questions, every N windows the reader also answers
           closed questions from its notes alone (a recall event; wrong and "I don't know"
           answers are recorded for the reconcile stage). With --until-complete the run is
           resumed in this process after a correctable stop; <run>/dispatch.pid names the
           process while it works.
  branch   issue one branch question from a recorded display event and record the answer.
  audit    run the independent fidelity audit for one proposed wording.
  challenge
           put recorded candidates to an independent challenger before the decisions stage.
  visual   send a prompt file, a packet, and one or more images (--image), and write the
           answer, one JSON object holding every --require key, to --out.

Every call writes <label>.prompt.txt, <label>.schema.json (when the call sends a response
schema), <label>.cli.json, <label>.response.raw, <label>.response.json (when parsable) and
<label>.provenance.json under the events directory. The provenance file lists the images
sent with the call (path, sha256, bytes, media type); the images are not copied. With --runtime http and "json_schema":
true in the config, the masked, audit, and challenge calls send their response shape as a
JSON Schema for constrained decoding; the claude and codex runtimes ignore it. A rejection that names the note budget, a quotation that is not exact text, a
response that is not one JSON object, or a response written in another language when the
input held only Latin-script text, keeps the original files, writes
<label>.invalid-reason.txt, and re-dispatches the same packet with one correction sentence
(labels b and c); after two corrections the command stops with a clear message. The
summary is printed and written as summary.json.

This program records what was sent and what came back. It cannot prove that the model
used nothing else; the isolation note in each provenance file says what the runtime
flags disable.
"""

from __future__ import annotations

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
import email.utils
import hashlib
import http.client
import json
import math
import os
from pathlib import Path
import re
import shutil
import ssl
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Union
import urllib.error
import urllib.parse
import urllib.request
import unicodedata
import warnings

sys.path.insert(0, str(Path(__file__).resolve().parent))
import masked_reader as mr  # noqa: E402
import review_packets as rp  # noqa: E402


PROMPTS_DIR = Path(__file__).resolve().parent.parent / "assets" / "prompts"
PROMPT_FILES = {"prefix": "prefix.txt", "masked": "masked.txt", "branch": "branch.txt", "audit": "fidelity-audit.txt", "challenge": "challenge.txt"}
SYSTEM_PROMPTS = {
    "reader": "You are the reader described in the user's message. Return only the JSON the message asks for, with no code fence and no commentary.",
    "auditor": "You are the auditor described in the user's message. Return only the JSON the message asks for, with no code fence and no commentary.",
    "challenger": "You are the checker described in the user's message. Return only the JSON the message asks for, with no code fence and no commentary.",
    "visual": "You are a careful reader who looks at the images supplied with the user's message and answers only from what is visible in them and in the packet. Return only the JSON the message asks for, with no code fence and no commentary.",
}
RUNTIME_FLAGS = ["-p", "--restricted", "--strict-mcp-config", "--tools", "", "--setting-sources", "", "--no-session-persistence", "--permission-prompts", "none"]
ISOLATION_NOTE = "claude -p --restricted --strict-mcp-config --tools '' --setting-sources '' : tools disabled by the runtime, MCP and settings skipped; not an OS sandbox"
HTTP_ISOLATION_NOTE = "bare chat-completions request with no tools; isolation by request content, not by sandbox"
CODEX_FLAGS = ["exec", "--ignore-user-config", "--ephemeral", "--sandbox", "read-only", "--skip-git-repo-check", "--json"]
CODEX_ISOLATION_NOTE = "codex exec --ignore-user-config --ephemeral --sandbox read-only : user config (MCP servers, plugins, skills) ignored, no thread saved, model-run commands sandboxed read-only; the shell tool stays available, so a call whose event stream shows any command execution is rejected; not an OS sandbox for the model's context"
CODEX_DEFAULT_TIMEOUT = 900.0
HTTP_CONFIG_KEYS = ("base_url", "model", "api_key_env", "temperature", "max_tokens", "json_mode", "json_schema", "timeout_seconds", "extra_headers", "retry_backoff_seconds", "price_per_token", "ca_file")
HTTP_ATTEMPTS = 3
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}
RETRY_AFTER_CAP_SECONDS = 60.0
# The model's own control tokens. A paper about reasoning models quotes <think> and </think>; sent as they are, the model
# reads them as markup, and when it quotes </think> back the server ends the reasoning there and cuts the answer in two.
# http requests carry look-alikes (‹think›) instead, and answers are mapped back, also from \u escapes, before anything
# reads them, so quotes still match the manuscript exactly. <label>.cli.json keeps the answer as the model wrote it.
CONTROL_TOKEN = re.compile(r"<(/?(?:think|tool_call|tool_response))>|<\|([a-z_]+)\|>")
LOOKALIKE_TOKEN = re.compile(r"(?:‹|\\u2039)(?:(/?(?:think|tool_call|tool_response))|\|([a-z_]+)\|)(?:›|\\u203[aA])")
CLAUDE_DEFAULT_TIMEOUT = 900.0
# With images the prompt goes to claude -p as one stream-json user message; the CLI accepts that input form only with
# stream-json output and --verbose (checked with one real call on 2026-12-12).
CLAUDE_STREAM_FLAGS = ["--input-format", "stream-json", "--output-format", "stream-json", "--verbose"]
# What the CLI answers in place of the model when the model was not shown the image.
CLAUDE_IMAGE_REFUSAL = "Image could not be processed"
MAX_IMAGES = 20
MAX_IMAGE_BYTES = 10 * 1024 * 1024
CLI_DEFAULT_MODEL = "default"
MODEL_REQUIRED = ("choose the reader and auditor model first: ask the user which model to use, then pass --model NAME, "
                  "or --model default to let the {cli} command use its own configured default.")
BUDGET_TARGET_FRACTION = 0.85
MAX_CORRECTIONS = 2
ATTEMPT_SUFFIXES = rp.ATTEMPT_SUFFIXES
BATCH_DEFAULT_JOBS = 4
BATCH_FORMS = ("prefix-batch takes its plan from a journal or from files. Give exactly one of the two forms: "
               "--journal J --index I, or --plan PLAN.json --profile PROFILE.json --index I.")
# A plan id becomes the label of its call files, so it must be a plain file-name stem.
FILE_LABEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
LOOKUP_STALL_LIMIT = 3
# masked --until-complete: automatic restarts after a stop whose cause was correctable (format,
# budget, anchor, language) but exhausted its two corrections; a helper rejection never restarts.
MASKED_DEFAULT_RESTARTS = 5
BUDGET_MESSAGE =re.compile(r"carry_memory has (\d+) (words|characters); limit is (\d+)")
ANCHOR_MESSAGE = re.compile(r"(?i)quote is not (?:exact text|an exact substring)")
# A memory note's since is bookkeeping the masked-reader helper checks; the message names the value to write.
SINCE_MESSAGE = re.compile(r"(?:Carried|New) note \S+ must (?:keep|have) since=\d+")
TYPOGRAPHY = str.maketrans({"\u201c": '"', "\u201d": '"', "\u201e": '"', "\u201f": '"', "\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201b": "'",
                            "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-", "\u2212": "-"})
# Quoting a formula, models drop its markup ($S ( I )$ written S(I)) or garble its commands in JSON (\ldots left out,
# \therefore read as a tab), so quote matching ignores LaTeX markup: $ _ ^ { }, \commands, and a tab, backspace or form
# feed with the letters after it. Newlines stay whitespace: extracted blocks contain real ones.
LATEX_MARKUP = re.compile(r"[$_^{}]|\\[A-Za-z]+|[\x08\x09\x0c][A-Za-z]*")
AUDIT_KEYS = {"candidate_id", "proposed_wording", "original", "verdict", "checks", "notes", "auditor"}
# Keys the controller fills in after the auditor answers; an auditor that echoes them is not refused.
AUDIT_CONTROLLER_KEYS = {"auditor", "audit_round", "hedges_in_original", "hedge_patterns"}
AUDIT_CHECKS = ("claim_strength", "quantifiers", "assumptions", "population", "measured_outcome", "time_horizon", "numerical_values", "uncertainty", "causal_vs_associative", "added_qualification")
AUDIT_VERDICTS = {"preserved", "changed", "undetermined"}
AUDIT_CHECK_VALUES = {"same", "changed", "not_applicable"}
# The hedge and condition phrases listed as hedges_in_original; the list lives in review_packets so
# that review_steps.py can require the same phrases in the recorded audit.
HEDGE_PATTERNS = rp.HEDGE_PATTERNS
CODE_FENCE = re.compile(r"\A\s*```(?:json)?\s*\n(.*?)\n\s*```\s*\Z", re.S)


class DispatchError(ValueError):
    """A usage or environment error; nothing was dispatched for it."""


class Failure(Exception):
    """Why an attempt was not accepted.

    kind is `budget` (the helper named the note budget; correctable), `anchor` (a quoted
    anchor is not exact text of its block; correctable), `format` (no single JSON object or
    wrong shape; correctable), `language` (text in another script although the input held
    none; correctable), or `rejected` (any other helper rejection; not re-dispatched).
    """

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_new(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("xb") as handle:
            handle.write(data)
    except FileExistsError as exc:
        raise DispatchError(f"Refusing to overwrite: {path}") from exc


def encoded(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


# ---------------------------------------------------------------- images


def media_type(head: bytes) -> str | None:
    """The image type named by a file's first bytes, or None."""
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    return None


def read_images(paths: list[Path] | None) -> list[dict[str, Any]]:
    """Each image as {path, sha256, bytes, media_type, data}; a DispatchError names the first one that cannot be sent."""
    paths = [Path(p) for p in paths or []]
    if len(paths) > MAX_IMAGES:
        raise DispatchError(f"{len(paths)} images given; one call takes at most {MAX_IMAGES}.")
    images: list[dict[str, Any]] = []
    for path in paths:
        try:
            size = path.stat().st_size
            if size > MAX_IMAGE_BYTES:
                raise DispatchError(f"Image {path} is {size} bytes; the limit is {MAX_IMAGE_BYTES} bytes (10 MB) per image.")
            data = path.read_bytes()
        except OSError as exc:
            raise DispatchError(f"Cannot read image {path}: {exc}") from exc
        kind = media_type(data[:12])
        if kind is None:
            raise DispatchError(f"{path} is not a PNG, JPEG, GIF, or WebP image (judged by its first bytes).")
        images.append({"path": str(path), "sha256": sha256_bytes(data), "bytes": len(data), "media_type": kind, "data": data})
    return images


# ---------------------------------------------------------------- runtime adapter


class ClaudeRuntime:
    """The local `claude -p` command with everything disabled.

    Both runtimes return the same shape from call(): started_at, seconds, record (written
    as <label>.cli.json), raw (the result bytes, written as <label>.response.raw), error
    (a transport or exit failure that makes the attempt unusable, or None), and provenance
    (runtime-specific fields merged into <label>.provenance.json; always holds session_id
    and cost_usd).
    """

    name = "claude"
    isolation = ISOLATION_NOTE

    def __init__(self, claude: str | None, model: str | None, effort: str | None, timeout: float) -> None:
        self.claude = claude or os.environ.get("CLAUDE_BIN") or shutil.which("claude")
        if not self.claude:
            raise DispatchError("claude executable not found; pass --claude or put claude on PATH.")
        if not model:
            raise DispatchError(MODEL_REQUIRED.format(cli="claude"))
        self.model = None if model == CLI_DEFAULT_MODEL else model
        self.effort = effort
        self.timeout = timeout

    def command(self, role: str, stream: bool = False) -> list[str]:
        command = [self.claude, *RUNTIME_FLAGS, "--system-prompt", SYSTEM_PROMPTS[role], *(CLAUDE_STREAM_FLAGS if stream else ["--output-format", "json"])]
        if self.model:
            command += ["--model", self.model]
        if self.effort:
            command += ["--effort", self.effort]
        return command

    def agent_id(self, session_id: str | None) -> str:
        return "claude-p-" + (session_id or "unknown")[:8]

    @staticmethod
    def stream_input(prompt: str, pictures: list[dict[str, Any]]) -> bytes:
        """One stream-json user message: the text block, then one image block per image, in order."""
        content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
        content += [{"type": "image", "source": {"type": "base64", "media_type": p["media_type"], "data": base64.b64encode(p["data"]).decode("ascii")}} for p in pictures]
        return (json.dumps({"type": "user", "message": {"role": "user", "content": content}, "parent_tool_use_id": None}, ensure_ascii=False) + "\n").encode("utf-8")

    @staticmethod
    def stream_result(stdout: bytes) -> dict[str, Any] | None:
        """The result event of a stream-json run, with the other events listed by type under stream_events; None without one."""
        result: dict[str, Any] | None = None
        others: list[dict[str, Any]] = []
        # Not splitlines(): it also breaks at U+2028 and U+0085, which JSON leaves unescaped inside a string.
        for line in stdout.decode("utf-8", "replace").split("\n"):
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            if event.get("type") == "result":
                result = event
            else:
                others.append({"type": event.get("type"), "subtype": event.get("subtype")})
        return None if result is None else {**result, "stream_events": others}

    def call(self, role: str, prompt: str, schema: dict[str, Any] | None = None, images: list[Path] | None = None) -> dict[str, Any]:
        """`schema` is accepted for a uniform interface and unused: claude -p has no constrained decoding."""
        pictures = read_images(images)
        command = self.command(role, stream=bool(pictures))
        sent = self.stream_input(prompt, pictures) if pictures else prompt.encode("utf-8")
        started_at = utc_now()
        clock = time.monotonic()
        try:
            run = subprocess.run(command, input=sent, capture_output=True, timeout=self.timeout)
            stdout, stderr, exit_code, timed_out = run.stdout, run.stderr, run.returncode, False
        except subprocess.TimeoutExpired as exc:
            stdout, stderr, exit_code, timed_out = exc.stdout or b"", exc.stderr or b"", None, True
        seconds = round(time.monotonic() - clock, 1)
        envelope: dict[str, Any] | None
        if pictures:
            envelope = self.stream_result(stdout)
        else:
            try:
                envelope = json.loads(stdout.decode("utf-8"))
                if not isinstance(envelope, dict):
                    envelope = None
            except ValueError:
                envelope = None
        if envelope is not None:
            record: dict[str, Any] = envelope
            result = envelope.get("result")
            raw = result.encode("utf-8") if isinstance(result, str) else encoded(result)
        else:
            record = {"error": "stdout held no result event" if pictures else "stdout was not a JSON envelope", "stdout": stdout.decode("utf-8", "replace")[-4000:]}
            raw = stdout
        usage = (envelope or {}).get("usage") or {}
        provenance = {
            "exit_code": exit_code,
            "command": command,
            "model_usage": sorted((envelope or {}).get("modelUsage") or {}),
            "session_id": (envelope or {}).get("session_id"),
            "cache_creation_input_tokens": usage.get("cache_creation_input_tokens"),
            "input_tokens": usage.get("input_tokens"),
            "output_tokens": usage.get("output_tokens"),
            "cost_usd": (envelope or {}).get("total_cost_usd"),
            "permission_denials": (envelope or {}).get("permission_denials", []),
            "stderr": stderr.decode("utf-8", "replace")[-4000:],
        }
        error = None if exit_code == 0 else f"claude exited with {exit_code}" + (" (timeout)" if timed_out else "")
        if error is None and pictures:
            if envelope is None:
                error = "claude printed no result event"
            elif envelope.get("is_error") or envelope.get("subtype") != "success":
                error = f"claude reported a failed turn (subtype {envelope.get('subtype')!r}, is_error {envelope.get('is_error')!r})"
            elif isinstance(envelope.get("result"), str) and CLAUDE_IMAGE_REFUSAL in envelope["result"]:
                error = f"claude answered {CLAUDE_IMAGE_REFUSAL!r}: the model did not see the image"
        return {"started_at": started_at, "seconds": seconds, "record": record, "raw": raw, "error": error, "provenance": provenance}


class CodexRuntime:
    """The local `codex exec` command with the user's configuration ignored.

    Codex has no system-prompt flag, so the role sentence is prepended to the prompt on
    stdin and recorded in provenance. The JSONL event stream gives the thread id, the
    last agent message (the result), token usage, and any command executions; a call
    with a command execution is returned as an error because the reader must not look
    anything up.
    """

    name = "codex"
    isolation = CODEX_ISOLATION_NOTE

    def __init__(self, codex: str | None, model: str | None, effort: str | None, timeout: float) -> None:
        self.codex = codex or os.environ.get("CODEX_BIN") or shutil.which("codex")
        if not self.codex:
            raise DispatchError("codex executable not found; pass --codex or put codex on PATH.")
        if not model:
            raise DispatchError(MODEL_REQUIRED.format(cli="codex"))
        self.model = None if model == CLI_DEFAULT_MODEL else model
        self.effort = effort
        self.timeout = timeout

    def command(self, images: list[str] = ()) -> list[str]:
        command = [self.codex, *CODEX_FLAGS]
        for image in images:
            command += ["-i", image]
        if self.model:
            command += ["--model", self.model]
        if self.effort:
            command += ["-c", "model_reasoning_effort=" + json.dumps(self.effort)]
        # -i takes any number of files, so the "-" that means "prompt on stdin" would be read as one more image;
        # "--" ends the options first.
        return command + (["--", "-"] if images else ["-"])

    def agent_id(self, session_id: str | None) -> str:
        return "codex-exec-" + (session_id or "unknown")[:8]

    @staticmethod
    def events(stdout: bytes) -> tuple[list[dict[str, Any]], list[str]]:
        events: list[dict[str, Any]] = []
        unparsed: list[str] = []
        for line in stdout.decode("utf-8", "replace").splitlines():
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except ValueError:
                unparsed.append(line[-400:])
                continue
            if isinstance(event, dict):
                events.append(event)
            else:
                unparsed.append(line[-400:])
        return events, unparsed

    def call(self, role: str, prompt: str, schema: dict[str, Any] | None = None, images: list[Path] | None = None) -> dict[str, Any]:
        """`schema` is accepted for a uniform interface and unused: codex exec has no constrained decoding."""
        command = self.command([p["path"] for p in read_images(images)])
        full_prompt = SYSTEM_PROMPTS[role] + "\n\n" + prompt
        started_at = utc_now()
        clock = time.monotonic()
        try:
            run = subprocess.run(command, input=full_prompt.encode("utf-8"), capture_output=True, timeout=self.timeout)
            stdout, stderr, exit_code, timed_out = run.stdout, run.stderr, run.returncode, False
        except subprocess.TimeoutExpired as exc:
            stdout, stderr, exit_code, timed_out = exc.stdout or b"", exc.stderr or b"", None, True
        seconds = round(time.monotonic() - clock, 1)
        events, unparsed = self.events(stdout)
        thread_id = None
        messages: list[str] = []
        commands: list[dict[str, Any]] = []
        errors: list[str] = []
        usage: dict[str, Any] = {}
        for event in events:
            kind = event.get("type")
            item = event.get("item") if isinstance(event.get("item"), dict) else {}
            if kind == "thread.started" and isinstance(event.get("thread_id"), str):
                thread_id = event["thread_id"]
            elif kind == "item.completed" and item.get("type") == "agent_message" and isinstance(item.get("text"), str):
                messages.append(item["text"])
            elif kind == "item.completed" and item.get("type") == "command_execution":
                commands.append({k: item.get(k) for k in ("command", "exit_code", "status")})
            elif kind == "item.completed" and item.get("type") == "error":
                errors.append(str(item.get("message")))
            elif kind == "turn.completed" and isinstance(event.get("usage"), dict):
                usage = event["usage"]
            elif kind == "turn.failed" or kind == "error":
                errors.append(json.dumps(event, ensure_ascii=False)[-400:])
        record: dict[str, Any] = {"events": events, "unparsed": unparsed, "stderr_tail": stderr.decode("utf-8", "replace")[-4000:]}
        raw = messages[-1].encode("utf-8") if messages else stdout
        error = None
        if exit_code != 0:
            error = f"codex exited with {exit_code}" + (" (timeout)" if timed_out else "")
        elif commands:
            error = f"codex ran {len(commands)} command(s); the call is rejected because the reader must not look anything up"
        elif not messages:
            error = "codex produced no agent_message event"
        provenance = {
            "exit_code": exit_code,
            "command": command,
            "system_prompt": SYSTEM_PROMPTS[role],
            "system_prompt_delivery": "prepended to the stdin prompt, separated by a blank line",
            "thread_id": thread_id,
            "session_id": thread_id,
            "model": self.model,
            "effort": self.effort,
            "agent_messages": len(messages),
            "command_executions": commands,
            "event_errors": errors,
            "usage": usage or None,
            "input_tokens": usage.get("input_tokens"),
            "cached_input_tokens": usage.get("cached_input_tokens"),
            "output_tokens": usage.get("output_tokens"),
            "reasoning_output_tokens": usage.get("reasoning_output_tokens"),
            "cost_usd": None,
            "stderr": stderr.decode("utf-8", "replace")[-4000:],
        }
        return {"started_at": started_at, "seconds": seconds, "record": record, "raw": raw, "error": error, "provenance": provenance, "rejected": bool(commands) and exit_code == 0}


def parse_retry_after(value: str | None) -> float | None:
    """Seconds named by a Retry-After header (delay-seconds or an HTTP date), or None."""
    if value is None:
        return None
    try:
        return max(0.0, float(value.strip()))
    except ValueError:
        pass
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=dt.timezone.utc)
    return max(0.0, (when - dt.datetime.now(dt.timezone.utc)).total_seconds())


def message_content(envelope: dict[str, Any]) -> tuple[str | None, Any]:
    """choices[0].message.content as text (string or text parts), plus finish_reason."""
    choices = envelope.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return None, None
    finish_reason = choices[0].get("finish_reason")
    message = choices[0].get("message")
    if not isinstance(message, dict):
        return None, finish_reason
    content = message.get("content")
    if isinstance(content, str):
        return content, finish_reason
    if isinstance(content, list):
        parts = [p["text"] for p in content if isinstance(p, dict) and isinstance(p.get("text"), str)]
        if parts:
            return "".join(parts), finish_reason
    return None, finish_reason


def shield(text: str) -> str:
    return CONTROL_TOKEN.sub(lambda m: f"‹{m.group(1)}›" if m.group(1) else f"‹|{m.group(2)}|›", text)


def unshield(text: str) -> tuple[str, int]:
    return LOOKALIKE_TOKEN.subn(lambda m: f"<{m.group(1)}>" if m.group(1) else f"<|{m.group(2)}|>", text)


def reasoned(envelope: dict[str, Any] | None) -> bool:
    """Whether the answer carries the model's reasoning (choices[0].message.reasoning_content or .reasoning)."""
    choices = (envelope or {}).get("choices")
    message = choices[0].get("message") if isinstance(choices, list) and choices and isinstance(choices[0], dict) else None
    return isinstance(message, dict) and any(isinstance(message.get(k), str) and message[k] for k in ("reasoning_content", "reasoning"))


def trailing_json_start(text: str) -> int | None:
    """Where the JSON object that ends the text begins, or None."""
    end = len(text.rstrip())
    decoder = json.JSONDecoder(strict=False)
    for start, char in enumerate(text):
        if char != "{":
            continue
        try:
            value, stop = decoder.raw_decode(text, start)
        except ValueError:
            continue
        if stop == end and isinstance(value, dict):
            return start
    return None


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse every redirect: following one would send the Authorization header elsewhere."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401 - urllib hook
        return None


def cleartext_key_warning(url: str, api_key: str | None) -> str | None:
    """A warning when an API key would travel over plain http to a host other than loopback."""
    parts = urllib.parse.urlsplit(url)
    if api_key and parts.scheme == "http" and (parts.hostname or "") not in LOOPBACK_HOSTS:
        return f"API key from the environment is sent in cleartext to {parts.hostname}: base_url uses http://; use https:// or keep the endpoint on this machine."
    return None


class HttpRuntime:
    """One OpenAI-compatible chat-completions request per call, with no tools.

    The config file names the endpoint, the model, the request parameters, and the
    environment variable that holds the API key. The key itself never comes from the file
    or the command line and is never written to any output file. Redirects are refused so
    the key cannot be forwarded to another origin.
    """

    name = "http"
    isolation = HTTP_ISOLATION_NOTE

    def __init__(self, config_path: Path, model: str | None, timeout: float | None) -> None:
        try:
            config = json.loads(config_path.read_text(encoding="utf-8"))
        except OSError as exc:
            raise DispatchError(f"Cannot read --config {config_path}: {exc}") from exc
        except ValueError as exc:
            raise DispatchError(f"--config {config_path} is not valid JSON: {exc}") from exc
        if not isinstance(config, dict):
            raise DispatchError(f"--config {config_path} must hold one JSON object.")
        if "api_key" in config:
            raise DispatchError("The config file must not hold an API key; name an environment variable in api_key_env and export the key there.")
        unknown = sorted(set(config) - set(HTTP_CONFIG_KEYS))
        if unknown:
            raise DispatchError(f"Unknown key(s) in --config: {', '.join(unknown)}. Allowed: {', '.join(HTTP_CONFIG_KEYS)}.")
        base_url = config.get("base_url")
        if not isinstance(base_url, str) or not base_url.startswith(("http://", "https://")):
            raise DispatchError("--config needs base_url, an http:// or https:// URL such as http://host:8000/v1.")
        self.base_url = base_url.rstrip("/")
        self.url = self.base_url if self.base_url.endswith("/chat/completions") else self.base_url + "/chat/completions"
        self.model = model or config.get("model")
        if not isinstance(self.model, str) or not self.model:
            raise DispatchError("--config needs model (a non-empty string), or pass --model.")
        self.api_key_env = config.get("api_key_env")
        self.api_key: str | None = None
        if self.api_key_env is not None:
            if not isinstance(self.api_key_env, str) or not self.api_key_env:
                raise DispatchError("api_key_env must be the name of an environment variable.")
            self.api_key = os.environ.get(self.api_key_env)
            if not self.api_key:
                raise DispatchError(f"Environment variable {self.api_key_env} (named by api_key_env in {config_path}) is not set; export the API key there. The key is never read from the config file or the command line.")
        self.temperature = config.get("temperature", 0)
        if isinstance(self.temperature, bool) or not isinstance(self.temperature, (int, float)):
            raise DispatchError("temperature must be a number.")
        self.max_tokens = config.get("max_tokens")
        if self.max_tokens is not None and (isinstance(self.max_tokens, bool) or not isinstance(self.max_tokens, int) or self.max_tokens <= 0):
            raise DispatchError("max_tokens must be a positive integer or absent.")
        self.json_mode = config.get("json_mode", False)
        if not isinstance(self.json_mode, bool):
            raise DispatchError("json_mode must be true or false.")
        self.json_schema = config.get("json_schema", False)
        if not isinstance(self.json_schema, bool):
            raise DispatchError("json_schema must be true or false.")
        configured_timeout = config.get("timeout_seconds", 300)
        if isinstance(configured_timeout, bool) or not isinstance(configured_timeout, (int, float)) or configured_timeout <= 0:
            raise DispatchError("timeout_seconds must be a positive number.")
        self.timeout = float(timeout if timeout is not None else configured_timeout)
        self.extra_headers = config.get("extra_headers") or {}
        if not isinstance(self.extra_headers, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in self.extra_headers.items()):
            raise DispatchError("extra_headers must map header names to strings.")
        if any(k.lower() == "authorization" for k in self.extra_headers):
            raise DispatchError("extra_headers must not set Authorization; name an environment variable in api_key_env instead.")
        self.backoff = config.get("retry_backoff_seconds", 1.0)
        if isinstance(self.backoff, bool) or not isinstance(self.backoff, (int, float)) or self.backoff < 0:
            raise DispatchError("retry_backoff_seconds must be a non-negative number.")
        self.prices = config.get("price_per_token")
        if self.prices is not None and (not isinstance(self.prices, dict) or set(self.prices) != {"input", "output"} or not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in self.prices.values())):
            raise DispatchError('price_per_token must be {"input": USD per input token, "output": USD per output token} or absent.')
        ca_file = config.get("ca_file")
        if ca_file is not None and not isinstance(ca_file, str):
            raise DispatchError("ca_file must be a path string or absent.")
        try:
            self.ssl_context = ssl.create_default_context(cafile=ca_file)
        except (OSError, ssl.SSLError) as exc:
            raise DispatchError(f"Cannot load ca_file {ca_file}: {exc}") from exc
        self.opener = urllib.request.build_opener(NoRedirect, urllib.request.HTTPSHandler(context=self.ssl_context))
        self.transport_warning = cleartext_key_warning(self.url, self.api_key)
        if self.transport_warning:
            print(f"warning: {self.transport_warning}", file=sys.stderr)

    def agent_id(self, session_id: str | None) -> str:
        short = session_id or "unknown"
        if short.startswith("chatcmpl-"):
            short = short[len("chatcmpl-"):]
        return "http-" + short[:12]

    def request_body(self, role: str, prompt: str, schema: dict[str, Any] | None = None, pictures: list[dict[str, Any]] = ()) -> dict[str, Any]:
        content: Any = shield(prompt)
        if pictures:
            content = [{"type": "text", "text": content}]
            content += [{"type": "image_url", "image_url": {"url": f"data:{p['media_type']};base64,{base64.b64encode(p['data']).decode('ascii')}"}} for p in pictures]
        body: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "system", "content": SYSTEM_PROMPTS[role]}, {"role": "user", "content": content}],
            "temperature": self.temperature,
        }
        if self.max_tokens is not None:
            body["max_tokens"] = self.max_tokens
        if schema is not None and self.json_schema:
            body["response_format"] = {"type": "json_schema", "json_schema": {"name": "response", "schema": schema, "strict": True}}
        elif self.json_mode:
            body["response_format"] = {"type": "json_object"}
        return body

    def headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept": "application/json", **self.extra_headers}
        if self.api_key:
            headers["Authorization"] = "Bearer " + self.api_key
        return headers

    def post(self, data: bytes) -> tuple[int, dict[str, str], bytes]:
        request = urllib.request.Request(self.url, data=data, headers=self.headers(), method="POST")
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                return response.status, {k.lower(): v for k, v in response.headers.items()}, response.read()
        except urllib.error.HTTPError as exc:
            return exc.code, {k.lower(): v for k, v in exc.headers.items()}, exc.read()

    def exchange(self, body: dict[str, Any]) -> dict[str, Any]:
        """Send one request, retrying 429, 5xx and connection failures: the outcome of the last attempt."""
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        attempts: list[dict[str, Any]] = []
        status: int | None = None
        headers: dict[str, str] = {}
        payload = b""
        for number in range(1, HTTP_ATTEMPTS + 1):
            attempt: dict[str, Any] = {"attempt": number, "started_at": utc_now(), "seconds": None, "status": None, "error": None, "retry_after": None, "waited_seconds": None}
            tick = time.monotonic()
            try:
                status, headers, payload = self.post(data)
            except (OSError, http.client.HTTPException) as exc:
                status, headers, payload = None, {}, b""
                attempt["error"] = f"{type(exc).__name__}: {exc}"
            attempt["seconds"] = round(time.monotonic() - tick, 1)
            attempt["status"] = status
            attempts.append(attempt)
            retryable = status is None or status == 429 or status >= 500
            if not retryable or number == HTTP_ATTEMPTS:
                break
            retry_after = parse_retry_after(headers.get("retry-after"))
            wait = self.backoff * 2 ** (number - 1) if retry_after is None else min(retry_after, RETRY_AFTER_CAP_SECONDS)
            attempt["retry_after"] = retry_after
            attempt["waited_seconds"] = wait
            time.sleep(wait)
        succeeded = status is not None and 200 <= status < 300
        error: str | None = None
        if not succeeded:
            error = (f"HTTP {status}" if status is not None else attempts[-1]["error"]) + (f" after {len(attempts)} attempts" if len(attempts) > 1 else "")
            if status is not None and 300 <= status < 400:
                error += " (redirect refused: the request is never resent to another location)"
        envelope: dict[str, Any] | None = None
        if succeeded:
            try:
                envelope = json.loads(payload.decode("utf-8"))
                if not isinstance(envelope, dict):
                    envelope = None
            except ValueError:
                envelope = None
            if envelope is None:
                error = "response body was not a chat-completions JSON object"
        content, finish_reason = message_content(envelope) if envelope is not None else (None, None)
        restored = 0
        if envelope is not None:
            record: dict[str, Any] = envelope
            if content is None:
                error = "response has no choices[0].message.content"
                raw = encoded(envelope)
            else:
                content, restored = unshield(content)
                raw = content.encode("utf-8")
        else:
            record = {"error": error, "status": status, "body": payload.decode("utf-8", "replace")[-4000:], "attempts": attempts}
            raw = payload
        usage = (envelope or {}).get("usage")
        return {"status": status, "attempts": attempts, "envelope": envelope, "record": record, "raw": raw, "content": content,
                "finish_reason": finish_reason, "restored": restored, "error": error, "usage": usage if isinstance(usage, dict) else None}

    def call(self, role: str, prompt: str, schema: dict[str, Any] | None = None, images: list[Path] | None = None) -> dict[str, Any]:
        pictures = read_images(images)
        # server/llm.py overrides request_body with the three-argument form, so the fourth is passed only when there are images.
        body = self.request_body(role, prompt, schema, pictures) if pictures else self.request_body(role, prompt, schema)
        started_at = utc_now()
        clock = time.monotonic()
        result = self.exchange(body)
        leaked = 0
        thinking_off: dict[str, Any] | None = None
        set_aside: dict[str, Any] | None = None
        # A reasoning model that writes </think> while it reasons (a paper about reasoning models can lead it to) makes the
        # server end the reasoning there: the rest of it lands in the answer, ahead of the JSON, or the answer holds no JSON.
        if "response_format" in body and reasoned(result["envelope"]):
            text = result["content"]
            if text is not None and parse_result(text)[0] is None and (start := trailing_json_start(text)) is not None:
                leaked = start
                result["raw"] = text[start:].encode("utf-8")
            elif text is None or parse_result(text)[0] is None:
                # Without reasoning the response format governs every token, so the answer is JSON.
                retry = self.exchange({**body, "chat_template_kwargs": {**body.get("chat_template_kwargs", {}), "enable_thinking": False}})
                accepted = retry["content"] is not None and parse_result(retry["content"])[0] is not None
                set_aside, result = (result, retry) if accepted else (retry, result)
                thinking_off = {"reason": "the answer was empty" if text is None else "the answer held no JSON object", "accepted": accepted,
                                "set_aside_status": set_aside["status"], "set_aside_attempts": set_aside["attempts"], "set_aside_response": set_aside["record"]}
        seconds = round(time.monotonic() - clock, 1)
        envelope, error, usage = result["envelope"], result["error"], result["usage"]
        spent = [r["usage"] or {} for r in (result, set_aside) if r is not None]
        input_tokens = sum(u.get("prompt_tokens") or 0 for u in spent) if usage is not None else None
        output_tokens = sum(u.get("completion_tokens") or 0 for u in spent) if usage is not None else None
        cost_usd = None
        if self.prices is not None and isinstance(input_tokens, int) and isinstance(output_tokens, int):
            cost_usd = round(input_tokens * self.prices["input"] + output_tokens * self.prices["output"], 6)
        response_id = (envelope or {}).get("id")
        provenance = {
            "base_url": self.base_url,
            "url": self.url,
            "model": self.model,
            "api_key_env": self.api_key_env,
            "request": {"temperature": self.temperature, "max_tokens": self.max_tokens, "response_format": recorded_format(body.get("response_format")), "timeout_seconds": self.timeout},
            "control_tokens": {"shielded": len(CONTROL_TOKEN.findall(prompt)), "restored": result["restored"]},
            "leaked_reasoning_chars": leaked,
            "thinking_off_retry": thinking_off,
            "transport_warning": self.transport_warning,
            "http_status": result["status"],
            "attempt_count": len(result["attempts"]),
            "attempts": result["attempts"],
            "response_id": response_id if isinstance(response_id, str) else None,
            "response_model": (envelope or {}).get("model"),
            "finish_reason": result["finish_reason"],
            "session_id": response_id if isinstance(response_id, str) else None,
            "usage": usage,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cost_usd": cost_usd,
            "error": error,
        }
        return {"started_at": started_at, "seconds": seconds, "record": result["record"], "raw": result["raw"], "error": error, "provenance": provenance}


Runtime = Union[ClaudeRuntime, CodexRuntime, HttpRuntime]


def recorded_format(response_format: dict[str, Any] | None) -> dict[str, Any] | None:
    """The response_format as provenance records it: a JSON schema by name and digest, since the caller saves the schema itself."""
    if not response_format or response_format.get("type") != "json_schema":
        return response_format
    spec = response_format["json_schema"]
    return {"type": "json_schema", "name": spec["name"], "schema_sha256": sha256_bytes(encoded(spec["schema"]))}


def parse_result(text: str) -> tuple[Any | None, str | None, bool]:
    """Parse the model's result as one JSON object; tolerate a surrounding code fence."""
    fenced = CODE_FENCE.match(text)
    body = fenced.group(1) if fenced else text
    try:
        # strict=False: a constrained decoder can let a raw tab or form feed into a string (a model writing \therefore or \frac with one backslash).
        value = json.loads(body, strict=False)
    except ValueError as exc:
        return None, f"{type(exc).__name__}: {exc}", fenced is not None
    if not isinstance(value, dict):
        return None, "the result is JSON but not a single object", fenced is not None
    return value, None, fenced is not None


# ---------------------------------------------------------------- events directory


class Events:
    """Writes one labeled file set per call and accumulates the summary."""

    def __init__(self, directory: Path, prompts_dir: Path) -> None:
        self.dir = directory
        self.dir.mkdir(parents=True, exist_ok=True)
        self.prompts_dir = prompts_dir
        self.calls: list[dict[str, Any]] = []
        # prefix-batch dispatches from several threads; the call list is the only state they share.
        self.calls_lock = threading.Lock()

    def generic_prompt(self, name: str) -> str:
        path = self.prompts_dir / PROMPT_FILES[name]
        if not path.is_file():
            raise DispatchError(f"Generic prompt not found: {path}")
        return path.read_text(encoding="utf-8").rstrip("\n")

    def path(self, label: str, suffix: str) -> Path:
        return self.dir / f"{label}.{suffix}"

    def dispatch(self, runtime: Runtime, role: str, label: str, generic: str, payload: bytes, packet_file: Path, note: str | None, corrects: str | None,
                 schema: dict[str, Any] | None = None, images: list[Path] | None = None) -> dict[str, Any]:
        pictures = [{k: p[k] for k in ("path", "sha256", "bytes", "media_type")} for p in read_images(images)]
        source = generic + ("\n\n" + note if note else "")
        prompt = source + "\n\n" + payload.decode("utf-8")
        write_new(self.path(label, "prompt.txt"), prompt.encode("utf-8"))
        if note:
            write_new(self.path(label, "prompt-source.txt"), (source + "\n").encode("utf-8"))
        if not getattr(runtime, "json_schema", False):
            schema = None  # only an http runtime configured with json_schema sends one; the others keep their file set
        if schema is not None:
            write_new(self.path(label, "schema.json"), encoded(schema))
        run = runtime.call(role, prompt, schema, images) if images else runtime.call(role, prompt, schema)
        write_new(self.path(label, "cli.json"), encoded(run["record"]))
        raw: bytes = run["raw"]
        write_new(self.path(label, "response.raw"), raw)
        parsed, parse_error, fence_stripped = parse_result(raw.decode("utf-8", "replace"))
        if run["error"]:
            parsed, parse_error = None, run["error"]
        response_path = self.path(label, "response.raw")
        if parsed is not None:
            write_new(self.path(label, "response.json"), encoded(parsed))
            if fence_stripped:
                response_path = self.path(label, "response.json")
        provenance = {
            "label": label,
            "corrects": corrects,
            "runtime": runtime.name,
            "started_at": run["started_at"],
            "seconds": run["seconds"],
            **run["provenance"],
            "packet_file": str(packet_file),
            "packet_sha256": sha256_bytes(packet_file.read_bytes()) if packet_file.is_file() else None,
            "prompt_sha256": sha256_bytes(prompt.encode("utf-8")),
            "images": pictures,
            "parse_error": parse_error,
            "fence_stripped": fence_stripped,
            "isolation": runtime.isolation,
        }
        write_new(self.path(label, "provenance.json"), encoded(provenance))
        call = {"label": label, "status": "pending", "seconds": run["seconds"], "cost_usd": provenance["cost_usd"], "session_id": provenance["session_id"], "exit_code": provenance.get("exit_code"), "parsed": parsed, "parse_error": parse_error, "response_path": response_path, "provenance": provenance, "rejected_by_runtime": bool(run.get("rejected"))}
        with self.calls_lock:
            self.calls.append(call)
        return call

    def invalid(self, label: str, failure: Failure, next_label: str | None) -> None:
        text = f"{label} not accepted ({failure.kind}): {failure}. Original files preserved unchanged."
        if next_label:
            text += f" A correction was requested as {next_label} with the same packet and the generic prompt plus one controller sentence (see {next_label}.prompt-source.txt)."
        else:
            text += " No further correction was requested."
        write_new(self.path(label, "invalid-reason.txt"), (text + "\n").encode("utf-8"))

    def finish(self, command: str, outcome: str, ok: bool, extra: dict[str, Any] | None = None) -> dict[str, Any]:
        rows = [{k: call[k] for k in ("label", "status", "seconds", "cost_usd", "session_id", "exit_code")} for call in self.calls]
        summary = {
            "ok": ok,
            "command": command,
            "events_dir": str(self.dir),
            "outcome": outcome,
            "calls": rows,
            "totals": {
                "calls": len(rows),
                "seconds": round(sum(r["seconds"] or 0 for r in rows), 1),
                "cost_usd": round(sum(r["cost_usd"] or 0 for r in rows), 5),
            },
            **(extra or {}),
        }
        target = self.dir / "summary.json"
        stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        number = 1
        while target.exists():
            # A rerun that keeps every reader finishes within the second of the run before it.
            target = self.dir / (f"summary-{stamp}.json" if number == 1 else f"summary-{stamp}-{number}.json")
            number += 1
        write_new(target, encoded(summary))
        summary["summary_file"] = str(target)
        return summary


# ---------------------------------------------------------------- correction protocol


def budget_note(sizes: list[int], unit: str, limit: int) -> str:
    counting = "the whitespace-separated words" if unit == "words" else "the non-whitespace characters"
    target = math.floor(limit * BUDGET_TARGET_FRACTION)
    if len(sizes) == 1:
        history = f"a previous attempt at this same packet returned a carry_memory of {sizes[0]} {unit}"
    else:
        history = f"{len(sizes)} previous attempts at this same packet returned carry_memory of {' and '.join(str(s) for s in sizes)} {unit}"
    return (
        f"Budget note from the controller: {history}, above the {limit}-{unit[:-1]} limit in reader_profile.memory_limit. "
        f"The limit counts {counting} of gist plus every note's text. Before returning, count them yourself and keep the total at or below "
        f"{target} {unit} (85 percent of the limit); shorten note texts rather than dropping notes you still need."
    )


def format_note(errors: list[str]) -> str:
    return (
        "Format note from the controller: a previous attempt at this same input did not return one parsable JSON object in the documented shape "
        f"({'; '.join(errors)}). Return exactly one JSON object in that shape, with no code fence, no commentary, and no text before or after it."
    )


def fold(text: str) -> tuple[str, list[tuple[int, int]]]:
    """`text` with typographic quotes and dashes folded to ASCII, NFKC per character, and whitespace and LaTeX markup dropped;
    spans[i] is the (start, end) range in `text` of folded character i."""
    folded: list[str] = []
    spans: list[tuple[int, int]] = []

    def plain(start: int, end: int) -> None:
        for at in range(start, end):
            for piece in unicodedata.normalize("NFKC", text[at]).translate(TYPOGRAPHY):
                if not piece.isspace():
                    folded.append(piece)
                    spans.append((at, at + 1))

    offset = 0
    for match in LATEX_MARKUP.finditer(text):
        plain(offset, match.start())
        offset = match.end()
    plain(offset, len(text))
    return "".join(folded), spans


def block_span(text: str, quote: str) -> str | None:
    """The text of the one span of `text` that equals `quote` after folding both, widened over adjacent `$` and `}` so a
    formula stays whole; None when there is no such span or more than one."""
    target, _ = fold(quote)
    folded, spans = fold(text)
    start = folded.find(target)
    if not target or start < 0 or folded.find(target, start + 1) >= 0:
        return None
    begin, end = spans[start][0], spans[start + len(target) - 1][1]
    while begin > 0 and text[begin - 1] == "$":
        begin -= 1
    while end < len(text) and text[end] in "$}":
        end += 1
    return text[begin:end].strip()


def block_texts(payload: bytes) -> dict[str, str]:
    """Block or source id -> text, for every object in a packet or input that carries both."""
    texts: dict[str, str] = {}

    def walk(node: Any) -> None:
        if isinstance(node, list):
            for item in node:
                walk(item)
        elif isinstance(node, dict):
            ident = next((node[k] for k in ("block_id", "source_id", "id") if isinstance(node.get(k), str)), None)
            if ident is not None and isinstance(node.get("text"), str):
                texts.setdefault(ident, node["text"])
            for item in node.values():
                walk(item)

    try:
        walk(json.loads(payload))
    except ValueError:
        pass
    return texts


def exact_copies(response: Any, texts: dict[str, str]) -> list[str]:
    """For each anchor quote that is not text of its block but matches one span of it once quotes, dashes, spacing and
    LaTeX markup are set aside, a line giving the block's own text of that span."""
    lines: list[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, list):
            for item in node:
                walk(item)
        elif isinstance(node, dict):
            ident = node.get("block_id") if isinstance(node.get("block_id"), str) else node.get("source_id")
            quote = node.get("quote")
            if isinstance(ident, str) and isinstance(quote, str) and quote and ident in texts and quote not in texts[ident]:
                exact = block_span(texts[ident], quote)
                if exact is not None:
                    line = f"{ident} has {json.dumps(exact, ensure_ascii=False)} where you wrote {json.dumps(quote, ensure_ascii=False)}"
                    if line not in lines:
                        lines.append(line)
            for item in node.values():
                walk(item)

    walk(response)
    return lines


def anchor_note(errors: list[str], copies: list[str] | None = None) -> str:
    return (
        "Anchor note from the controller: a previous attempt at this same input quoted text that is not an exact copy of the block it names "
        f"({'; '.join(errors)}). Every anchor quote must be copied character for character from the named block as shown in the packet, without "
        "paraphrase, ellipsis, or changed punctuation; quote a shorter fragment you can copy exactly, and keep every other part of the response as before."
        + (" The block's own text of the passages meant, to copy exactly as written (curly quotes and dashes included): " + "; ".join(copies) + "." if copies else "")
    )


def since_note(errors: list[str]) -> str:
    return (
        "Memory note from the controller: a previous attempt at this same input gave a memory note the wrong since value "
        f"({'; '.join(errors)}). A note carried over from the memory you were given keeps its id and since exactly as given; a note you add now "
        "takes the since value stated above. Keep every other part of the response as before."
    )


def language_note(errors: list[str]) -> str:
    return (
        "Language note from the controller: a previous attempt at this same input wrote text in a language other than English "
        f"({'; '.join(errors)}). Write every explanation, note, and reason in English; copy quotations character for character from the text; "
        "keep every other part of the response as before."
    )


def classify_helper_error(exc: BaseException) -> Failure:
    """budget, anchor and memory-since failures are correctable with the same packet; anything else is rejected."""
    message = str(exc)
    if BUDGET_MESSAGE.search(message):
        return Failure("budget", message)
    if ANCHOR_MESSAGE.search(message):
        return Failure("anchor", message)
    if SINCE_MESSAGE.search(message):
        return Failure("since", message)
    return Failure("rejected", message)


def attempt_chain(events: Events, runtime: Runtime, role: str, base: str, generic: str, payload: bytes, packet_file: Path, accept: Callable[[dict[str, Any]], Any],
                  schema: dict[str, Any] | None = None, images: list[Path] | None = None) -> tuple[dict[str, Any] | None, Any, Failure | None]:
    """Dispatch, validate, and correct up to MAX_CORRECTIONS times. Returns (call, accepted value, failure).

    A correction resends the same images.

    Every answer is written in English. An answer that holds text in another script is sent
    back for correction, unless the input itself held such text (manuscript or reader profile),
    in which case the answer may be quoting it and is not checked.
    """
    budget_sizes: list[int] = []
    format_errors: list[str] = []
    anchor_errors: list[str] = []
    language_errors: list[str] = []
    since_errors: list[str] = []
    copies: list[str] = []
    note: str | None = None
    check_language = rp.OTHER_SCRIPT.search(payload.decode("utf-8", "replace")) is None
    for number, suffix in enumerate(ATTEMPT_SUFFIXES):
        label = base + suffix
        call = events.dispatch(runtime, role, label, generic, payload, packet_file, note, base if suffix else None, schema, images)
        if call["parsed"] is None:
            failure = Failure("rejected" if call.get("rejected_by_runtime") else "format", call["parse_error"] or "no response")
        else:
            try:
                foreign = rp.other_script_strings(call["parsed"]) if check_language else []
                if foreign:
                    raise Failure("language", rp.language_paths(foreign))
                accepted = accept(call)
                call["status"] = "ok"
                return call, accepted, None
            except Failure as exc:
                failure = exc
        call["status"] = "invalid_" + failure.kind if failure.kind != "rejected" else "rejected"
        last = failure.kind == "rejected" or number >= MAX_CORRECTIONS
        next_label = None if last else base + ATTEMPT_SUFFIXES[number + 1]
        events.invalid(label, failure, next_label)
        if last:
            return call, None, failure
        if failure.kind == "budget":
            match = BUDGET_MESSAGE.search(str(failure))
            budget_sizes.append(int(match.group(1)))
            note = budget_note(budget_sizes, match.group(2), int(match.group(3)))
        elif failure.kind == "anchor":
            anchor_errors.append(str(failure))
            copies += [line for line in exact_copies(call["parsed"], block_texts(payload)) if line not in copies]
            note = anchor_note(anchor_errors, copies)
        elif failure.kind == "since":
            since_errors.append(str(failure))
            note = since_note(since_errors)
        elif failure.kind == "language":
            language_errors.append(str(failure))
            note = language_note(language_errors)
        else:
            format_errors.append(str(failure))
            note = format_note(format_errors)
    raise AssertionError("unreachable")


def stop_message(base: str, failure: Failure) -> str:
    if failure.kind == "rejected":
        return f"{base}: the helper rejected the response and no correction applies ({failure}). Stopped."
    return f"{base}: two corrections were requested and the response still failed ({failure.kind}: {failure}). Stopped after attempts {base}, {base}b, {base}c."


# ---------------------------------------------------------------- subcommands


def next_label(events: Events, prefix: str) -> str:
    used = {p.name.split(".")[0].rstrip("bc") for p in events.dir.glob(f"{prefix}*.prompt.txt")}
    number = 1
    while f"{prefix}{number:02d}" in used:
        number += 1
    return f"{prefix}{number:02d}"


def run_prefix(args: argparse.Namespace, events: Events, runtime: Runtime) -> dict[str, Any]:
    label = args.label or next_label(events, "P")
    if args.packet:
        packet_file = Path(args.packet)
        packet = rp.validate_packet(rp.load_json(packet_file))
    else:
        if not args.index or not args.profile:
            raise DispatchError("prefix needs --packet, or --index and --profile with one boundary option.")
        packet = rp.build_packet(rp.load_json(args.index), rp.load_json(args.profile), through_block=args.through_block, stop_after_text=args.stop_after_text, stop_offset=args.stop_offset, occurrence=args.occurrence)
        packet_file = events.path(label, "packet.json")
        rp.write_json_atomic(packet_file, packet)
    call, check, failure = dispatch_prefix(events, runtime, label, packet, packet_file)
    if failure is not None:
        return events.finish("prefix", stop_message(label, failure), False, {"label": label})
    return events.finish("prefix", f"{call['label']} passed check-observation with {check['issue_count']} issue(s).", True, {"label": call["label"], "checkpoint_id": packet["checkpoint_id"]})


def dispatch_prefix(events: Events, runtime: Runtime, label: str, packet: dict[str, Any], packet_file: Path) -> tuple[dict[str, Any] | None, Any, Failure | None]:
    """Send one saved prefix packet to a reader; an answer that passes check-observation is kept as <label>.observation.json."""

    def accept(call: dict[str, Any]) -> dict[str, Any]:
        try:
            check = rp.check_observation(packet, call["parsed"])
        except rp.ReviewDataError as exc:
            raise classify_helper_error(exc) from exc
        write_new(events.path(call["label"], "check.json"), encoded(check))
        write_new(events.path(call["label"], "observation.json"), encoded(call["parsed"]))
        return check

    return attempt_chain(events, runtime, "reader", label, events.generic_prompt("prefix"), packet_file.read_bytes(), packet_file, accept)


def journal_plan(journal: Path, index: Any) -> tuple[Any, list[dict[str, Any]]]:
    """The reader profile and the checkpoint plan that a journal records.

    Readers are dispatched after the checks stage is recorded, so that the editor's own
    review cannot be written with their answers in view, and before reconcile closes the
    reader evidence.
    """
    try:
        # Imported here and not at the top: every other command, and the --plan form of this one, runs where review_steps.py is absent.
        import review_steps as rs
    except ImportError as exc:
        raise DispatchError(f"--journal needs review_steps.py beside this script ({exc}). Without a journal, give the plan as files: --plan PLAN.json --profile PROFILE.json.") from exc
    start, notes, _ = rs.load_run(journal, index)
    if "checks" not in notes:
        raise DispatchError("This journal has no recorded checks stage. Record it first (review_steps.py record --stage checks); prefix-batch dispatches the prefix entries of its checkpoint_plan.")
    if "reconcile" in notes:
        raise DispatchError("This journal already records the reconcile stage, so its reader evidence is closed. To dispatch readers again, start a corrected run (review_steps.py corrected-run --restart-at reconcile).")
    return start["profile"], notes["checks"]["checkpoint_plan"]


def file_plan(plan_file: Path, profile_file: Path, index: Any) -> tuple[Any, list[dict[str, Any]]]:
    """The reader profile and the plan read from two files, for use without a journal.

    The plan is a JSON array of entries, or an object whose checkpoint_plan is one, so a checks
    notes file works as it is. An entry needs a string id that no other entry has and an
    anchor {block_id, quote} in a block of the index; a journal's plan passed the same checks
    when its checks stage was recorded.
    """
    blocks = {block["block_id"] for block in rp.validate_index(index)["blocks"]}
    try:
        profile = rp._profile(rp.load_json(profile_file))
    except rp.ReviewDataError as exc:
        raise DispatchError(f"--profile {profile_file}: {exc}") from exc
    value = rp.load_json(plan_file)
    entries = value.get("checkpoint_plan") if isinstance(value, dict) else value
    if not isinstance(entries, list):
        raise DispatchError(f"--plan {plan_file} must hold a JSON array of plan entries, or an object whose checkpoint_plan is that array (a checks notes file works as it is).")
    seen: set[str] = set()
    for number, entry in enumerate(entries, 1):
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), str) or not entry["id"]:
            raise DispatchError(f"--plan {plan_file}: entry {number} must be an object with a string id and an anchor {{block_id, quote}}. No reader was called.")
        plan_id, anchor = entry["id"], entry.get("anchor")
        if plan_id in seen:
            raise DispatchError(f"--plan {plan_file}: the id {plan_id!r} names more than one entry (entry {number} repeats it); each id labels one reader's files. No reader was called.")
        seen.add(plan_id)
        if not isinstance(anchor, dict) or not isinstance(anchor.get("block_id"), str) or not isinstance(anchor.get("quote"), str):
            raise DispatchError(f"Plan entry {plan_id}: it needs an anchor {{block_id, quote}} of two strings. No reader was called.")
        if anchor["block_id"] not in blocks:
            raise DispatchError(f"Plan entry {plan_id}: anchor.block_id {anchor['block_id']!r} is not a block of the index. No reader was called.")
    return profile, entries


def prefix_plan(args: argparse.Namespace, index: Any) -> tuple[Any, list[dict[str, Any]], list[dict[str, Any]]]:
    """The reader profile, every prefix entry of the plan, and the entries this run dispatches."""
    if (args.journal is None) == (args.plan is None) or (args.plan is None) != (args.profile is None):
        raise DispatchError(BATCH_FORMS)
    if args.journal is not None:
        profile, plan = journal_plan(Path(args.journal), index)
        named = "recorded checkpoint_plan"
    else:
        profile, plan = file_plan(Path(args.plan), Path(args.profile), index)
        named = f"plan in {args.plan}"
    # An entry without a mode is a prefix entry: a plan written for this command alone need not name one.
    planned = [row for row in plan if "mode" not in row or (isinstance(row["mode"], str) and row["mode"] in rp.PREFIX_MODES)]
    if not planned:
        raise DispatchError(f"The {named} has no fresh-prefix or bounded-request entry to dispatch.")
    ids = [row["id"] for row in planned]
    selected = planned
    if args.only is not None:
        wanted = [name.strip() for name in args.only.split(",") if name.strip()]
        unknown = [name for name in wanted if name not in ids]
        if unknown or not wanted:
            raise DispatchError(f"--only names {', '.join(unknown) or 'no id'}; the prefix entries of the {named} are: {', '.join(ids)}.")
        selected = [row for row in planned if row["id"] in wanted]
    for row in selected:
        if FILE_LABEL.fullmatch(row["id"]) is None:
            raise DispatchError(f"Plan entry {row['id']!r}: the id labels the call files, so it must be letters, digits, '_' or '-' only. "
                                "Leave it out with --only and dispatch it with the prefix command under a --label of your choice.")
    return profile, planned, selected


def accepted_prefix(events: Events, base: str, packet: dict[str, Any]) -> dict[str, Any] | None:
    """The reader answer an earlier call under `base` left for exactly this packet: its label and check, or None."""
    try:
        if rp.load_json(events.path(base, "packet.json")) != packet:
            return None
        for suffix in ATTEMPT_SUFFIXES:
            observation = events.path(base + suffix, "observation.json")
            if observation.is_file():
                return {"label": base + suffix, "check": rp.check_observation(packet, rp.load_json(observation))}
    except (OSError, ValueError):
        return None
    return None


def batch_row(plan_id: str, status: str, label: str | None, outcome: str, packet: dict[str, Any] | None = None, packet_file: Path | None = None,
              observation_file: Path | None = None, check: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"plan_id": plan_id, "label": label, "status": status,
            "packet_path": str(packet_file) if packet_file is not None and packet_file.is_file() else None,
            "observation_path": str(observation_file) if observation_file is not None else None,
            "checkpoint_id": packet["checkpoint_id"] if packet is not None else None,
            "issue_count": check["issue_count"] if check is not None else None, "outcome": outcome}


def earlier_batch_rows(batch_file: Path, snapshot_id: str) -> dict[str, dict[str, Any]]:
    """The rows of the last prefix-batch run in this directory, by plan id; none when the file is absent, unreadable, or about another source."""
    try:
        previous = rp.load_json(batch_file)
    except (OSError, ValueError):
        return {}
    if not isinstance(previous, dict) or previous.get("snapshot_id") != snapshot_id or not isinstance(previous.get("entries"), list):
        return {}
    return {row["plan_id"]: row for row in previous["entries"] if isinstance(row, dict) and isinstance(row.get("plan_id"), str)}


def replace_json(path: Path, value: Any) -> None:
    """Rewrite a controller index in one step; the per-call files it is derived from stay write-once."""
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_bytes(encoded(value))
    os.replace(temporary, path)


def run_prefix_batch(args: argparse.Namespace, events: Events, runtime: Runtime) -> dict[str, Any]:
    if args.jobs < 1:
        raise DispatchError("--jobs must be at least 1.")
    index = rp.load_json(args.index)
    profile, planned, selected = prefix_plan(args, index)
    source = {"journal": None if args.journal is None else str(Path(args.journal)), "plan": None if args.plan is None else str(Path(args.plan))}
    blocks = {block["block_id"]: block for block in index["blocks"]}
    packets: dict[str, dict[str, Any]] = {}
    for entry in selected:
        try:
            stop = rp.anchor_stop_offset(blocks[entry["anchor"]["block_id"]], entry["anchor"]["quote"])
            packets[entry["id"]] = rp.build_packet(index, profile, stop_offset=stop)
        except rp.ReviewDataError as exc:
            raise DispatchError(f"Plan entry {entry['id']}: {exc} No reader was called.") from exc

    # A call may use its base label and the two correction labels. Each entry gets a base whose three labels no file
    # and no other entry holds, so two threads never write the same file, even for plan ids such as P03 and P03b.
    taken = {path.name.split(".")[0] for path in events.dir.iterdir()}
    rows: dict[str, dict[str, Any]] = {}
    pending: list[tuple[str, str]] = []
    for entry in selected:
        plan_id, base, rerun = entry["id"], entry["id"], 0
        while True:
            kept = accepted_prefix(events, base, packets[plan_id])
            if kept is not None:
                rows[plan_id] = batch_row(plan_id, "kept", kept["label"], f"{kept['label']} had already passed check-observation for this packet; no call was made.",
                                          packets[plan_id], events.path(base, "packet.json"), events.path(kept["label"], "observation.json"), kept["check"])
                break
            labels = {base + suffix for suffix in ATTEMPT_SUFFIXES}
            if not labels & taken:
                taken |= labels
                pending.append((plan_id, base))
                break
            rerun += 1
            base = f"{plan_id}r{rerun}"

    def dispatch_entry(job: tuple[str, str]) -> dict[str, Any]:
        plan_id, base = job
        packet, packet_file = packets[plan_id], events.path(base, "packet.json")
        try:
            rp.write_json_atomic(packet_file, packet)
            call, check, failure = dispatch_prefix(events, runtime, base, packet, packet_file)
        except Exception as exc:  # noqa: BLE001 - one entry's error must not lose the answers the other readers already cost
            return batch_row(plan_id, "failed", base, f"{base}: {type(exc).__name__}: {exc}", packet, packet_file)
        if failure is not None:
            return batch_row(plan_id, "failed", call["label"], stop_message(base, failure), packet, packet_file)
        return batch_row(plan_id, "ok", call["label"], f"{call['label']} passed check-observation with {check['issue_count']} issue(s).",
                         packet, packet_file, events.path(call["label"], "observation.json"), check)

    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        for row in pool.map(dispatch_entry, pending):
            rows[row["plan_id"]] = row

    batch_file = events.dir / rp.PREFIX_BATCH_FILE
    earlier = earlier_batch_rows(batch_file, index["snapshot_id"])

    def carried(entry: dict[str, Any]) -> dict[str, Any]:
        """The earlier row of an entry --only left out, kept only while its packet is still the one this plan entry gives."""
        row = earlier.get(entry["id"])
        try:
            stop = rp.anchor_stop_offset(blocks[entry["anchor"]["block_id"]], entry["anchor"]["quote"])
            current = rp.build_packet(index, profile, stop_offset=stop)["checkpoint_id"]
        except rp.ReviewDataError:
            current = None
        if row is not None and current is not None and row.get("checkpoint_id") == current:
            return row
        return batch_row(entry["id"], "not_run", None, "not selected by --only")

    entries = [rows.get(entry["id"]) or carried(entry) for entry in planned]
    replace_json(batch_file, {**source, "snapshot_id": index["snapshot_id"], "entries": entries})

    failed = [plan_id for plan_id, row in rows.items() if row["status"] == "failed"]
    kept = sum(1 for row in rows.values() if row["status"] == "kept")
    outcome = (f"{len(rows) - len(failed)} of {len(rows)} prefix readers passed check-observation"
               + (f" ({kept} kept from an earlier run, no new call)" if kept else "") + (f"; failed: {', '.join(failed)}" if failed else "") + ".")
    events.calls.sort(key=lambda call: call["label"])
    return events.finish("prefix-batch", outcome, not failed, {**source, "batch": str(batch_file), "entries": entries})


def load_recall_questions(path: str | None, plan_id: str | None, block_ids: set[str]) -> list[dict[str, Any]]:
    """Recall questions from a JSON array, or from the checkpoint_plan of a checks notes file.

    With a checks file, the masked-sequential plan entries that carry recall_questions are
    used (all of them, or the one named by plan_id). The answers travel with the controller
    only; masked_reader keeps them out of every packet.
    """
    if path is None:
        return []
    value = rp.load_json(path)
    if isinstance(value, dict) and isinstance(value.get("checkpoint_plan"), list):
        entries = [e for e in value["checkpoint_plan"] if isinstance(e, dict) and e.get("recall_questions") is not None]
        if plan_id is not None:
            entries = [e for e in entries if e.get("id") == plan_id]
            if not entries:
                raise DispatchError(f"--recall-plan-id {plan_id}: no checkpoint_plan entry with that id carries recall_questions.")
        if not entries:
            raise DispatchError("--recall-questions names a checks file whose checkpoint_plan has no entry with recall_questions.")
        questions: list[dict[str, Any]] = []
        for entry in entries:
            questions.extend(entry["recall_questions"] if isinstance(entry["recall_questions"], list) else [entry["recall_questions"]])
    elif isinstance(value, list):
        if plan_id is not None:
            raise DispatchError("--recall-plan-id applies only when --recall-questions is a checks notes file.")
        questions = value
    else:
        raise DispatchError("--recall-questions must be a JSON array of questions or a checks notes file with a checkpoint_plan.")
    try:
        mr.validate_recall_questions(questions, block_ids)
    except mr.Invalid as exc:
        raise DispatchError(f"--recall-questions: {exc}") from exc
    return questions


def recall_due(run: Path, every: int, questions: list[dict[str, Any]], case: dict[str, Any], state: dict[str, Any], manifest: dict[str, Any], profile: dict[str, Any]) -> list[dict[str, Any]]:
    """The questions to ask now: not yet asked, their after_block seen, and `every` windows recorded since the last recall (or the run is complete)."""
    if not every or not questions or not state["events"] or state["pending_lookup"] is not None:
        return []
    recalls = mr.load_recalls(run, manifest, profile, state)
    asked = {q["id"] for r in recalls for q in r["questions"]}
    last_after = max((r["after_sequence"] for r in recalls), default=0)
    windows_since = sum(1 for e in state["events"] if e["sequence"] > last_after and e["packet"]["mode"] == "window")
    complete = state["cursor"] >= len(case["windows"])
    if windows_since < every and not complete:
        return []
    return [q for q in questions if q["id"] not in asked and q["after_block"] in state["seen"]]


PID_FILE = "dispatch.pid"


def claim_run(run: Path, events_dir: Path) -> Path:
    """Write <run>/dispatch.pid for this process; refuse while another live process holds it."""
    pid_file = run / PID_FILE
    if pid_file.exists():
        try:
            holder = json.loads(pid_file.read_text(encoding="utf-8"))
            pid = int(holder["pid"])
        except (ValueError, KeyError, TypeError):
            pid = None
        if pid is not None and pid != os.getpid() and process_alive(pid):
            raise DispatchError(f"Another dispatch is driving this run (pid {pid}, see {pid_file}); wait for it to finish or remove the pid file if that process is gone.")
        pid_file.unlink()
    pid_file.write_text(json.dumps({"pid": os.getpid(), "started_at": utc_now(), "events_dir": str(events_dir)}) + "\n", encoding="utf-8")
    return pid_file


def process_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def masked_segment(args: argparse.Namespace, events: Events, runtime: Runtime, run: Path, generic: str, questions: list[dict[str, Any]], loop: list[dict[str, Any]]) -> tuple[str, bool, Failure | None]:
    """Drive the run until it completes or stops; returns (outcome, ok, the failure that stopped it or None)."""
    stall = 0
    every = getattr(args, "recall_every", 0) or 0
    while True:
        _run, manifest, case, profile, state, seq, _previous = mr.load_run(run)
        due = recall_due(run, every, questions, case, state, manifest, profile)
        if due:
            if len(events.calls) >= args.max_events:
                return f"Stopped: --max-events {args.max_events} reached with {len(state['events'])} recorded event(s) and a recall due.", False, None
            rseq = len(mr.load_recalls(run, manifest, profile, state)) + 1
            label = f"R{rseq:02d}"
            if events.path(label, "packet.json").exists():
                resume = 1
                while events.path(f"{label}r{resume}", "packet.json").exists():
                    resume += 1
                label = f"{label}r{resume}"
            packet_file = events.path(label, "packet.json")
            issued = mr.recall(run, due, packet_file)

            def accept_recall(call: dict[str, Any], packet_file: Path = packet_file) -> dict[str, Any]:
                try:
                    return mr.recall_record(run, packet_file, call["response_path"], agent_id=call["session_id"])
                except (mr.Invalid, KeyError, TypeError, ValueError) as exc:
                    raise Failure("format", str(exc)) from exc

            call, record, failure = attempt_chain(events, runtime, "reader", label, generic, packet_file.read_bytes(), packet_file, accept_recall)
            entry = {"sequence": issued["after_sequence"], "mode": "recall", "recall_sequence": issued["recall_sequence"], "label": call["label"], "status": call["status"], "question_ids": [q["id"] for q in due]}
            if failure is not None:
                entry["error"] = str(failure)
                loop.append(entry)
                return stop_message(label, failure), False, failure
            entry["record"] = {k: v for k, v in record.items() if k != "ok"}
            loop.append(entry)
            continue
        if state["cursor"] >= len(case["windows"]):
            return f"Run complete after {len(state['events'])} recorded event(s).", True, None
        if len(events.calls) >= args.max_events:
            return f"Stopped: --max-events {args.max_events} reached with {len(state['events'])} recorded event(s).", False, None
        label = f"E{seq:02d}"
        if events.path(label, "packet.json").exists():
            # Resuming after a stop at this sequence: the earlier attempt's files stay; this attempt gets a resume label.
            resume = 1
            while events.path(f"{label}r{resume}", "packet.json").exists():
                resume += 1
            label = f"{label}r{resume}"
        packet_file = events.path(label, "packet.json")
        issued = mr.packet(run, packet_file, state["pending_lookup"])
        packet = json.loads(packet_file.read_bytes())
        seen_before = set(state["seen"]) | set(state["seen_assets"])
        schema = mr.response_schema(packet, mr.exposed_sources(case, state, packet))

        def accept(call: dict[str, Any], packet_file: Path = packet_file) -> dict[str, Any]:
            try:
                return mr.record(run, packet_file, call["response_path"], agent_id=call["session_id"])
            except (mr.Invalid, KeyError, TypeError, ValueError) as exc:
                raise classify_helper_error(exc) from exc

        call, record, failure = attempt_chain(events, runtime, "reader", label, generic, packet_file.read_bytes(), packet_file, accept, schema)
        entry = {"sequence": seq, "mode": issued["mode"], "label": call["label"], "status": call["status"]}
        if failure is not None:
            entry["error"] = str(failure)
            loop.append(entry)
            return stop_message(label, failure), False, failure
        entry["record"] = {k: v for k, v in record.items() if k != "ok"}
        if packet["mode"] == "lookup":
            new_ids = sorted({m["id"] for m in packet["materials"]} - seen_before)
            entry["new_source_ids"] = new_ids
            stall = 0 if new_ids else stall + 1
        elif record["next_mode"] != "lookup":
            stall = 0
        loop.append(entry)
        if stall >= LOOKUP_STALL_LIMIT:
            return f"Stopped: {LOOKUP_STALL_LIMIT} consecutive lookups brought no new source ids (execution limit, not a reader defect).", False, None


def run_masked(args: argparse.Namespace, events: Events, runtime: Runtime) -> dict[str, Any]:
    run = Path(args.run).resolve()
    if not run.exists():
        if not args.case or not args.profile:
            raise DispatchError("masked needs an existing --run, or --case and --profile to start one at --run.")
        mr.start(args.case, args.profile, run)
    every = getattr(args, "recall_every", 0) or 0
    if not isinstance(every, int) or every < 0:
        raise DispatchError("--recall-every must be 0 (off) or a positive number of windows.")
    questions_file = getattr(args, "recall_questions", None)
    if every and not questions_file:
        raise DispatchError("--recall-every needs --recall-questions (a JSON array, or a checks notes file whose checkpoint_plan carries recall_questions).")
    if questions_file and not every:
        raise DispatchError("--recall-questions needs --recall-every N (how many windows between recall events).")
    case = mr.decode((run / "case.snapshot.json").read_bytes())
    questions = load_recall_questions(questions_file, getattr(args, "recall_plan_id", None), {b["id"] for b in case["blocks"]})
    generic = events.generic_prompt("masked")
    loop: list[dict[str, Any]] = []
    until_complete = bool(getattr(args, "until_complete", False))
    max_restarts = getattr(args, "max_restarts", None)
    max_restarts = MASKED_DEFAULT_RESTARTS if max_restarts is None else max_restarts
    if not isinstance(max_restarts, int) or max_restarts < 0:
        raise DispatchError("--max-restarts must be a non-negative integer.")
    restarts = 0
    pid_file = claim_run(run, events.dir)
    try:
        while True:
            outcome, ok, failure = masked_segment(args, events, runtime, run, generic, questions, loop)
            if ok or not until_complete or failure is None or failure.kind == "rejected" or restarts >= max_restarts:
                break
            restarts += 1
            loop.append({"mode": "restart", "restart": restarts, "after": outcome})
    finally:
        if pid_file.exists():
            pid_file.unlink()
    if until_complete and not ok and restarts >= max_restarts and failure is not None and failure.kind != "rejected":
        outcome += f" Stopped after {restarts} automatic restart(s) (--max-restarts {max_restarts})."
    recalls = [{k: e[k] for k in ("recall_sequence", "sequence", "label", "status", "question_ids")} | {"wrong": e["record"]["wrong"], "idk": e["record"]["idk"]} for e in loop if e.get("mode") == "recall" and "record" in e]
    return events.finish("masked", outcome, ok, {"run": str(run), "loop": loop, "restarts": restarts, "recalls": recalls})


def run_branch(args: argparse.Namespace, events: Events, runtime: Runtime) -> dict[str, Any]:
    run = Path(args.run).resolve()
    _run, manifest, _case, profile, state, _seq, _previous = mr.load_run(run)
    bseq = len(mr.load_branches(run, manifest, profile, state)) + 1
    label = args.label or f"BR{bseq:02d}"
    packet_file = events.path(label, "packet.json")
    mr.branch(run, args.from_sequence, args.question, packet_file)

    def accept(call: dict[str, Any]) -> dict[str, Any]:
        try:
            return mr.branch_record(run, packet_file, call["response_path"], agent_id=call["session_id"])
        except (mr.Invalid, KeyError, TypeError, ValueError) as exc:
            raise classify_helper_error(exc) from exc

    call, record, failure = attempt_chain(events, runtime, "reader", label, events.generic_prompt("branch"), packet_file.read_bytes(), packet_file, accept)
    if failure is not None:
        return events.finish("branch", stop_message(label, failure), False, {"label": label, "run": str(run)})
    return events.finish("branch", f"{call['label']} recorded as branch {record['branch_sequence']} (support: {record['support']}).", True, {"label": call["label"], "run": str(run), "branch_sequence": record["branch_sequence"]})


def check_hedges_shape(hedges: Any, checks: dict[str, Any], occurrences: list[dict[str, Any]], proposed_wording: Any, extra_patterns: list[str] = ()) -> None:
    """The same rules review_steps.py applies when the audit is recorded (review_packets.check_hedge_report), so a bad report is corrected now."""
    try:
        rp.check_hedge_report(occurrences, hedges, checks, proposed_wording if isinstance(proposed_wording, str) else "", extra_patterns)
    except rp.ReviewDataError as exc:
        raise Failure("format", str(exc)) from exc


def check_audit_shape(audit: Any, request: dict[str, Any], extra_patterns: list[str] = ()) -> None:
    if not isinstance(audit, dict) or set(audit) - AUDIT_CONTROLLER_KEYS != AUDIT_KEYS - {"auditor"}:
        raise Failure("format", "audit must have exactly candidate_id, proposed_wording, original, verdict, checks, notes, auditor")
    if audit["candidate_id"] != request["candidate_id"]:
        raise Failure("format", "candidate_id must be copied from the input")
    if audit["proposed_wording"] != request["proposed_wording"]:
        raise Failure("format", "proposed_wording must be copied from the input exactly")
    if audit["original"] != request["original"]:
        raise Failure("format", "original must be copied from the input exactly")
    if not isinstance(audit["verdict"], str) or audit["verdict"] not in AUDIT_VERDICTS:
        raise Failure("format", "verdict must be preserved, changed, or undetermined")
    checks = audit["checks"]
    if not isinstance(checks, dict) or set(checks) != set(AUDIT_CHECKS) | {"hedges"} or any(not isinstance(checks[k], str) or checks[k] not in AUDIT_CHECK_VALUES for k in AUDIT_CHECKS):
        raise Failure("format", "checks must map each of the ten properties to same, changed, or not_applicable and carry a hedges array")
    check_hedges_shape(checks["hedges"], checks, request["hedges_in_original"], request.get("proposed_wording"), extra_patterns)
    if not isinstance(audit["notes"], str) or not audit["notes"].strip():
        raise Failure("format", "notes must be a nonempty string: name each changed or undetermined property and quote the words that decide it, "
                                "or, when the verdict is preserved, say in one sentence what differs and why it keeps the meaning")


def audit_schema(request: dict[str, Any]) -> dict[str, Any]:
    """The audit response as a JSON Schema for a constrained decoder: the three copied fields fixed to the input's values,
    so they come back byte for byte (Flash-Next rewrote curly apostrophes in them on every attempt), the ten properties
    and the verdict as closed vocabularies, and one hedge report per occurrence in hedges_in_original with its id and
    term fixed. check_audit_shape stays the authority (kept_as, one report per occurrence)."""
    def obj(properties: dict[str, Any], optional: tuple[str, ...] = ()) -> dict[str, Any]:
        return {"type": "object", "properties": properties, "required": [k for k in properties if k not in optional], "additionalProperties": False}

    def one_of(values: Any) -> dict[str, Any]:
        return {"type": "string", "enum": sorted(values)}

    occurrences = request["hedges_in_original"]
    reports = [obj({"id": {"const": o["id"]}, "term": {"const": o["term"]}, "status": one_of(rp.HEDGE_REPORT_STATUSES), "kept_as": {"anyOf": [{"type": "string"}, {"type": "null"}]}})
               for o in occurrences]
    hedges = {"type": "array", "items": {"anyOf": reports}, "minItems": len(reports), "maxItems": len(reports)} if reports else {"type": "array", "maxItems": 0}
    checks = obj({**{key: one_of(AUDIT_CHECK_VALUES) for key in AUDIT_CHECKS}, "hedges": hedges})
    return obj({"candidate_id": {"const": request["candidate_id"]}, "proposed_wording": {"const": request["proposed_wording"]}, "original": {"const": request["original"]},
                "verdict": one_of(AUDIT_VERDICTS), "checks": checks, "notes": {"type": "string"},
                "auditor": {"const": {"mode": "bounded-request", "agent_id": "filled in by the controller"}}}, optional=("auditor",))


def audit_request_with_hedges(request: dict[str, Any], extra_patterns: list[str]) -> tuple[dict[str, Any], list[str]]:
    """The audit input as sent, with hedges_in_original listing every hedge occurrence in the original quotes, and the extra patterns used.

    Phrases the caller lists in hedges_in_original join the --hedge-list patterns; each must
    occur in the original. The returned patterns are recorded with the audit so that
    review_steps.py can find the same occurrences again.
    """
    quotes = [a.get("quote") for a in request["original"] if isinstance(a, dict) and isinstance(a.get("quote"), str)] if isinstance(request["original"], list) else []
    given = request.get("hedges_in_original")
    if given is not None and (not isinstance(given, list) or any(not isinstance(t, str) or not t.strip() for t in given)):
        raise DispatchError("hedges_in_original in --input must be an array of nonempty strings when present.")
    patterns = list(extra_patterns)
    for term in given or []:
        pattern = rp.term_pattern(term)
        if not any(re.search(pattern, q, re.IGNORECASE) for q in quotes):
            raise DispatchError(f"hedges_in_original in --input lists {term!r}, which does not occur in the original quotes.")
        if pattern not in patterns:
            patterns.append(pattern)
    return {**request, "hedges_in_original": rp.find_hedge_occurrences(quotes, patterns)}, patterns


def load_hedge_list(path: str | None) -> list[str]:
    if path is None:
        return []
    patterns = rp.load_json(path)
    if not isinstance(patterns, list) or any(not isinstance(p, str) or not p.strip() for p in patterns):
        raise DispatchError("--hedge-list must be a JSON array of regular-expression strings.")
    for pattern in patterns:
        try:
            compiled = re.compile(pattern)
        except re.error as exc:
            raise DispatchError(f"--hedge-list pattern {pattern!r} does not compile: {exc}") from exc
        if compiled.match("") is not None:
            raise DispatchError(f"--hedge-list pattern {pattern!r} matches the empty string; every pattern must require at least one character.")
    try:
        with warnings.catch_warnings():
            # Before Python 3.11 an inline flag after the start of the expression only warns, and then applies to the built-in patterns too.
            warnings.simplefilter("error", DeprecationWarning)
            re.compile("|".join((*rp.HEDGE_PATTERNS, *patterns)), re.IGNORECASE)
    except (re.error, DeprecationWarning) as exc:
        raise DispatchError(f"--hedge-list patterns do not combine with the built-in list (no inline flags such as (?i) are allowed): {exc}") from exc
    return patterns


def run_audit(args: argparse.Namespace, events: Events, runtime: Runtime) -> dict[str, Any]:
    input_file = Path(args.input)
    request = rp.load_json(input_file)
    if not isinstance(request, dict) or not all(k in request for k in ("candidate_id", "original", "proposed_wording", "basis")):
        raise DispatchError("--input must be a JSON object with candidate_id, original, proposed_wording, and basis.")
    if not isinstance(args.round, int) or args.round < 1:
        raise DispatchError("--round must be a positive integer (1 for the first wording of a candidate).")
    request, extra_patterns = audit_request_with_hedges(request, load_hedge_list(args.hedge_list))
    label = args.label or str(request["candidate_id"])
    out = Path(args.out)
    if out.exists():
        raise DispatchError(f"Refusing to overwrite: {out}")

    def accept(call: dict[str, Any]) -> dict[str, Any]:
        audit = call["parsed"]
        check_audit_shape(audit, request, extra_patterns)
        audit = {k: audit[k] for k in ("candidate_id", "proposed_wording", "original", "verdict", "checks", "notes")}
        audit["audit_round"] = args.round
        audit["hedges_in_original"] = request["hedges_in_original"]
        audit["hedge_patterns"] = extra_patterns
        audit["auditor"] = {"mode": "bounded-request", "agent_id": runtime.agent_id(call["session_id"])}
        write_new(out, encoded(audit))
        return audit

    call, audit, failure = attempt_chain(events, runtime, "auditor", label, events.generic_prompt("audit"), encoded(request), input_file, accept, audit_schema(request))
    if failure is not None:
        return events.finish("audit", stop_message(label, failure), False, {"label": label})
    changed = [k for k in AUDIT_CHECKS if audit["checks"][k] == "changed"]
    return events.finish("audit", f"{call['label']} verdict {audit['verdict']}" + (f" (changed: {', '.join(changed)})" if changed else "") + f"; written to {out}.", True, {"label": call["label"], "audit": str(out), "verdict": audit["verdict"]})


def challenge_schema(candidates: list[dict[str, Any]], blocks: list[dict[str, Any]]) -> dict[str, Any]:
    """The challenger's answer as a JSON Schema for a constrained decoder: one entry per candidate of the request, the
    verdict tied to its fields (answered carries an answer and no duplicate_of, duplicate names another candidate, the
    others carry neither), and an answer that is one whole sentence of one block, so the decoder copies it byte for
    byte. A challenger's file is evidence the decisions stage cites and may not be repaired afterwards; models had
    written straight quotes for curly ones in such quotations. check_challenges stays the authority (one entry per
    candidate, duplicate targets, answer_position)."""
    def obj(properties: dict[str, Any]) -> dict[str, Any]:
        return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}

    def one_of(values: Any) -> dict[str, Any]:
        return {"type": "string", "enum": sorted(values)}

    ids = [row["candidate_id"] for row in candidates]
    null = {"type": "null"}
    answer = {"anyOf": [obj({"block_id": {"const": block["block_id"]}, "quote": one_of(set(sentences))}) for block in blocks if (sentences := mr.sentences(block["text"]))]}

    def entry(verdict: dict[str, Any], answer_schema: dict[str, Any], duplicate_of: dict[str, Any]) -> dict[str, Any]:
        return obj({"candidate_id": one_of(ids), "verdict": verdict, "answer": answer_schema, "duplicate_of": duplicate_of, "reason": {"type": "string"}})

    entries = [entry({"const": "answered"}, answer, null), entry({"const": "duplicate"}, null, one_of(ids)), entry(one_of(rp.CHALLENGE_VERDICTS - {"answered", "duplicate"}), null, null)]
    return obj({"challenges": {"type": "array", "items": {"anyOf": entries}, "minItems": len(ids), "maxItems": len(ids)}})


def run_challenge(args: argparse.Namespace, events: Events, runtime: Runtime) -> dict[str, Any]:
    """Put candidates to an independent challenger that sees the manuscript and the reader profile, not the editor's reasons."""
    input_file = Path(args.input)
    request = rp.load_json(input_file)
    index = rp.validate_index(rp.load_json(args.index))
    blocks = {b["block_id"]: b for b in index["blocks"]}
    if not isinstance(request, dict) or set(request) != {"candidates"}:
        raise DispatchError("--input must be a JSON object with exactly one key, candidates: a list of {candidate_id, anchor, question}.")
    try:
        candidates = rp.challenge_requests(request["candidates"], blocks, "candidates")
    except rp.ReviewDataError as exc:
        raise DispatchError(f"--input: {exc}") from exc
    out = Path(args.out)
    if out.exists():
        raise DispatchError(f"Refusing to overwrite: {out}")
    label = args.label or "CH-" + str(candidates[0]["candidate_id"])
    payload = {"reader": rp._profile(rp.load_json(args.profile)), "manuscript": [{"block_id": b["block_id"], "text": b["text"]} for b in index["blocks"]], "candidates": candidates}

    def accept(call: dict[str, Any]) -> dict[str, Any]:
        answer = call["parsed"]
        if not isinstance(answer, dict) or set(answer) != {"challenges"}:
            raise Failure("format", "the answer must be a JSON object with exactly one key, challenges")
        try:
            joined = rp.check_challenges(candidates, answer["challenges"], blocks)
        except rp.ReviewDataError as exc:
            raise Failure("anchor" if ANCHOR_MESSAGE.search(str(exc)) else "format", str(exc)) from exc
        record = {"snapshot_id": index["snapshot_id"], "challenges": joined, "challenger": {"mode": "bounded-request", "agent_id": runtime.agent_id(call["session_id"])}}
        write_new(out, encoded(record))
        return record

    call, record, failure = attempt_chain(events, runtime, "challenger", label, events.generic_prompt("challenge"), encoded(payload), input_file, accept,
                                          challenge_schema(candidates, index["blocks"]))
    if failure is not None:
        return events.finish("challenge", stop_message(label, failure), False, {"label": label})
    counts = {v: sum(1 for c in record["challenges"] if c["verdict"] == v) for v in sorted(rp.CHALLENGE_VERDICTS)}
    disputed = [c["candidate_id"] for c in record["challenges"] if rp.challenge_disputes(c)]
    return events.finish("challenge", f"{call['label']} challenged {len(record['challenges'])} candidate(s): " + ", ".join(f"{n} {v}" for v, n in counts.items()) + f"; disputed: {', '.join(disputed) or 'none'}; written to {out}.",
                         True, {"label": call["label"], "challenge": str(out), "verdicts": counts, "disputed": disputed})


def run_visual(args: argparse.Namespace, events: Events, runtime: Runtime) -> dict[str, Any]:
    """Send a prompt file, a packet, and images; the layout of the text is the other commands' (prompt, blank line, packet)."""
    out = Path(args.out)
    if out.exists():
        raise DispatchError(f"Refusing to overwrite: {out}")
    prompt_file, packet_file = Path(args.prompt_file), Path(args.packet)
    if not prompt_file.is_file():
        raise DispatchError(f"--prompt-file not found: {prompt_file}")
    generic = prompt_file.read_text(encoding="utf-8").rstrip("\n")
    rp.load_json(packet_file)
    schema = None
    if args.schema:
        schema = rp.load_json(args.schema)
        if not isinstance(schema, dict):
            raise DispatchError("--schema must hold one JSON object (a JSON Schema).")
    images = [Path(p) for p in args.image]
    required = list(args.require or [])
    label = args.label or next_label(events, "V")

    def accept(call: dict[str, Any]) -> dict[str, Any]:
        answer = call["parsed"]
        missing = [key for key in required if key not in answer]
        if missing:
            raise Failure("format", f"the answer must be a JSON object that holds the key(s) {', '.join(required)}; missing: {', '.join(missing)}")
        write_new(out, encoded(answer))
        return answer

    call, _answer, failure = attempt_chain(events, runtime, "visual", label, generic, packet_file.read_bytes(), packet_file, accept, schema, images)
    extra = {"out": str(out), "images": len(images)}
    if failure is not None:
        return events.finish("visual", stop_message(label, failure), False, {"label": label, **extra})
    return events.finish("visual", f"{call['label']} answered from {len(images)} image(s); written to {out}.", True, {"label": call["label"], **extra})


# ---------------------------------------------------------------- CLI


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)

    def common(command: argparse.ArgumentParser, label: bool = True) -> None:
        command.add_argument("--events", required=True, help="Directory for the labeled call files and summary.json.")
        command.add_argument("--runtime", choices=("claude", "codex", "http"), default="claude", help="claude: the local claude -p command (default). codex: the local codex exec command. http: an OpenAI-compatible chat-completions endpoint described by --config.")
        command.add_argument("--config", help=f"JSON file for --runtime http with {', '.join(HTTP_CONFIG_KEYS)}; the API key is read from the environment variable named by api_key_env.")
        command.add_argument("--claude", help="claude executable (default $CLAUDE_BIN, then PATH).")
        command.add_argument("--codex", help="codex executable (default $CODEX_BIN, then PATH).")
        command.add_argument("--model", help=f"Required for claude and codex: the model name passed through as --model, or {CLI_DEFAULT_MODEL!r} to pass none and use the CLI's configured default. There is no built-in model; ask the user. http: overrides the config's model.")
        command.add_argument("--effort", help="claude: passed through as --effort. codex: sets model_reasoning_effort. Not for http.")
        command.add_argument("--timeout", type=float, help="Seconds allowed per call (default 900 for claude and codex; the config's timeout_seconds, default 300, for http).")
        command.add_argument("--prompts-dir", help=f"Generic prompt files (default {PROMPTS_DIR}).")
        if label:
            command.add_argument("--label", help="Label for this call (default: next free P01/BR01/V01, or the candidate id).")

    batch = commands.add_parser("prefix-batch", help="Dispatch every prefix entry of a checkpoint plan, several at a time. The plan comes from a journal (--journal) or from files (--plan and --profile).")
    common(batch, label=False)
    batch.add_argument("--journal", help="The review_steps journal; its checks stage must be recorded and its reconcile stage must not be. The plan and the reader profile are the ones it records.")
    batch.add_argument("--plan", help="Without a journal: a JSON array of {id, anchor: {block_id, quote}} entries, or a checks notes file with a checkpoint_plan. An entry whose mode is not fresh-prefix or bounded-request is left out. Needs --profile.")
    batch.add_argument("--profile", help="With --plan: the reader profile every packet carries.")
    batch.add_argument("--index", required=True, help="index.json of the source that the plan's anchors quote.")
    batch.add_argument("--jobs", type=int, default=BATCH_DEFAULT_JOBS, help=f"Readers called at the same time (default {BATCH_DEFAULT_JOBS}).")
    batch.add_argument("--only", metavar="ID,ID", help="Dispatch only these plan ids; the others keep their row in prefix-batch.json.")

    prefix = commands.add_parser("prefix", help="Dispatch one prefix packet and run check-observation.")
    common(prefix)
    prefix.add_argument("--packet", help="An existing packet from review_packets.py packet.")
    prefix.add_argument("--index", help="Build the packet from this index ...")
    prefix.add_argument("--profile", help="... and this reader profile.")
    boundary = prefix.add_mutually_exclusive_group()
    boundary.add_argument("--through-block", metavar="B0001")
    boundary.add_argument("--stop-after-text", metavar="EXACT_QUOTE")
    boundary.add_argument("--stop-offset", type=int, metavar="N")
    prefix.add_argument("--occurrence", type=int, metavar="N")

    masked = commands.add_parser("masked", help="Drive a masked_reader run: packet, dispatch, record, until complete.")
    common(masked)
    masked.add_argument("--run", required=True, help="Run directory (created from --case and --profile when absent).")
    masked.add_argument("--case")
    masked.add_argument("--profile")
    masked.add_argument("--max-events", type=int, default=40, help="Maximum model calls in this invocation, corrections included (default 40).")
    masked.add_argument("--until-complete", action="store_true", help="After a stop caused by a format, budget, anchor, or language failure that used up its corrections, resume the same run in this process (resume labels E06r1, ...) until it reports Run complete, --max-events, or --max-restarts. A helper rejection still stops.")
    masked.add_argument("--max-restarts", type=int, default=MASKED_DEFAULT_RESTARTS, help=f"Automatic restarts allowed with --until-complete (default {MASKED_DEFAULT_RESTARTS}).")
    masked.add_argument("--recall-every", type=int, default=0, help="Every N recorded windows, send the reader a recall packet: its carry_memory and the due questions, no manuscript text (default 0, off). Questions become due once their after_block has been seen; a final recall covers the rest when the run completes.")
    masked.add_argument("--recall-questions", help="JSON array of {id, after_block, question, options, answer} (options include one 'I don't know'), or a checks notes file whose checkpoint_plan entries carry recall_questions. Answers never enter a packet.")
    masked.add_argument("--recall-plan-id", help="With a checks notes file: use only the checkpoint_plan entry with this id.")

    branch = commands.add_parser("branch", help="Ask one question from a recorded display event and record the answer.")
    common(branch)
    branch.add_argument("--run", required=True)
    branch.add_argument("--from-sequence", required=True, type=int)
    branch.add_argument("--question", required=True)

    audit = commands.add_parser("audit", help="Run the independent fidelity audit for one proposed wording.")
    common(audit)
    audit.add_argument("--input", required=True, help="JSON with candidate_id, original, proposed_wording, basis.")
    audit.add_argument("--out", required=True, help="Audit file to write (shape of assets/notes/fidelity-audit.json).")
    audit.add_argument("--round", type=int, default=1, help="Which wording of this candidate is audited: 1 for the first, 2 for a revision after a failed audit, and so on. Every round is audited against the manuscript text, never against the previous wording (default 1).")
    audit.add_argument("--hedge-list", help="JSON array of regular expressions added to the built-in hedge patterns when listing hedges_in_original.")
    challenge = commands.add_parser("challenge", help="Put candidates to an independent challenger before the decisions stage.")
    common(challenge)
    challenge.add_argument("--input", required=True, help="JSON {candidates: [{candidate_id, anchor: {block_id, quote}, question}]}; the question is the reader's, without the editor's diagnosis.")
    challenge.add_argument("--index", required=True, help="index.json of the manuscript; every block is shown to the challenger.")
    challenge.add_argument("--profile", required=True, help="The reader profile the candidates were judged for.")
    challenge.add_argument("--out", required=True, help="Challenge file to write (shape of assets/notes/challenge.json).")
    visual = commands.add_parser("visual", help="Send a prompt file, a packet, and images; write the answer, one JSON object, to --out.")
    common(visual)
    visual.add_argument("--prompt-file", required=True, help="Text file with the instructions; sent first, then a blank line, then the packet.")
    visual.add_argument("--packet", required=True, help="JSON file sent after the prompt, byte for byte.")
    visual.add_argument("--image", required=True, nargs="+", action="extend", metavar="FILE", help=f"PNG, JPEG, GIF, or WebP files, sent in this order: at most {MAX_IMAGES}, each at most {MAX_IMAGE_BYTES} bytes.")
    visual.add_argument("--out", required=True, help="File for the accepted answer; must not exist.")
    visual.add_argument("--require", nargs="+", action="extend", metavar="KEY", help="Keys the answer must hold; an answer without one is sent back for a format correction.")
    visual.add_argument("--schema", help="JSON Schema of the answer, sent for constrained decoding by an http runtime whose config has json_schema true; the other runtimes ignore it.")
    return parser


def print_summary(summary: dict[str, Any]) -> None:
    totals = summary["totals"]
    print(f"{summary['command']}: {totals['calls']} call(s), {totals['seconds']} s, {totals['cost_usd']} USD. {summary['outcome']}")
    for row in summary["calls"]:
        cost = "-" if row["cost_usd"] is None else f"{row['cost_usd']:.5f}"
        print(f"  {row['label']:<8} {row['status']:<15} {row['seconds']:>7} s  {cost:>9} USD  session {row['session_id'] or '-'}")
    for entry in summary.get("entries", []):
        print(f"  {entry['plan_id']:<8} {entry['status']:<8} {entry['outcome']}")
    print(json.dumps({k: v for k, v in summary.items() if k not in ("calls", "loop", "entries")}, ensure_ascii=False))


def build_runtime(args: argparse.Namespace) -> Runtime:
    if args.runtime == "http":
        if not args.config:
            raise DispatchError("--runtime http needs --config PATH (a JSON file with base_url, model, and api_key_env).")
        if args.effort:
            raise DispatchError("--effort applies to the claude and codex runtimes only.")
        return HttpRuntime(Path(args.config), None if args.model == CLI_DEFAULT_MODEL else args.model, args.timeout)
    if args.config:
        raise DispatchError("--config applies to --runtime http only.")
    if args.runtime == "codex":
        return CodexRuntime(args.codex, args.model, args.effort, CODEX_DEFAULT_TIMEOUT if args.timeout is None else args.timeout)
    return ClaudeRuntime(args.claude, args.model, args.effort, CLAUDE_DEFAULT_TIMEOUT if args.timeout is None else args.timeout)


def main(argv: list[str] | None = None) -> int:
    try:
        args = _parser().parse_args(argv)
        events = Events(Path(args.events), Path(args.prompts_dir) if args.prompts_dir else PROMPTS_DIR)
        runtime = build_runtime(args)
        handler = {"prefix": run_prefix, "prefix-batch": run_prefix_batch, "masked": run_masked, "branch": run_branch, "audit": run_audit, "challenge": run_challenge, "visual": run_visual}[args.command]
        summary = handler(args, events, runtime)
        print_summary(summary)
        return 0 if summary["ok"] else 1
    except DispatchError as exc:
        error = {"ok": False, "error": {"code": "dispatch_error", "message": str(exc)}}
    except (mr.Invalid, rp.ReviewDataError) as exc:
        error = {"ok": False, "error": {"code": "helper_error", "message": str(exc)}}
    except (OSError, UnicodeError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        error = {"ok": False, "error": {"code": "input_output_error", "message": f"{type(exc).__name__}: {exc}"}}
    print(json.dumps(error, ensure_ascii=False), file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
