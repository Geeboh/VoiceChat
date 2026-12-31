"""Configuration is administrator-owned; credentials are never sent to the UI."""
from __future__ import annotations

import copy
import ipaddress
import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

from .clone_studio import validate_clone_config
from .model_qualification import validate_identity


DEFAULTS = {
    "listen_host": "127.0.0.1", "listen_port": 8765, "access_token": "",
    "allowed_origins": [], "state_dir": "/var/lib/voicechat",
    "audio_dir": "/opt/models/voice-chat/voicechat-assets",
    "max_upload_bytes": 32 * 1024 * 1024, "max_audio_seconds": 600,
    "llm": {"base_url": "", "model": "", "api_key_env": "", "timeout_seconds": 120,
            "json_response_format": False, "strict_json_schema": False, "read_only_voice_tools": False,
            "allow_session_voice_writes": False,
            "framed_segments": False,
            "max_tokens": 1024, "reasoning_effort": "", "serving_identity": None},
    "tts": {"base_url": "http://127.0.0.1:8080", "voice": "ryan", "language": "English",
            "runtime_id": "", "model_revision": "",
            "sample_rate": 24000, "timeout_seconds": 120, "max_new_tokens": 2048,
            "supports_instructions": True, "normalize_pronunciation": False},
    "clone_studio": {"enabled": False, "base_url": "http://127.0.0.1:8082", "model_id": "",
                     "max_reference_seconds": 30, "timeout_seconds": 30},
    "stt": {"base_url": "", "language": "en", "timeout_seconds": 120},
}

if os.name == "nt":
    local = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "VoiceChat"
    DEFAULTS.update(state_dir=str(local / "state"), audio_dir=str(local / "assets"))


def validate_url(value: str) -> None:
    if not value:
        return
    p = urlsplit(value)
    if p.scheme not in {"http", "https"} or not p.hostname or p.username or p.password:
        raise ValueError("Backend URLs must be HTTP(S), with no embedded credentials")
    if p.query or p.fragment or any(c in value for c in "\r\n\x00"):
        raise ValueError("Backend base URLs cannot contain query strings, fragments or controls")
    _ = p.port  # Validate the numeric port.


