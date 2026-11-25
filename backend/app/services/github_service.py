from __future__ import annotations

import difflib
import logging
import os
import re
from pathlib import Path
from typing import Any, Literal, Optional
from uuid import uuid4

import httpx

logger = logging.getLogger(__name__)

_INDEXABLE_EXTENSIONS = {
    ".ts", ".tsx", ".js", ".jsx", ".mjs", ".py", ".html", ".vue", ".svelte",
}

_SKIP_DIR_PARTS = {
    "node_modules", ".git", "dist", "build", ".next", "venv", ".venv", "__pycache__", "coverage", "vendor",
}


class GitHubService:
    """
    Fetches repository source/test files from GitHub (or an authorized local path),
    computes line-accurate unified `git diff` patches against real file contents,
    and opens human-approved Pull Requests when `GITHUB_TOKEN` is configured.
    """

    def __init__(self, github_token: Optional[str] = None) -> None:
        self._token = (github_token or os.getenv("GITHUB_TOKEN") or "").strip() or None

    @staticmethod
    def parse_github_owner_repo(repo_url: str) -> Optional[tuple[str, str]]:
        cleaned = repo_url.strip().rstrip("/")
        m = re.match(
            r"""^https?://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git|/tree/.*)?$""",
            cleaned,
            re.I,
        )
        if m:
            return m.group(1), m.group(2)
        m_ssh = re.match(r"""^git@github\.com:([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?$""", cleaned)
        if m_ssh:
            return m_ssh.group(1), m_ssh.group(2)
        return None

    def _headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "AgentSwarm-RAG-Indexer/1.0",
        }
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        return headers

    @staticmethod
    def _is_indexable_path(file_path: str) -> bool:
        norm = file_path.replace("\\", "/").lstrip("/")
        parts = norm.split("/")
        if any(p in _SKIP_DIR_PARTS for p in parts):
            return False
        ext = Path(norm).suffix.lower()
        return ext in _INDEXABLE_EXTENSIONS

    @staticmethod
    def _priority_rank(file_path: str, test_directory: str = "e2e") -> tuple[int, int]:
        low = file_path.lower()
        clean_td = test_directory.strip("/ ").lower()
        if clean_td and (low.startswith(f"{clean_td}/") or f"/{clean_td}/" in low):
            return (0, len(file_path))
        if any(tok in low for tok in (".spec.", ".test.", ".cy.", "test_", "/e2e/", "/tests/", "/cypress/")):
            return (1, len(file_path))
        if low.endswith((".tsx", ".jsx", ".vue", ".svelte", ".html")):
            return (2, len(file_path))
        return (3, len(file_path))

    def fetch_repository_files(
        self,
        repo_url: str,
        branch: str = "main",
        test_directory: str = "e2e",
        max_files: int = 45,
    ) -> list[dict[str, str]]:
        """
        Fetch indexable test specs and UI/backend source files from GitHub REST API
        (works on public repos without a token and private repos with `GITHUB_TOKEN`),
        or from an existing local directory path if provided.
        """
        local_candidate = Path(repo_url.strip())
        if not repo_url.startswith(("http://", "https://", "git@")) and local_candidate.exists() and local_candidate.is_dir():
            return self._read_local_directory(local_candidate, test_directory=test_directory, max_files=max_files)

        parsed = self.parse_github_owner_repo(repo_url)
        if not parsed:
            raise ValueError(
                f"Unsupported repository URL '{repo_url}'. Provide a GitHub URL like https://github.com/org/repo."
            )
        owner, repo = parsed

        with httpx.Client(timeout=10.0, follow_redirects=True, headers=self._headers()) as client:
            tree_url = f"https://api.github.com/repos/{owner}/{repo}/git/trees/{branch}?recursive=1"
            resp = client.get(tree_url)
            if resp.status_code == 404 and branch == "main":
                branch = "master"
                resp = client.get(f"https://api.github.com/repos/{owner}/{repo}/git/trees/{branch}?recursive=1")
            resp.raise_for_status()
            tree_data = resp.json()

            blobs = [
                item["path"]
                for item in tree_data.get("tree", [])
                if item.get("type") == "blob"
                and int(item.get("size") or 0) <= 180_000
                and self._is_indexable_path(str(item.get("path") or ""))
            ]
            blobs.sort(key=lambda p: self._priority_rank(p, test_directory=test_directory))
            selected = blobs[: max(1, max_files)]

            results: list[dict[str, str]] = []
            for rel_path in selected:
                raw_url = f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/{rel_path}"
                file_resp = client.get(raw_url)
                if file_resp.status_code == 200 and file_resp.text.strip():
                    results.append({"file_path": rel_path, "content": file_resp.text})
            return results

    def _read_local_directory(
        self,
        root: Path,
        test_directory: str = "e2e",
        max_files: int = 45,
    ) -> list[dict[str, str]]:
        candidates: list[tuple[str, Path]] = []
        for path in root.rglob("*"):
            if not path.is_file():
                continue
            rel = path.relative_to(root).as_posix()
            if not self._is_indexable_path(rel):
                continue
            try:
                if path.stat().st_size > 180_000:
                    continue
            except OSError:
                continue
            candidates.append((rel, path))

        candidates.sort(key=lambda pair: self._priority_rank(pair[0], test_directory=test_directory))
        results: list[dict[str, str]] = []
        for rel, full_path in candidates[: max(1, max_files)]:
            try:
                text_content = full_path.read_text(encoding="utf-8", errors="ignore")
                if text_content.strip():
                    results.append({"file_path": rel, "content": text_content})
            except OSError:
                continue
        return results

    @staticmethod
    def _replace_selector_in_line(
        line: str,
        failed_selector: str,
        healed_selector: str,
        framework: Literal["playwright", "cypress", "selenium"],
    ) -> str:
        """Produce a clean drop-in line replacement preserving indentation and chained actions."""
        if framework == "playwright" and healed_selector.startswith(("page.", "getBy")):
            expr = healed_selector if healed_selector.startswith("page.") else f"page.{healed_selector}"
            pattern = re.compile(
                r"""page\.(?:locator|getBy[A-Za-z]+)\(\s*['"`]""" + re.escape(failed_selector) + r"""['"`][^)]*\)"""
            )
            if pattern.search(line):
                return pattern.sub(expr, line, count=1)

        if framework == "cypress" and healed_selector.startswith("cy."):
            pattern = re.compile(r"""cy\.get\(\s*['"`]""" + re.escape(failed_selector) + r"""['"`][^)]*\)""")
            if pattern.search(line):
                return pattern.sub(healed_selector, line, count=1)

        if failed_selector in line:
            return line.replace(failed_selector, healed_selector, 1)

        stripped_core = failed_selector.lstrip("#.")
        if stripped_core and stripped_core in line:
            return line.replace(stripped_core, healed_selector, 1)

        indent = re.match(r"^\s*", line).group(0)
        if framework == "cypress":
            return f"{indent}{healed_selector}.click();"
        if framework == "selenium":
            return f"{indent}target = driver.find_element({healed_selector})"
        expr = healed_selector if healed_selector.startswith("page.") else f"page.{healed_selector}"
        return f"{indent}await {expr}.click();"

    @classmethod
    def build_unified_diff(
        cls,
        *,
        file_path: str,
        failed_selector: str,
        healed_selector: str,
        framework: Literal["playwright", "cypress", "selenium"] = "playwright",
        chunk_content: Optional[str] = None,
        chunk_start_line: int = 1,
    ) -> tuple[str, Optional[str]]:
        """
        Generate a genuine unified `git diff` with accurate line numbers when
        `chunk_content` comes from `CodeRetriever`, plus the patched content.
        """
        clean_path = file_path.replace("\\", "/").lstrip("/")
        if chunk_content:
            orig_lines = chunk_content.splitlines()
            new_lines = list(orig_lines)
            replaced = False
            stripped = failed_selector.lstrip("#.")
            for i, ln in enumerate(orig_lines):
                if failed_selector in ln or (stripped and len(stripped) >= 3 and stripped in ln):
                    new_lines[i] = cls._replace_selector_in_line(ln, failed_selector, healed_selector, framework)
                    replaced = True
                    break

            if replaced:
                raw_diff = list(
                    difflib.unified_diff(
                        orig_lines,
                        new_lines,
                        fromfile=f"a/{clean_path}",
                        tofile=f"b/{clean_path}",
                        lineterm="",
                        n=2,
                    )
                )
                if chunk_start_line > 1:
                    offset = chunk_start_line - 1
                    adjusted: list[str] = []
                    for dline in raw_diff:
                        m = re.match(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)$", dline)
                        if m:
                            s1 = int(m.group(1)) + offset
                            c1 = m.group(2)
                            s2 = int(m.group(3)) + offset
                            c2 = m.group(4)
                            left = f"{s1},{c1}" if c1 else str(s1)
                            right = f"{s2},{c2}" if c2 else str(s2)
                            adjusted.append(f"@@ -{left} +{right} @@{m.group(5)}")
                        else:
                            adjusted.append(dline)
                    raw_diff = adjusted
                header = f"diff --git a/{clean_path} b/{clean_path}"
                return "\n".join([header, *raw_diff]), "\n".join(new_lines)

        if framework == "cypress":
            old_line = f"-  cy.get('{failed_selector}').click();"
            new_line = f"+  {healed_selector}.click();"
        elif framework == "selenium":
            old_line = f'-    target = driver.find_element(By.CSS_SELECTOR, "{failed_selector}")'
            new_line = f"+    target = driver.find_element({healed_selector})"
        else:
            expr = healed_selector if healed_selector.startswith("page.") else f"page.{healed_selector}"
            old_line = f"-  await page.locator('{failed_selector}').click();"
            new_line = f"+  await {expr}.click();"

        fallback_diff = "\n".join(
            [
                f"diff --git a/{clean_path} b/{clean_path}",
                f"--- a/{clean_path}",
                f"+++ b/{clean_path}",
                "@@ -1,1 +1,1 @@",
                old_line,
                new_line,
            ]
        )
        return fallback_diff, None

    def create_pull_request(
        self,
        *,
        repo_url: str,
        base_branch: str,
        file_path: str,
        failed_selector: str,
        healed_selector: str,
        framework: Literal["playwright", "cypress", "selenium"],
        pr_title: str,
        pr_body: str,
        human_approved: bool = False,
    ) -> dict[str, Any]:
        """
        Open a real GitHub Pull Request patching `file_path` via PyGithub.
        Strictly gated on `human_approved=True` and `GITHUB_TOKEN`.
        """
        if not human_approved:
            raise ValueError("Human approval (`human_approved=True`) is required before opening a GitHub Pull Request.")
        if not self._token:
            raise ValueError("GITHUB_TOKEN environment variable is not configured on the backend.")

        parsed = self.parse_github_owner_repo(repo_url)
        if not parsed:
            raise ValueError(f"Cannot open GitHub Pull Request for non-GitHub repository '{repo_url}'.")

        from github import Auth, Github

        owner, repo_name = parsed
        gh = Github(auth=Auth.Token(self._token))
        gh_repo = gh.get_repo(f"{owner}/{repo_name}")

        base_ref = gh_repo.get_branch(base_branch)
        proposed_branch = f"agentswarm/heal-{uuid4().hex[:6]}"
        gh_repo.create_git_ref(ref=f"refs/heads/{proposed_branch}", sha=base_ref.commit.sha)

        clean_path = file_path.replace("\\", "/").lstrip("/")
        file_obj = gh_repo.get_contents(clean_path, ref=proposed_branch)
        original_text = file_obj.decoded_content.decode("utf-8")

        _, patched_text = self.build_unified_diff(
            file_path=clean_path,
            failed_selector=failed_selector,
            healed_selector=healed_selector,
            framework=framework,
            chunk_content=original_text,
            chunk_start_line=1,
        )
        if not patched_text or patched_text == original_text:
            raise ValueError(f"Selector '{failed_selector}' was not found inside '{clean_path}' on branch '{base_branch}'.")

        gh_repo.update_file(
            path=clean_path,
            message=pr_title,
            content=patched_text,
            sha=file_obj.sha,
            branch=proposed_branch,
        )
        pr = gh_repo.create_pull(
            title=pr_title,
            body=pr_body,
            head=proposed_branch,
            base=base_branch,
        )
        return {
            "pr_number": pr.number,
            "pr_url": pr.html_url,
            "branch": proposed_branch,
            "file_path": clean_path,
            "state": pr.state,
        }
