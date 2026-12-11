from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from . import __version__
from .config import load
from .server import Application, Server, STATIC


def main(argv=None):
    parser = argparse.ArgumentParser(description="VoiceChat local application foundation")
    parser.add_argument("--config", help="Administrator-owned JSON configuration")
    parser.add_argument("--self-check", action="store_true", help="Check imports, static assets and optional configuration without network or writes")
    args = parser.parse_args(argv)
    try:
        if args.self_check:
            load(args.config, require_token=bool(args.config))
            for name in ("index.html", "app.js", "style.css", "continuous-turn.js", "clone-studio.js"):
                if not (STATIC / name).is_file():
                    raise ValueError(f"Missing static asset: {name}")
            print(json.dumps({"application": "voicechat", "status": "ok", "version": __version__, "scope": "static self-check; no backend or hardware validation"}))
            return 0
        config = load(args.config or "/etc/voicechat/config.json")
        app = Application(config)
        app.clone_studio.start()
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
            for tokens in app.active.values():
                for token in tokens:
                    token.cancel()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