def load(path: str | Path | None = None, *, require_token: bool = True) -> dict:
    config = copy.deepcopy(DEFAULTS)
    if path:
        incoming = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(incoming, dict):
            raise ValueError("Configuration must be a JSON object")
        unknown = set(incoming) - set(DEFAULTS)
        if unknown:
            raise ValueError("Unknown configuration keys: " + ", ".join(sorted(unknown)))
        for key, value in incoming.items():
            if key in {"llm", "tts", "stt", "clone_studio"}:
                if not isinstance(value, dict) or set(value) - set(DEFAULTS[key]):
                    raise ValueError(f"Unknown or invalid {key} configuration")
                config[key].update(value)
            else:
                config[key] = value
    # The foundation is deliberately a loopback application, served through a LAN TLS proxy.
    try:
        is_loopback = ipaddress.ip_address(config["listen_host"]).is_loopback
    except ValueError:
        is_loopback = False
    if not is_loopback:
        raise ValueError("listen_host must be a loopback address; use the documented LAN HTTPS proxy")
    if not isinstance(config["listen_port"], int) or not 1024 <= config["listen_port"] <= 65535:
        raise ValueError("listen_port must be in 1024..65535")
    if not isinstance(config["access_token"], str) or (require_token and len(config["access_token"]) < 32):
        raise ValueError("Set a random access_token containing at least 32 characters")
    origins = config["allowed_origins"]
    if not isinstance(origins, list) or any(not isinstance(o, str) for o in origins):
        raise ValueError("allowed_origins must be a list of exact HTTPS origins")
    for origin in origins:
        p = urlsplit(origin)
        if (p.scheme != "https" or not p.hostname or p.username or p.password or p.path or p.query or p.fragment
                or any(c in origin for c in "\r\n\x00")):
            raise ValueError("allowed_origins entries must be exact HTTPS origins without a trailing slash")
        _ = p.port
    for key in ("state_dir", "audio_dir"):
        if not isinstance(config[key], str) or not Path(config[key]).is_absolute() or Path(config[key]) == Path(Path(config[key]).anchor):
            raise ValueError(f"{key} must be an absolute dedicated directory")
    for key, low, high in (("max_upload_bytes", 1024, 128 * 1024 * 1024), ("max_audio_seconds", 1, 1800)):
        if type(config[key]) is not int or not low <= config[key] <= high:
            raise ValueError(f"{key} is outside the supported bounds")
    for name in ("llm", "tts", "stt"):
        block = config[name]
        if not isinstance(block["base_url"], str):
            raise ValueError(f"{name}.base_url must be a string")
        validate_url(block["base_url"])
        if type(block["timeout_seconds"]) is not int or not 5 <= block["timeout_seconds"] <= 600:
            raise ValueError(f"{name}.timeout_seconds must be in 5..600")
    pins = [config["tts"][key] for key in ("runtime_id", "model_revision")]
    if (any(not isinstance(pin, str) or len(pin) > 160 or pin != pin.strip() or
            (pin and not pin.isprintable()) for pin in pins) or bool(pins[0]) != bool(pins[1])):
        raise ValueError("Set both tts.runtime_id and tts.model_revision to bounded printable identifiers, or leave both empty")
    if pins[0] and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", pins[0]):
        raise ValueError("tts.runtime_id must be a voice-library identifier (letters, digits, '.', '_', ':' or '-')")
    if config["tts"]["sample_rate"] != 24000:
        raise ValueError("This qwentts adapter requires 24000 Hz mono PCM")
    if type(config["tts"]["supports_instructions"]) is not bool:
        raise ValueError("tts.supports_instructions must be boolean")
    if type(config["tts"]["normalize_pronunciation"]) is not bool:
        raise ValueError("tts.normalize_pronunciation must be boolean")
    if type(config["llm"]["json_response_format"]) is not bool:
        raise ValueError("llm.json_response_format must be boolean")
    if type(config["llm"]["strict_json_schema"]) is not bool:
        raise ValueError("llm.strict_json_schema must be boolean")
    if type(config["llm"]["framed_segments"]) is not bool:
        raise ValueError("llm.framed_segments must be boolean")
    if config["llm"]["framed_segments"] and not config["llm"]["strict_json_schema"]:
        raise ValueError("llm.framed_segments requires strict_json_schema")
    if type(config["llm"]["read_only_voice_tools"]) is not bool:
        raise ValueError("llm.read_only_voice_tools must be boolean")
    if type(config["llm"]["allow_session_voice_writes"]) is not bool:
        raise ValueError("llm.allow_session_voice_writes must be boolean")
    if config["llm"]["allow_session_voice_writes"] and not config["llm"]["read_only_voice_tools"]:
        raise ValueError("llm.allow_session_voice_writes requires read_only_voice_tools")
    for block, key in (("llm", "model"), ("llm", "api_key_env"), ("tts", "voice"),
                       ("tts", "language"), ("stt", "language")):
        if not isinstance(config[block][key], str) or len(config[block][key]) > 256:
            raise ValueError(f"Invalid {block}.{key}")
    for block, key in (("llm", "max_tokens"), ("tts", "max_new_tokens")):
        if type(config[block][key]) is not int or not 32 <= config[block][key] <= 8192:
            raise ValueError(f"{block}.{key} must be in 32..8192")
    reasoning_effort = config["llm"]["reasoning_effort"]
    if not isinstance(reasoning_effort, str) or reasoning_effort not in {"", "none", "low", "medium", "high"}:
        raise ValueError("llm.reasoning_effort must be empty, none, low, medium or high")
    identity = config["llm"]["serving_identity"]
    if identity is not None:
        if not isinstance(identity, dict) or set(identity) & {"role", "system_prompt_sha256"}:
            raise ValueError("llm.serving_identity must contain only the administrative serving identity")
        validate_identity({**identity, "role": "conversation", "system_prompt_sha256": "0" * 64})
        if identity["checkpoint"] != config["llm"]["model"]:
            raise ValueError("llm.serving_identity checkpoint must match llm.model")
    validate_clone_config(config)
    return config
