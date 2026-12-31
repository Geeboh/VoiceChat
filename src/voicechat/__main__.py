from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

from . import __version__
from .config import load
from .platform_storage import WINDOWS, plain_path, private_directory_scope
from .server import Application, Server, STATIC, STATIC_ROUTES


def main(argv=None):
    parser = argparse.ArgumentParser(description="VoiceChat local application foundation")
    parser.add_argument("--config", help="Administrator-owned JSON configuration")
    parser.add_argument("--self-check", action="store_true", help="Check imports, static assets and optional configuration without network or writes")
    args = parser.parse_args(argv)
    try:
        if args.self_check:
            load(args.config, require_token=bool(args.config))
            for name in STATIC_ROUTES.values():
                if not (STATIC / name).is_file():
                    raise ValueError(f"Missing static asset: {name}")
            print(json.dumps({"application": "voicechat", "status": "ok", "version": __version__, "scope": "static self-check; no backend or hardware validation"}))
            return 0
        if WINDOWS:
            if not args.config:
                raise ValueError("Windows requires --config; use the Windows launcher")
            config_file = plain_path(args.config)
            with private_directory_scope(config_file.parent):
                config = load(config_file)
            for key in ("state_dir", "audio_dir"):
                root = plain_path(config[key])
                if not root.is_dir():
                    raise ValueError(f"Windows {key} must be created in a private NTFS root by the launcher")
                with private_directory_scope(root):
                    pass
        else:
            config = load(args.config or "/etc/voicechat/config.json")
        app = Application(config)
        server = Server((config["listen_host"], config["listen_port"]), app)
    except (OSError, ValueError) as exc:
        print(f"VoiceChat startup failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({"event": "startup", "application": "voicechat", "version": __version__,
                      "listen_host": config["listen_host"], "listen_port": config["listen_port"]}), file=sys.stderr, flush=True)
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        with app.lock:
            for token in app.active.values():
                token.cancel()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
