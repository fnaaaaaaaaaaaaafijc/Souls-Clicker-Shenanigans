"""Build and publish a production (non-Dev) Windows executable to GitHub Releases."""
from __future__ import annotations

import http.client
import json
import re
import shutil
import socket
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from pathlib import Path
from typing import Callable

from core import APP_VERSION

API_BASE = "https://api.github.com"
API_VERSION = "2026-03-10"
PRODUCT_NAME = "Souls Clicker Shenanigans"


class GitHubPublishError(RuntimeError):
    """An error returned by GitHub or the release publishing workflow."""


def validate_repository(repository: str) -> tuple[str, str]:
    value = (repository or "").strip().strip("/")
    match = re.fullmatch(r"([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)", value)
    if not match or match.group(1) in {".", ".."} or match.group(2) in {".", ".."}:
        raise ValueError("Enter the GitHub repository as owner/repository, for example username/souls-clicker-shenanigans.")
    return match.group(1), match.group(2)


def normalize_version(version: str) -> str:
    value = (version or "").strip()
    if value.lower().startswith("v"):
        value = value[1:]
    if not re.fullmatch(r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?", value):
        raise ValueError("Version must use semantic version format, such as 1.0.0 or 1.2.0-beta.1.")
    return value


def release_tag(version: str) -> str:
    return "v" + normalize_version(version)


def release_asset_name(version: str) -> str:
    clean = normalize_version(version)
    return f"Souls-Clicker-Shenanigans-v{clean}-Windows-x64.exe"


def find_project_root() -> Path | None:
    """Find the source project next to a source run or inside its dist folder."""
    seeds = [Path(__file__).resolve().parent, Path.cwd()]
    executable = Path(sys.executable).resolve()
    seeds.append(executable.parent)
    for seed in seeds:
        for candidate in (seed, *seed.parents):
            if all((candidate / name).is_file() for name in ("main.py", "core.py", "click_backend.py", "requirements.txt")):
                return candidate
    return None


def python_for_project(project_root: Path) -> Path:
    """Return the project's Windows virtualenv interpreter, never the frozen Dev EXE."""
    candidates = [
        project_root / ".venv" / "Scripts" / "python.exe",
        project_root / ".venv" / "bin" / "python",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    if not getattr(sys, "frozen", False):
        return Path(sys.executable)
    raise FileNotFoundError(
        "The project Python environment was not found. Run build_dev.bat from the project folder first."
    )


def prepare_production_source(project_root: Path, version: str) -> Path:
    """Create an isolated production-only source snapshot with the selected version baked in."""
    project_root = Path(project_root).resolve()
    source_dir = project_root / "build" / "production-source"
    if source_dir.exists():
        shutil.rmtree(source_dir)
    source_dir.mkdir(parents=True, exist_ok=True)
    for filename in ("main.py", "core.py", "click_backend.py"):
        source = project_root / filename
        if not source.is_file():
            raise FileNotFoundError(f"Required production source file is missing: {source}")
        shutil.copy2(source, source_dir / filename)

    core_path = source_dir / "core.py"
    core_text = core_path.read_text(encoding="utf-8")
    version_pattern = re.compile(r'(?m)^APP_VERSION\s*=\s*(["\'])[^"\']*\1\s*$')
    updated_core, replacements = version_pattern.subn(f'APP_VERSION = "{normalize_version(version)}"', core_text)
    if replacements != 1:
        raise RuntimeError("Could not safely set the selected release version in the production source snapshot.")
    core_path.write_text(updated_core, encoding="utf-8")
    return source_dir


def build_command(project_root: Path, output_dir: Path, work_dir: Path, python_exe: Path) -> list[str]:
    """Build the customer-facing app from main.py, not dev_launcher.py."""
    source = project_root / "main.py"
    if not source.is_file():
        raise FileNotFoundError(f"Production entry point was not found: {source}")
    return [
        str(python_exe), "-m", "PyInstaller",
        "--noconfirm", "--clean", "--onefile", "--windowed",
        "--name", PRODUCT_NAME,
        "--distpath", str(output_dir),
        "--workpath", str(work_dir / "pyinstaller-work"),
        "--specpath", str(work_dir / "spec"),
        "--collect-all", "pynput",
        "--collect-all", "PySide6",
        str(source),
    ]


def build_release_exe(
    project_root: Path,
    version: str,
    progress: Callable[[str], None] | None = None,
) -> Path:
    """Compile tests and package a one-file production EXE with no Dev entry point."""
    version = normalize_version(version)
    project_root = Path(project_root).resolve()
    python_exe = python_for_project(project_root)
    output_dir = project_root / "dist" / "production-build"
    work_dir = project_root / "build" / "production-build"
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    expected_exe = output_dir / f"{PRODUCT_NAME}.exe"
    if expected_exe.exists():
        expected_exe.unlink()

    def report(message: str) -> None:
        if progress:
            progress(message)

    report("Checking source compilation and automated tests…")
    check_command = [
        str(python_exe), "-m", "compileall", "-q",
        "main.py", "dev_launcher.py", "developer_tools.py", "core.py",
        "click_backend.py", "release_manager.py", "tests",
    ]
    check = subprocess.run(check_command, cwd=project_root, capture_output=True, text=True)
    if check.returncode != 0:
        raise RuntimeError("Python compilation failed:\n" + (check.stdout + check.stderr)[-8000:])
    test_command = [str(python_exe), "-m", "pytest", "-q"]
    tests = subprocess.run(test_command, cwd=project_root, capture_output=True, text=True)
    if tests.returncode != 0:
        raise RuntimeError("Automated tests failed:\n" + (tests.stdout + tests.stderr)[-12000:])
    report((tests.stdout or "Automated tests passed.").strip())

    production_source = prepare_production_source(project_root, version)
    command = build_command(production_source, output_dir, work_dir, python_exe)
    report(f"Building the non-Dev Windows EXE (v{version}) from production main.py…")
    process = subprocess.Popen(
        command,
        cwd=production_source,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )
    recent_output: deque[str] = deque(maxlen=45)
    assert process.stdout is not None
    for line in process.stdout:
        cleaned = line.rstrip()
        if cleaned:
            recent_output.append(cleaned)
            report(cleaned[-260:])
    return_code = process.wait()
    if return_code != 0:
        raise RuntimeError("PyInstaller failed:\n" + "\n".join(recent_output))
    if not expected_exe.is_file():
        raise FileNotFoundError(f"PyInstaller finished but the expected EXE is missing: {expected_exe}")

    asset_dir = project_root / "dist" / "github-release-assets"
    asset_dir.mkdir(parents=True, exist_ok=True)
    asset_path = asset_dir / release_asset_name(version)
    shutil.copy2(expected_exe, asset_path)
    report(f"Production EXE built: {asset_path.name}")
    return asset_path



def validate_repository_name(name: str) -> str:
    value = (name or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", value) or value in {".", ".."}:
        raise ValueError("Repository name must be 1–100 characters and use only letters, numbers, dots, hyphens, or underscores.")
    return value


def create_github_repository(
    token: str,
    name: str,
    description: str = "A Windows screen-position hotkey autoclicker.",
    private: bool = False,
    progress: Callable[[str], None] | None = None,
) -> dict:
    """Create and initialize a repository for the account owning the supplied token."""
    token = (token or "").strip()
    if not token:
        raise ValueError("Enter a GitHub personal access token first.")
    name = validate_repository_name(name)

    def report(message: str) -> None:
        if progress:
            progress(message)

    report("Checking which GitHub account this token belongs to…")
    user = _github_request("GET", f"{API_BASE}/user", token)
    owner = str(user.get("login", "")).strip()
    if not owner:
        raise GitHubPublishError("GitHub authenticated the token but did not return an account name.")

    report(f"Creating {owner}/{name} and initializing it with a README…")
    try:
        created = _github_request(
            "POST",
            f"{API_BASE}/user/repos",
            token,
            json_body={
                "name": name,
                "description": description.strip() or "A Windows screen-position hotkey autoclicker.",
                "private": bool(private),
                "auto_init": True,
                "gitignore_template": "Python",
                "has_issues": True,
                "has_projects": False,
                "has_wiki": False,
                "has_discussions": False,
            },
        )
    except GitHubPublishError as exc:
        message = str(exc)
        if "HTTP 403" in message or "HTTP 404" in message:
            raise GitHubPublishError(
                "GitHub denied repository creation. For a fine-grained token, grant "
                "Repository creation: Read and write, and make the token available to "
                "all repositories. Also grant Contents: Read and write so this same "
                "token can publish releases. Then generate a new token and try again. "
                f"Original GitHub response: {message}"
            ) from exc
        if "HTTP 422" in message:
            raise GitHubPublishError(
                f"GitHub could not create '{name}'. That repository name may already exist "
                "under your account, or GitHub rejected the repository settings. "
                "Use 'Set Up Existing Repository' if you already created it. "
                f"Original GitHub response: {message}"
            ) from exc
        raise

    full_name = str(created.get("full_name", f"{owner}/{name}"))
    html_url = str(created.get("html_url", f"https://github.com/{full_name}"))
    if not created.get("default_branch"):
        raise GitHubPublishError(
            f"GitHub created {full_name}, but did not initialize its default branch. "
            "Open the repository on GitHub and check its initialization."
        )
    report(f"Repository created and initialized: {full_name}")
    return {"full_name": full_name, "html_url": html_url, "default_branch": created.get("default_branch")}


def initialize_existing_repository(
    repository: str,
    token: str,
    progress: Callable[[str], None] | None = None,
) -> dict:
    """Connect to an existing repository and initialize it if it is still empty."""
    owner, repo = validate_repository(repository)
    token = (token or "").strip()
    if not token:
        raise ValueError("Enter a GitHub personal access token first.")

    def report(message: str) -> None:
        if progress:
            progress(message)

    api_repo = f"{API_BASE}/repos/{urllib.parse.quote(owner)}/{urllib.parse.quote(repo)}"
    report(f"Checking access to {owner}/{repo}…")
    try:
        metadata = _github_request("GET", api_repo, token)
    except GitHubPublishError as exc:
        if "HTTP 403" in str(exc) or "HTTP 404" in str(exc):
            raise GitHubPublishError(
                "GitHub could not access that repository with this token. Check the owner/repository spelling, "
                "grant the token access to this repository, and give it Contents: Read and write. "
                f"Original GitHub response: {exc}"
            ) from exc
        raise

    if metadata.get("archived") or metadata.get("disabled"):
        raise GitHubPublishError("This repository is archived or disabled and cannot receive releases.")

    # A repository created from GitHub's Quick setup page may have no first commit.
    # Initialize it via the Contents API so GitHub has a default branch to base releases on.
    if not metadata.get("default_branch") or int(metadata.get("size") or 0) == 0:
        import base64
        report("The repository is empty. Adding a README to create its first commit and default branch…")
        readme = (
            "# Souls Clicker Shenanigans\n\n"
            "A Windows desktop autoclicker with configurable screen-position hotkeys.\n\n"
            "## Downloads\n\n"
            "Download the latest Windows executable from the GitHub Releases section.\n\n"
            "## Releases\n\n"
            f"See https://github.com/{owner}/{repo}/releases for stable downloads.\n"
        )
        try:
            _github_request(
                "PUT",
                f"{api_repo}/contents/README.md",
                token,
                json_body={
                    "message": "Initialize Souls Clicker Shenanigans repository",
                    "content": base64.b64encode(readme.encode("utf-8")).decode("ascii"),
                },
            )
        except GitHubPublishError as exc:
            raise GitHubPublishError(
                "The repository exists but could not be initialized. Make sure the token has "
                "Contents: Read and write permission for this repository. "
                f"Original GitHub response: {exc}"
            ) from exc
        metadata = _github_request("GET", api_repo, token)

    full_name = str(metadata.get("full_name", f"{owner}/{repo}"))
    html_url = str(metadata.get("html_url", f"https://github.com/{full_name}"))
    if not metadata.get("default_branch"):
        raise GitHubPublishError("GitHub still reports no default branch after repository setup.")
    report(f"Repository connected and ready: {full_name} ({metadata.get('default_branch')})")
    return {"full_name": full_name, "html_url": html_url, "default_branch": metadata.get("default_branch")}


# Only these source/configuration files are sent to the developer's GitHub repository.
# Build output, local preferences, credentials, caches, and arbitrary user files are excluded.
SYNC_ROOT_FILES = (
    ".gitignore",
    "README.md",
    "main.py",
    "core.py",
    "click_backend.py",
    "dev_launcher.py",
    "developer_tools.py",
    "release_manager.py",
    "requirements.txt",
    "run.bat",
    "run_dev.bat",
    "build_dev.bat",
    "build_windows.bat",
    "verify.bat",
)


def collect_source_files(project_root: Path) -> list[tuple[str, bytes]]:
    """Return the allowlisted project source files, excluding generated/private data."""
    root = Path(project_root).resolve()
    selected: list[tuple[str, bytes]] = []
    candidates = [root / name for name in SYNC_ROOT_FILES]
    tests_dir = root / "tests"
    if tests_dir.is_dir():
        candidates.extend(sorted(tests_dir.glob("*.py")))

    for path in candidates:
        if not path.is_file():
            continue
        resolved = path.resolve()
        try:
            relative = resolved.relative_to(root).as_posix()
        except ValueError:
            # Do not follow symlinks outside the project folder.
            continue
        if relative.startswith((".venv/", "build/", "dist/", "__pycache__/")):
            continue
        selected.append((relative, path.read_bytes()))

    if not any(name == "main.py" for name, _ in selected):
        raise FileNotFoundError("The project source folder is missing main.py; nothing was synced.")
    return sorted(selected, key=lambda item: item[0].casefold())


def sync_project_source(
    repository: str,
    token: str,
    project_root: Path,
    commit_message: str = "Update Souls Clicker Shenanigans source",
    progress: Callable[[str], None] | None = None,
) -> dict:
    """Commit the current allowlisted Dev source files to the repository's default branch.

    Uses GitHub's Git Database REST API so Git does not have to be installed on the user's PC.
    The existing repository tree is used as the base; unrelated files are preserved.
    """
    owner, repo = validate_repository(repository)
    token = (token or "").strip()
    if not token:
        raise ValueError("A GitHub personal access token is required to sync source files.")
    message = (commit_message or "").strip()
    if not message:
        raise ValueError("Enter a commit message for the source update.")

    def report(text: str) -> None:
        if progress:
            progress(text)

    local_files = collect_source_files(Path(project_root))
    api_repo = f"{API_BASE}/repos/{urllib.parse.quote(owner)}/{urllib.parse.quote(repo)}"
    report(f"Checking {owner}/{repo} before syncing source…")
    try:
        metadata = _github_request("GET", api_repo, token)
    except GitHubPublishError as exc:
        if "HTTP 403" in str(exc) or "HTTP 404" in str(exc):
            raise GitHubPublishError(
                f"GitHub could not access {owner}/{repo}. Check the repository spelling and make sure "
                "your fine-grained token is authorized for this repository with Contents: Read and write. "
                f"Original response: {exc}"
            ) from exc
        raise
    branch = str(metadata.get("default_branch") or "").strip()
    if not branch:
        raise GitHubPublishError(
            "This repository has no default branch yet. Use 'Set Up Existing Repository' first, "
            "then retry source sync."
        )

    encoded_branch = urllib.parse.quote(branch, safe="/")
    try:
        ref = _github_request("GET", f"{api_repo}/git/ref/heads/{encoded_branch}", token)
        parent_sha = str(ref.get("object", {}).get("sha") or "")
        if not parent_sha:
            raise GitHubPublishError("GitHub did not return the current default-branch commit SHA.")
        parent_commit = _github_request("GET", f"{api_repo}/git/commits/{parent_sha}", token)
        base_tree = str(parent_commit.get("tree", {}).get("sha") or "")
        if not base_tree:
            raise GitHubPublishError("GitHub did not return the current source tree SHA.")
        current_tree = _github_request(
            "GET", f"{api_repo}/git/trees/{base_tree}?recursive=1", token
        )
    except GitHubPublishError as exc:
        if "HTTP 409" in str(exc) or "HTTP 404" in str(exc):
            raise GitHubPublishError(
                "GitHub could not read the repository's default branch. If the repository is empty, "
                "use 'Set Up Existing Repository' first. Also check that the token has Contents: Read and write. "
                f"Original response: {exc}"
            ) from exc
        raise

    if current_tree.get("truncated"):
        raise GitHubPublishError(
            "GitHub returned a truncated repository tree, so the app stopped rather than risk an incomplete sync."
        )
    remote_shas = {
        str(item.get("path")): str(item.get("sha"))
        for item in current_tree.get("tree", [])
        if item.get("type") == "blob" and item.get("path") and item.get("sha")
    }

    changed_entries = []
    for path, content in local_files:
        # Git blob SHA-1 allows an unchanged file to be skipped without downloading it.
        import hashlib
        git_object = b"blob " + str(len(content)).encode("ascii") + b"\0" + content
        local_sha = hashlib.sha1(git_object).hexdigest()
        if remote_shas.get(path) == local_sha:
            continue
        try:
            content_text = content.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise GitHubPublishError(f"Source file {path} is not UTF-8 text and was not uploaded.") from exc
        changed_entries.append({
            "path": path,
            "mode": "100644",
            "type": "blob",
            "content": content_text,
        })

    if not changed_entries:
        report("GitHub source is already up to date; no commit was needed.")
        return {
            "repository": f"{owner}/{repo}",
            "branch": branch,
            "updated_files": 0,
            "changed_files": [],
            "commit_sha": parent_sha,
            "commit_url": None,
            "message": "Already up to date",
        }

    changed_paths = [entry["path"] for entry in changed_entries]
    report(f"Uploading {len(changed_entries)} changed source file(s) to GitHub…")
    new_tree = _github_request(
        "POST",
        f"{api_repo}/git/trees",
        token,
        json_body={"base_tree": base_tree, "tree": changed_entries},
    )
    tree_sha = str(new_tree.get("sha") or "")
    if not tree_sha:
        raise GitHubPublishError("GitHub did not return a new tree SHA while syncing source files.")

    commit = _github_request(
        "POST",
        f"{api_repo}/git/commits",
        token,
        json_body={
            "message": message[:250],
            "tree": tree_sha,
            "parents": [parent_sha],
        },
    )
    commit_sha = str(commit.get("sha") or "")
    if not commit_sha:
        raise GitHubPublishError("GitHub did not return a commit SHA for the source update.")

    report(f"Updating {branch} with the new source commit…")
    try:
        _github_request(
            "PATCH",
            f"{api_repo}/git/refs/heads/{encoded_branch}",
            token,
            json_body={"sha": commit_sha, "force": False},
        )
    except GitHubPublishError as exc:
        if "HTTP 409" in str(exc) or "HTTP 422" in str(exc):
            raise GitHubPublishError(
                "The GitHub branch changed while source sync was running. No force-push was attempted. "
                "Retry Sync Source to GitHub to apply your changes on top of the latest branch. "
                f"Original response: {exc}"
            ) from exc
        raise

    commit_url = str(commit.get("html_url") or f"https://github.com/{owner}/{repo}/commit/{commit_sha}")
    report(f"Synced {len(changed_entries)} source file(s) to {owner}/{repo} ({branch}).")
    return {
        "repository": f"{owner}/{repo}",
        "branch": branch,
        "updated_files": len(changed_entries),
        "changed_files": changed_paths,
        "commit_sha": commit_sha,
        "commit_url": commit_url,
        "message": "Source synced",
    }

API_RESPONSE_TIMEOUT = 90
UPLOAD_CONNECT_TIMEOUT = 30
UPLOAD_WRITE_TIMEOUT = 300
UPLOAD_CHUNK_SIZE = 1024 * 1024
RETRY_ATTEMPTS = 4
RETRYABLE_HTTP_CODES = {408, 429, 500, 502, 503, 504}


def _github_request(
    method: str,
    url: str,
    token: str,
    *,
    json_body: dict | None = None,
    binary_body: bytes | None = None,
    content_type: str = "application/vnd.github+json",
) -> dict:
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": API_VERSION,
        "User-Agent": "Souls-Clicker-Shenanigans-Dev-Publisher",
    }
    if json_body is not None:
        body = json.dumps(json_body).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    else:
        body = binary_body
        if binary_body is not None:
            headers["Content-Type"] = content_type
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=API_RESPONSE_TIMEOUT) as response:
            response_body = response.read()
            if not response_body:
                return {}
            return json.loads(response_body.decode("utf-8"))
    except urllib.error.HTTPError as exc:
        response_text = exc.read().decode("utf-8", errors="replace")
        try:
            details = json.loads(response_text).get("message", response_text)
        except json.JSONDecodeError:
            details = response_text
        extra = ""
        if exc.code in (403, 404):
            if url.rstrip("/").endswith("/user/repos"):
                extra = (
                    " Repository creation requires a fine-grained token with "
                    "Repository creation: Read and write. Contents: Read and write "
                    "is also needed later to publish release assets."
                )
            elif "/contents/" in url or "/git/" in url:
                extra = " Check that this token has Contents: Read and write for this repository."
            elif "/releases" in url:
                extra = (
                    " Check that the repository has a default branch and the token has "
                    "Contents: Read and write permission for this repository."
                )
        raise GitHubPublishError(f"GitHub returned HTTP {exc.code}: {details}.{extra}") from exc
    except (urllib.error.URLError, TimeoutError, socket.timeout, OSError) as exc:
        reason = getattr(exc, "reason", None) or str(exc)
        raise GitHubPublishError(f"Could not connect to GitHub: {reason}") from exc


def _is_retryable_error(exc: Exception) -> bool:
    message = str(exc).lower()
    if any(f"http {code}" in message for code in RETRYABLE_HTTP_CODES):
        return True
    return any(term in message for term in (
        "timed out", "timeout", "connection reset", "connection aborted",
        "temporary failure", "remote end closed", "broken pipe", "network is unreachable",
    ))


def _retry_pause(attempt: int) -> None:
    time.sleep(min(2 ** attempt, 30))


def _github_request_retry(method: str, url: str, token: str, **kwargs) -> dict:
    for attempt in range(RETRY_ATTEMPTS):
        try:
            return _github_request(method, url, token, **kwargs)
        except Exception as exc:
            if method.upper() not in {"GET", "PATCH", "DELETE"} or not _is_retryable_error(exc) or attempt == RETRY_ATTEMPTS - 1:
                raise
            _retry_pause(attempt)
    raise GitHubPublishError("GitHub request failed after repeated attempts.")


def _release_for_tag(api_repo: str, token: str, tag: str) -> dict | None:
    try:
        return _github_request_retry(
            "GET", f"{api_repo}/releases/tags/{urllib.parse.quote(tag)}", token
        )
    except GitHubPublishError as exc:
        if "HTTP 404" in str(exc):
            return None
        raise


def _release_asset(release: dict, asset_name: str) -> dict | None:
    for asset in release.get("assets", []) or []:
        if str(asset.get("name", "")) == asset_name:
            return asset
    return None


def _asset_matches(asset: dict | None, expected_size: int) -> bool:
    if not asset or int(asset.get("size", -1)) != expected_size:
        return False
    return str(asset.get("state", "uploaded")).lower() == "uploaded"


def _upload_asset_once(
    upload_url: str,
    token: str,
    asset_path: Path,
    upload_progress: Callable[[str, int, str], None] | None = None,
) -> dict:
    parsed = urllib.parse.urlsplit(upload_url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise GitHubPublishError("GitHub returned an invalid release asset upload URL.")
    target = urllib.parse.urlunsplit(("", "", parsed.path, parsed.query, ""))
    connection = http.client.HTTPSConnection(
        parsed.hostname, parsed.port or 443, timeout=UPLOAD_CONNECT_TIMEOUT
    )
    total = asset_path.stat().st_size
    sent = 0
    started = time.monotonic()
    try:
        connection.connect()
        if connection.sock is not None:
            connection.sock.settimeout(UPLOAD_WRITE_TIMEOUT)
        connection.putrequest("POST", target)
        connection.putheader("Accept", "application/vnd.github+json")
        connection.putheader("Authorization", f"Bearer {token}")
        connection.putheader("X-GitHub-Api-Version", API_VERSION)
        connection.putheader("User-Agent", "Souls-Clicker-Shenanigans-Dev-Publisher")
        connection.putheader("Content-Type", "application/octet-stream")
        connection.putheader("Content-Length", str(total))
        connection.endheaders()
        with asset_path.open("rb") as stream:
            while True:
                chunk = stream.read(UPLOAD_CHUNK_SIZE)
                if not chunk:
                    break
                connection.send(chunk)
                sent += len(chunk)
                elapsed = max(time.monotonic() - started, 0.001)
                speed = sent / elapsed
                percentage = 100 if total == 0 else min(100, int(sent * 100 / total))
                detail = f"{sent:,} / {total:,} bytes • {speed / (1024 * 1024):.2f} MB/s"
                if upload_progress:
                    upload_progress(asset_path.name, percentage, detail)
        response = connection.getresponse()
        response_body = response.read().decode("utf-8", errors="replace")
        if not 200 <= response.status < 300:
            try:
                details = json.loads(response_body).get("message", response_body)
            except json.JSONDecodeError:
                details = response_body or response.reason
            extra = ""
            if response.status == 401:
                extra = " Check that the GitHub token is valid and has not expired."
            elif response.status == 403:
                extra = " Check that the token has Contents: Read and write access to this repository."
            elif response.status == 413:
                extra = " GitHub rejected the file because it is larger than the upload limit."
            elif response.status == 422:
                extra = " GitHub may already have an asset with this name; the publisher will check before retrying."
            raise GitHubPublishError(f"GitHub asset upload returned HTTP {response.status}: {details}.{extra}")
        if not response_body:
            return {}
        return json.loads(response_body)
    except (socket.timeout, TimeoutError) as exc:
        raise GitHubPublishError(
            f"Upload timed out while sending {asset_path.name}. The draft release was kept so publishing can resume."
        ) from exc
    except (OSError, http.client.HTTPException) as exc:
        raise GitHubPublishError(
            f"Upload connection failed for {asset_path.name}: {exc}. The draft release was kept so publishing can resume."
        ) from exc
    finally:
        connection.close()


def _upload_release_asset(
    api_repo: str,
    release_id: int,
    upload_url: str,
    token: str,
    asset_path: Path,
    upload_progress: Callable[[str, int, str], None] | None = None,
    progress: Callable[[str], None] | None = None,
) -> None:
    expected_size = asset_path.stat().st_size
    for attempt in range(RETRY_ATTEMPTS):
        try:
            _upload_asset_once(upload_url, token, asset_path, upload_progress)
            if progress:
                progress(f"Uploaded {asset_path.name} successfully.")
            return
        except Exception as exc:
            try:
                release = _github_request_retry(
                    "GET", f"{api_repo}/releases/{release_id}", token
                )
                existing = _release_asset(release, asset_path.name)
                if _asset_matches(existing, expected_size):
                    if upload_progress:
                        upload_progress(
                            asset_path.name, 100,
                            f"{expected_size:,} / {expected_size:,} bytes • already present on GitHub",
                        )
                    if progress:
                        progress(f"GitHub already received {asset_path.name}; continuing without uploading it again.")
                    return
                if existing:
                    _github_request_retry(
                        "DELETE", f"{api_repo}/releases/assets/{existing['id']}", token
                    )
            except Exception:
                if attempt == RETRY_ATTEMPTS - 1:
                    raise
            if not _is_retryable_error(exc) or attempt == RETRY_ATTEMPTS - 1:
                raise
            if progress:
                progress(f"Upload interrupted; retrying {asset_path.name} ({attempt + 1}/{RETRY_ATTEMPTS - 1})…")
            _retry_pause(attempt)


def publish_release(
    repository: str,
    token: str,
    version: str,
    asset_path: Path,
    notes: str,
    prerelease: bool = False,
    progress: Callable[[str], None] | None = None,
    upload_progress: Callable[[str, int, str], None] | None = None,
) -> str:
    owner, repo = validate_repository(repository)
    version = normalize_version(version)
    token = (token or "").strip()
    if not token:
        raise ValueError("A GitHub personal access token is required to publish.")
    asset_path = Path(asset_path)
    if not asset_path.is_file():
        raise FileNotFoundError(f"Release EXE does not exist: {asset_path}")

    def report(message: str) -> None:
        if progress:
            progress(message)

    api_repo = f"{API_BASE}/repos/{urllib.parse.quote(owner)}/{urllib.parse.quote(repo)}"
    tag = release_tag(version)
    release = _release_for_tag(api_repo, token, tag)
    if release is None:
        report(f"Creating draft release {tag} in {owner}/{repo}…")
        create_error = None
        for attempt in range(RETRY_ATTEMPTS):
            try:
                release = _github_request(
                    "POST",
                    f"{api_repo}/releases",
                    token,
                    json_body={
                        "tag_name": tag,
                        "name": f"{PRODUCT_NAME} {tag}",
                        "body": notes or "",
                        "draft": True,
                        "prerelease": bool(prerelease),
                    },
                )
                create_error = None
                break
            except Exception as exc:
                create_error = exc
                release = _release_for_tag(api_repo, token, tag)
                if release is not None:
                    report(f"Found release {tag} after an interrupted create request; resuming it.")
                    break
                if not _is_retryable_error(exc) or attempt == RETRY_ATTEMPTS - 1:
                    raise
                _retry_pause(attempt)
        if release is None:
            if create_error:
                raise create_error
            raise GitHubPublishError(f"GitHub did not create release {tag}.")
    else:
        report(f"Found existing release {tag}; checking it for resumable assets…")

    release_id = release.get("id")
    upload_url = str(release.get("upload_url") or "").split("{", 1)[0]
    if not release_id:
        raise GitHubPublishError(f"GitHub returned release {tag} without a release ID.")
    if not upload_url:
        upload_url = f"https://uploads.github.com/repos/{owner}/{repo}/releases/{release_id}/assets"
    html_url = release.get("html_url", f"https://github.com/{owner}/{repo}/releases/tag/{tag}")

    expected_size = asset_path.stat().st_size
    existing = _release_asset(release, asset_path.name)
    if _asset_matches(existing, expected_size):
        report(f"Release asset {asset_path.name} is already uploaded; skipping duplicate upload.")
        if upload_progress:
            upload_progress(asset_path.name, 100, f"{expected_size:,} / {expected_size:,} bytes • already uploaded")
    else:
        if existing:
            report(f"Replacing the incomplete or outdated {asset_path.name} release asset…")
            _github_request_retry("DELETE", f"{api_repo}/releases/assets/{existing['id']}", token)
        separator = "&" if "?" in upload_url else "?"
        upload_target = upload_url + separator + "name=" + urllib.parse.quote(asset_path.name)
        report(f"Uploading {asset_path.name} ({expected_size:,} bytes)…")
        _upload_release_asset(
            api_repo,
            int(release_id),
            upload_target,
            token,
            asset_path,
            upload_progress=upload_progress,
            progress=progress,
        )

    if not release.get("draft", True):
        report(f"Release {tag} is already published.")
        return html_url

    report("Publishing the release…")
    published = _github_request_retry(
        "PATCH",
        f"{api_repo}/releases/{release_id}",
        token,
        json_body={"draft": False, "prerelease": bool(prerelease)},
    )
    return published.get("html_url", html_url)


def publish_state_path(project_root: Path) -> Path:
    return Path(project_root).resolve() / "build" / "github-publish-state.json"


def save_publish_state(
    project_root: Path,
    repository: str,
    version: str,
    notes: str,
    prerelease: bool,
    asset_path: Path,
) -> Path:
    target = publish_state_path(project_root)
    target.parent.mkdir(parents=True, exist_ok=True)
    state = {
        "repository": repository,
        "version": normalize_version(version),
        "notes": notes or "",
        "prerelease": bool(prerelease),
        "asset_path": str(Path(asset_path).resolve()),
        "stage": "built_ready_to_publish",
    }
    temporary = target.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, indent=2), encoding="utf-8")
    temporary.replace(target)
    return target


