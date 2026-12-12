"""Actions of a single local desk, shared by all open pages."""
from __future__ import annotations

import secrets
import threading
import time

from discovery import classify
from github_api import NoToken
from records import Invalid, Ledger, identify, normalize, now


class Desk:
    def __init__(self, store: Ledger, github):
        self.store = store
        self.github = github
        self.previews = {}
        self.lock = threading.RLock()
        self.sync_lock = threading.Lock()
        self.stopped = threading.Event()
        self.github.cancelled = self.stopped.is_set
        self.progress = {"running": False, "failed": {}}

    def items(self):
        return self.store.items()

    def note(self, uid, value, base=None):
        with self.lock:
            self.active()
            self.store.note(uid, value, base)

    def draft(self, edit):
        with self.lock:
            self.active()
            self.store.draft(edit)

    def finish(self, edit):
        with self.lock:
            self.active()
            if edit is not None:
                self.store.note(edit["id"], edit["note"], edit["base"])
            else:
                # All changes have already committed. Verify write access before retiring the service.
                with self.store.connect() as con:
                    con.execute("BEGIN IMMEDIATE")
            self.stopped.set()

    def preview(self, url):
        identify(url)
        item = normalize(self.github.get(url))
        if item["url"].casefold() != url.rstrip("/").casefold():
            raise Invalid("链接与原 Issue 不匹配。")
        key = secrets.token_urlsafe(24)
        with self.lock:
            self.previews = {k: pair for k, pair in self.previews.items() if pair[0] > time.monotonic()}
            self.previews[key] = time.monotonic() + 600, item
        return dict(item, key=key)

    def confirm(self, key):
        with self.lock:
            self.active()
            expires, item = self.previews.pop(key, (0, None))
            if expires <= time.monotonic():
                raise Invalid("请重新预览原链接。")
            self.store.register(item, None)
            return item["id"]

    def active(self):
        if self.stopped.is_set():
            raise Invalid("服务已退出。")

    def decide(self, uid, action):
        with self.lock:
            self.active()
            self.store.decide(uid, action)

    def snapshot(self):
        with self.lock:
            return {**self.progress, "failed": dict(self.progress["failed"])}

    def _scan(self, repo, discover, known, ignored):
        candidates, selected = [], {}
        if discover:
            for raw in self.github.open_issues(repo):
                uid = str(raw.get("id"))
                kind = classify(raw)
                if uid in ignored or not (kind or uid in known):
                    continue
                parent = normalize(raw)
                if parent["repo"].casefold() != repo.casefold():
                    raise Invalid("仓库与原链接不匹配。")
                if kind == "review" and uid not in known:
                    candidates.append(parent)
                else:
                    selected[uid] = raw
            with self.lock:
                self.active()
                self.store.replace_reviews(repo, candidates)
        errors = []
        for uid in dict.fromkeys([*selected, *known]):
            self.active()
            old = known.get(uid)
            parent, tickets, error = None, None, None
            try:
                raw = selected[uid] if uid in selected else self.github.get(old["url"])
                fresh = normalize(raw)
                if old and (fresh["id"] != uid or fresh["url"].casefold() != old["url"].casefold()):
                    raise Invalid("原件身份已变化，请核对链接。")
                if old and old["updated"] == fresh["updated"] and old["title"] == fresh["title"]:
                    fresh["summary"] = old["summary"]
                parent = fresh
                complete = [normalize(r, child=True) for r in self.github.tickets(raw)]
                if len({t["id"] for t in complete}) != len(complete):
                    raise Invalid("工单分页有重复，请重新同步。")
                tickets = complete
            except Invalid as exc:
                error = ("工单未更新 · " if parent else "未更新 · ") + str(exc)
                errors.append(error)
            with self.lock:
                self.active()
                if not old:
                    if not parent:
                        continue
                    self.store.register(parent, None)
                    old = dict(parent, history=[])
                    self.progress["added"] += 1
                elif parent:
                    if parent["state"] != old["state"]:
                        self.progress["closed" if parent["state"] == "closed" else "reopened"] += 1
                    elif (any(old[k] != parent[k] for k in parent) or
                          (tickets is not None and tickets != old["tickets"])):
                        self.progress["updated"] += 1
                self.store.refresh(old, parent, tickets, error)
        return errors[0] if errors else None

    def sync(self, retry=None):
        self.active()
        if not self.sync_lock.acquire(blocking=False):
            # Two simultaneous page loads share a single run.
            with self.sync_lock:
                return self.snapshot()
        with self.lock:
            failed = dict(self.progress["failed"]) if retry else {}
            if retry and (not isinstance(retry, str) or retry not in failed):
                self.sync_lock.release()
                raise Invalid("只能重试本轮未完成的仓库。")
            status = self.progress = dict(running=True, done=0, total=0, current="", scanned=[], added=0, updated=0,
                                          closed=0, reopened=0, pending=0, failed=failed, message="", errors=0)
        try:
            with self.lock:
                self.active()
                undelivered = self.store.recover()
            existing = {}
            for row in self.items():
                existing.setdefault(row["repo"].casefold(), {})[row["id"]] = row
            ignored = self.store.ignored()
            allow_known = True
            try:
                owners = {r.casefold(): r for r in self.github.owned()} if hasattr(self.github, "owned") else {}
            except Invalid as exc:
                status["message"] = str(exc)
                allow_known = isinstance(exc, NoToken)
                owners = {}
            repos = dict(owners)
            # Previously registered parents still need an explicit check if not in the open list.
            if allow_known:
                for key, values in existing.items():
                    repos.setdefault(key, next(iter(values.values()))["repo"])
            if retry and allow_known:
                repos = {k: name for k, name in repos.items() if name.casefold() == retry.casefold()}
                if repos:
                    with self.lock:
                        failed.pop(retry)
            status["total"] = len(repos)
            for key, repo in repos.items():
                self.active()
                status["current"] = repo
                try:
                    problem = self._scan(repo, key in owners, existing.get(key, {}), ignored)
                except Invalid as exc:
                    self.active()
                    problem = str(exc)
                with self.lock:
                    if problem:
                        failed[repo] = problem
                    if key in owners:
                        status["scanned"] = sorted([*status["scanned"], repo], key=str.casefold)
                    status["done"] += 1
            status["pending"] = len(self.store.reviews())
            status["errors"] = len(failed) + undelivered + int(bool(status["message"]))
        finally:
            with self.lock:
                status.update(running=False, current="", at=now())
            self.sync_lock.release()
        return self.snapshot()


