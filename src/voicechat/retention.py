"""Explicit, recoverable retention for locally generated library audio."""
from __future__ import annotations
from .platform_storage import linked

import logging
import threading
import time
import uuid

from .assets import AssetError, digest


MAX_CANDIDATES = 100
MAX_AGE_DAYS = 3650
PLAN_TTL_SECONDS = 300
CONFIRMATION = "MOVE TO TRASH"


class RetentionError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


class Retention:
    """Plan exact candidate scopes, then move only verified owned assets to Trash."""

    def __init__(self, assets, generation_studio, palette, clone_studio, *,
                 max_candidates=MAX_CANDIDATES, plan_ttl=PLAN_TTL_SECONDS):
        self.assets = assets
        self.studio = generation_studio
        self.palette = palette
        self.clone = clone_studio
        self.max_candidates = max_candidates
        self.plan_ttl = plan_ttl
        self.lock = threading.RLock()
        self.plans = {}

    def _receipt_hashes(self):
        receipts = set()
        try:
            for path in self.studio.root.iterdir():
                if linked(path) or not path.is_dir():
                    continue
                try:
                    state = self.studio._read(path.name)
                except Exception:
                    continue
                if state.get("status") == "complete":
                    receipts.add((state.get("asset_id"), state.get("merge_sha256"),
                                  state.get("output_sha256")))
        except OSError as exc:
            raise RetentionError("Generation receipts cannot be checked safely", 500) from exc
        return receipts

    def _palette_holds(self):
        try:
            state = self.palette._load()
            return {item["asset"]["asset_id"] for item in state["associations"].values()}
        except Exception as exc:
            raise RetentionError("Palette protections cannot be checked safely", 500) from exc

    def _clone_holds(self):
        try:
            return self.clone.protected_source_ids()
        except Exception as exc:
            raise RetentionError("Clone protections cannot be checked safely", 500) from exc

    def _candidates(self, age_days, now):
        receipts = self._receipt_hashes()
        palette_holds = self._palette_holds()
        clone_holds = self._clone_holds()
        threshold = now - age_days * 86400
        result, excluded = [], {
            "not_generated": 0, "unverified_origin": 0, "protected": 0,
            "palette_held": 0, "clone_held": 0, "too_new": 0,
            "integrity_mismatch": 0,
        }
        try:
            inventory = self.assets.inventory()
            for item in inventory["active"]:
                if item["kind"] != "generated":
                    excluded["not_generated"] += 1
                    continue
                receipt = (item["id"], item.get("source_sha256"), item["sha256"])
                if receipt not in receipts:
                    excluded["unverified_origin"] += 1
                    continue
                if item["pinned"] or item["in_use"]:
                    excluded["protected"] += 1
                    continue
                if item["id"] in palette_holds:
                    excluded["palette_held"] += 1
                    continue
                if item["id"] in clone_holds:
                    excluded["clone_held"] += 1
                    continue
                if item["created_at"] > threshold:
                    excluded["too_new"] += 1
                    continue
                path = self.assets.directory(item["id"])
                if set(child.name for child in path.iterdir()) != {"manifest.json", item["file"]}:
                    excluded["integrity_mismatch"] += 1
                    continue
                manifest_hash = digest(path / "manifest.json")
                media_path = path / item["file"]
                if digest(media_path) != item["sha256"] or media_path.stat().st_size != item["size_bytes"]:
                    excluded["integrity_mismatch"] += 1
                    continue
                result.append({"id": item["id"], "created_at": item["created_at"],
                               "size_bytes": item["size_bytes"], "manifest_sha256": manifest_hash,
                               "media_sha256": item["sha256"], "source_sha256": item["source_sha256"]})
        except (AssetError, OSError) as exc:
            raise RetentionError("Library inventory cannot be checked safely", 500) from exc
        result.sort(key=lambda item: item["id"])
        return result, excluded

    def preview(self, age_days):
        if type(age_days) is not int or not 1 <= age_days <= MAX_AGE_DAYS:
            raise RetentionError(f"age_days must be an integer from 1 to {MAX_AGE_DAYS}")
        with self.clone.lock, self.palette.lock, self.studio.lock, self.assets.lock, self.lock:
            candidates, excluded = self._candidates(age_days, time.time())
            if len(candidates) > self.max_candidates:
                raise RetentionError(f"Retention scope exceeds the {self.max_candidates}-asset limit", 413)
            plan_id = uuid.uuid4().hex
            self.plans = {key: plan for key, plan in self.plans.items() if plan["expires"] > time.monotonic()}
            self.plans[plan_id] = {"age_days": age_days, "candidates": candidates,
                                   "expires": time.monotonic() + self.plan_ttl}
            total_bytes = sum(item["size_bytes"] for item in candidates)
            logging.getLogger(__name__).info("retention.preview eligible=%d bytes=%d excluded=%d",
                                             len(candidates), total_bytes, sum(excluded.values()))
            return {"plan_id": plan_id, "age_days": age_days,
                    "expires_in_seconds": self.plan_ttl, "candidate_count": len(candidates),
                    "total_bytes": total_bytes,
                    "candidates": [{"id": item["id"], "created_at": item["created_at"],
                                    "size_bytes": item["size_bytes"]} for item in candidates],
                    "excluded_counts": excluded}

    def move_to_trash(self, plan_id, confirmation):
        valid_plan_id = (isinstance(plan_id, str) and len(plan_id) == 32
                         and all(char in "0123456789abcdef" for char in plan_id))
        if not valid_plan_id or not isinstance(confirmation, str):
            raise RetentionError("A current preview and exact confirmation are required")
        with self.clone.lock, self.palette.lock, self.studio.lock, self.assets.lock, self.lock:
            plan = self.plans.get(plan_id)
            if confirmation != CONFIRMATION or plan is None or plan["expires"] < time.monotonic():
                raise RetentionError("A current preview and exact confirmation are required")
            candidates, _ = self._candidates(plan["age_days"], time.time())
            if candidates != plan["candidates"]:
                self.plans.pop(plan_id, None)
                raise RetentionError("The retention scope changed; preview it again", 409)
            moved = []
            all_ids = [item["id"] for item in candidates]
            failure = None
            for identifier in all_ids:
                try:
                    self.assets.trash(identifier)
                except (AssetError, OSError) as exc:
                    failure = exc
                    break
                moved.append(identifier)
            not_moved = all_ids[len(moved):]
            self.plans.pop(plan_id, None)
            result = {"status": "complete" if not not_moved else "partial",
                      "moved": moved, "not_moved": not_moved,
                      "moved_count": len(moved), "not_moved_count": len(not_moved)}
            logging.getLogger(__name__).info("retention.trash status=%s moved=%d not_moved=%d",
                                             result["status"], len(moved), len(not_moved))
            if failure is not None:
                result["status"] = "partial"
                result["error"] = "One or more assets could not be moved; preview the remaining scope again."
                logging.getLogger(__name__).warning("retention.trash_io_failure moved=%d not_moved=%d",
                                                    len(moved), len(not_moved))
            return result