def load_publish_state(project_root: Path) -> dict | None:
    target = publish_state_path(project_root)
    if not target.is_file():
        return None
    try:
        state = json.loads(target.read_text(encoding="utf-8"))
        asset = Path(state.get("asset_path", ""))
        if not asset.is_file():
            return None
        validate_repository(state.get("repository", ""))
        normalize_version(state.get("version", ""))
        return state
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return None


def clear_publish_state(project_root: Path) -> None:
    target = publish_state_path(project_root)
    try:
        target.unlink(missing_ok=True)
    except OSError:
        pass


def log_publisher_error(stage: str, exc: Exception) -> Path:
    log_path = Path.home() / "AppData" / "Local" / "SoulsClickerShenanigans" / "diagnostics.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    details = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    with log_path.open("a", encoding="utf-8") as stream:
        stream.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] GitHub publisher: {stage}\n{details}\n")
    return log_path


def retry_release_publish(
    project_root: Path,
    token: str,
    progress: Callable[[str], None] | None = None,
    upload_progress: Callable[[str, int, str], None] | None = None,
) -> tuple[str, str]:
    state = load_publish_state(project_root)
    if not state:
        raise FileNotFoundError("There is no saved release build to resume. Build the stable EXE first.")
    asset = Path(state["asset_path"])
    url = publish_release(
        state["repository"], token, state["version"], asset, state.get("notes", ""),
        prerelease=bool(state.get("prerelease")), progress=progress,
        upload_progress=upload_progress,
    )
    clear_publish_state(project_root)
    return url, str(asset)