def publication(remote, receipt: dict) -> tuple[dict, str]:
    """Resolve one confirmed publish. A lookup must never generate a new publication time."""
    from records import stamp
    if not isinstance(receipt, dict) or receipt.get("result", "confirmed") != "confirmed":
        raise Invalid("发布结果待核对，不能直接登记。")
    observed = receipt.get("issue", receipt)
    if not isinstance(observed, dict) or "pull_request" in observed or observed.get("kind", "issue") != "issue":
        raise Invalid("仅支持 GitHub Issue，不能登记 PR。")
    url = observed.get("html_url") or observed.get("url")
    repo, num = identify(url)
    if observed.get("parent_issue_url") or observed.get("parent_id") or observed.get("parent"):
        raise Invalid("请提供主 Issue。")
    if observed.get("created_at") and isinstance(observed.get("summary"), str) and observed["summary"].strip():
        confirmed = normalize(dict(observed, body=observed["summary"]))
    elif not observed.get("created_at") or "body" not in observed:
        confirmed = normalize(remote.get(url))
        if (confirmed["url"].lower() != f"https://github.com/{repo}/issues/{num}".lower()
                or str(observed.get("id", confirmed["id"])) != confirmed["id"]
                or observed.get("number", observed.get("issue_number", num)) != num):
            raise Invalid("待核对，回执与原件不匹配。")
    else:
        confirmed = normalize(observed)
    event = receipt.get("published_at") or confirmed["created"]
    return confirmed, stamp(event)
