"""Read only github.com issues. No arbitrary endpoints, redirects, disk responses or auth logging."""
import json
import os
import re
import time
from http.client import HTTPSConnection, HTTPException

import protected_store
from records import Invalid, identify


class NoToken(Invalid):
    """The list of owned repositories requires an authenticated identity."""


class GitHub:
    def __init__(self, fetch=None, *, db=None, credential=None):
        self.db = db
        self.credential = credential
        self._fetch = fetch or self._get_json
        self.cancelled = lambda: False
        self.retry_at = 0

    def _token(self):
        if self.credential is not None:
            return self.credential()
        if self.db is not None:
            sealed = protected_store.load(self.db)
            if sealed is not None:
                return sealed
        fallback = (os.getenv("SPEC_TRACKER_GITHUB_TOKEN") or os.getenv("GH_TOKEN") or
                    os.getenv("GITHUB_TOKEN"))
        if not fallback:
            return None
        if not re.fullmatch(r"[!-~]+", fallback):
            raise Invalid("GitHub 环境凭据格式无效。")
        return fallback.encode("ascii")

    def _get_json(self, path):
        if time.time() < self.retry_at:
            raise Invalid("GitHub 请求受限，请稍后再试。")
        token = self._token()
        conn = HTTPSConnection("api.github.com", timeout=10)
        headers = {"User-Agent": "SpecTracker-Local", "Accept": "application/vnd.github+json",
                   "X-GitHub-Api-Version": "2026-03-10"}
        if token:
            headers["Authorization"] = b"Bearer " + token
        try:
            conn.request("GET", path, headers=headers)
            response = conn.getresponse()
            if response.status in (403, 429) and (response.status == 429 or
                    response.getheader("X-RateLimit-Remaining") == "0" or response.getheader("Retry-After")):
                self.retry_at = time.time() + int(response.getheader("Retry-After") or 60)
                if response.getheader("X-RateLimit-Remaining") == "0":
                    self.retry_at = max(self.retry_at, int(response.getheader("X-RateLimit-Reset") or 0))
                raise Invalid("GitHub 请求受限，请稍后再试。")
            if response.status == 401:
                raise Invalid("GitHub 授权失效，请重新导入管理台凭据或检查 SPEC_TRACKER_GITHUB_TOKEN。")
            if response.status in (403, 404, 410):
                raise Invalid("无法访问原件，请检查链接和仓库读取权限。")
            if response.status != 200:
                raise Invalid("GitHub 暂时无法读取，请稍后再试。")
            body = response.read(12 * 1024 * 1024)
            if token and token in body:
                raise Invalid("GitHub 响应包含凭据信息，已丢弃。")
            return json.loads(body)
        except Invalid:
            raise
        except (OSError, HTTPException, ValueError):
            raise Invalid("网络或 GitHub 响应异常，请检查连接。") from None
        finally:
            headers.clear()
            conn.close()

    def get(self, url):
        repo, num = identify(url)
        return self.fetch(f"/repos/{repo}/issues/{num}")

    def tickets(self, parent):
        repo, num = identify(parent["html_url"])
        expected = (parent.get("sub_issues_summary") or {}).get("total")
        if expected == 0:
            return []
        result = []
        for page in range(1, 101):
            rows = self.fetch(f"/repos/{repo}/issues/{num}/sub_issues?per_page=30&page={page}")
            if not isinstance(rows, list):
                break
            result.extend(rows)
            if len(rows) < 30 or len(result) == expected:
                if expected is None or len(result) == expected:
                    return result
                break
        raise Invalid("未取得完整工单，请重新同步。")

    def fetch(self, path):
        if self.cancelled():
            raise Invalid("同步已停止。")
        return self._fetch(path)

    def _pages(self, path):
        page, rows, seen = 1, [], set()
        while True:
            batch = self.fetch(f"{path}&per_page=100&page={page}")
            if not isinstance(batch, list) or not all(isinstance(x, dict) for x in batch):
                raise Invalid("GitHub 分页数据异常。")
            for item in batch:
                key = item.get("id") or item.get("full_name")
                if not key or key in seen:
                    raise Invalid("分页有重复或缺失，请重新同步。")
                seen.add(key)
            rows.extend(batch)
            if len(batch) < 100:
                return rows
            page += 1

    def login(self):
        if self._fetch == self._get_json and not self._token():
            raise NoToken("请配置 SPEC_TRACKER_GITHUB_TOKEN 后重新启动管理台。")
        user = self.fetch("/user")
        login = user.get("login") if isinstance(user, dict) else None
        if not isinstance(login, str) or not re.fullmatch("[A-Za-z0-9-]+", login):
            raise Invalid("无法确认 GitHub 账号。")
        return login

    def owned(self):
        login = self.login()
        repos = self._pages("/user/repos?affiliation=owner&visibility=all&sort=full_name")
        result = []
        for repo in repos:
            name = repo.get("full_name")
            if not isinstance(name, str):
                raise Invalid("未取得完整仓库名称。")
            identify(f"https://github.com/{name}/issues/1")
            if name.partition("/")[0].casefold() == login.casefold():
                result.append(name)
        return result

    def open_issues(self, repo):
        identify(f"https://github.com/{repo}/issues/1")
        return self._pages(f"/repos/{repo}/issues?state=open&sort=created&direction=asc")


def import_credential(source, db, owner):
    """Authenticate the single selected entry before replacing any encrypted copy."""
    token = protected_store.read_entry(source)
    login = GitHub(credential=lambda: token).login()
    if login.casefold() != owner.casefold():
        raise Invalid("登录账号与预期账号不匹配，未更新加密凭据。")
    protected_store.save(db, token)
