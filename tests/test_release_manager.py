import ast
from pathlib import Path

import pytest

import core
import release_manager

PROJECT_DIR = Path(__file__).resolve().parents[1]


def test_application_version_is_a_semver_default():
    assert release_manager.normalize_version(core.APP_VERSION) == core.APP_VERSION


@pytest.mark.parametrize("repo, expected", [
    ("octocat/souls-clicker", ("octocat", "souls-clicker")),
    (" owner/repo ", ("owner", "repo")),
])
def test_repository_parser(repo, expected):
    assert release_manager.validate_repository(repo) == expected


@pytest.mark.parametrize("repo", ["", "owner", "owner/repo/extra", "https://github.com/a/b", "../repo", "owner/.."])
def test_invalid_repository_is_rejected(repo):
    with pytest.raises(ValueError):
        release_manager.validate_repository(repo)


@pytest.mark.parametrize("version", ["1.0.0", "v1.2.3", "2.0.0-beta.1", "1.0.0+build.4"])
def test_version_normalization(version):
    assert release_manager.normalize_version(version).startswith(tuple("0123456789"))


@pytest.mark.parametrize("version", ["", "latest", "1.0", "1.0.0/evil", "v1"])
def test_invalid_version_is_rejected(version):
    with pytest.raises(ValueError):
        release_manager.normalize_version(version)


def test_release_asset_name_contains_version_and_windows_architecture():
    assert release_manager.release_asset_name("1.2.3") == "Souls-Clicker-Shenanigans-v1.2.3-Windows-x64.exe"


def test_production_build_uses_main_not_dev_launcher(tmp_path):
    source = tmp_path / "main.py"
    source.write_text("# app", encoding="utf-8")
    python = tmp_path / "python.exe"
    cmd = release_manager.build_command(tmp_path, tmp_path / "dist", tmp_path / "build", python)
    assert str(source) == cmd[-1]
    assert "dev_launcher.py" not in " ".join(cmd)
    assert "--onefile" in cmd
    assert "--windowed" in cmd
    assert "--name" in cmd and release_manager.PRODUCT_NAME in cmd


def test_production_snapshot_bakes_version_without_mutating_dev_source(tmp_path):
    for name in ("main.py", "core.py", "click_backend.py"):
        (tmp_path / name).write_text("# file\n", encoding="utf-8")
    (tmp_path / "core.py").write_text('APP_VERSION = "0.1.0"\nLAYOUT_VERSION = 2\n', encoding="utf-8")
    snapshot = release_manager.prepare_production_source(tmp_path, "2.4.0")
    assert 'APP_VERSION = "2.4.0"' in (snapshot / "core.py").read_text(encoding="utf-8")
    assert 'APP_VERSION = "0.1.0"' in (tmp_path / "core.py").read_text(encoding="utf-8")
    assert not (snapshot / "dev_launcher.py").exists()
    assert not (snapshot / "developer_tools.py").exists()


def test_dev_launcher_is_separate_from_production_entrypoint():
    main_tree = ast.parse((PROJECT_DIR / "main.py").read_text(encoding="utf-8"))
    launcher_tree = ast.parse((PROJECT_DIR / "dev_launcher.py").read_text(encoding="utf-8"))
    main_imports = [n.module for n in ast.walk(main_tree) if isinstance(n, ast.ImportFrom)]
    assert "developer_tools" not in main_imports
    launcher_imports = [n.module for n in ast.walk(launcher_tree) if isinstance(n, ast.ImportFrom)]
    assert "developer_tools" in launcher_imports


def test_publisher_does_not_save_token_or_include_it_in_settings_schema():
    source = (PROJECT_DIR / "developer_tools.py").read_text(encoding="utf-8")
    assert '"repository": self.repository.text().strip()' in source
    assert '"version": normalize_version(self.version.text())' in source
    settings_block = source.split("def _save_settings(self):", 1)[1].split("\n    def ", 1)[0]
    assert "self.token" not in settings_block


def test_versioned_tag_and_file_name_are_deterministic():
    assert release_manager.release_tag("1.5.0") == "v1.5.0"
    assert release_manager.release_asset_name("1.5.0").endswith("v1.5.0-Windows-x64.exe")


class _FakeResponse:
    def __init__(self, payload=None):
        import json
        self.payload = json.dumps(payload or {}).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def read(self):
        return self.payload


def test_publish_release_creates_draft_streams_asset_then_publishes(tmp_path, monkeypatch):
    asset = tmp_path / "Souls-Clicker-Shenanigans-v1.2.3-Windows-x64.exe"
    asset.write_bytes(b"MZ-fake-windows-exe")
    calls = []
    uploads = []

    def fake_request(method, url, token, *, json_body=None, **kwargs):
        calls.append((method, url, token, json_body))
        if method == "GET" and "/releases/tags/" in url:
            raise release_manager.GitHubPublishError("GitHub returned HTTP 404: Not Found.")
        if method == "POST" and url.endswith("/releases"):
            assert json_body["draft"] is True
            assert json_body["tag_name"] == "v1.2.3"
            return {
                "id": 77,
                "draft": True,
                "upload_url": "https://uploads.github.com/repos/acct/app/releases/77/assets{?name,label}",
                "html_url": "https://github.com/acct/app/releases/tag/v1.2.3",
            }
        if method == "PATCH":
            assert json_body == {"draft": False, "prerelease": False}
            return {"html_url": "https://github.com/acct/app/releases/tag/v1.2.3"}
        raise AssertionError(f"Unexpected request: {method} {url}")

    def fake_upload(url, token, path, progress=None):
        uploads.append((url, token, path.read_bytes()))
        return {"state": "uploaded"}

    monkeypatch.setattr(release_manager, "_github_request", fake_request)
    monkeypatch.setattr(release_manager, "_upload_asset_once", fake_upload)
    url = release_manager.publish_release("acct/app", "test-token", "1.2.3", asset, "release notes")
    assert url == "https://github.com/acct/app/releases/tag/v1.2.3"
    assert [call[0] for call in calls] == ["GET", "POST", "PATCH"]
    assert len(uploads) == 1
    assert uploads[0][1:] == ("test-token", b"MZ-fake-windows-exe")


def test_publish_release_resumes_existing_published_release_without_duplicate_upload(tmp_path, monkeypatch):
    asset = tmp_path / "app.exe"
    asset.write_bytes(b"exe-content")
    calls = []

    def fake_request(method, url, token, **kwargs):
        calls.append((method, url))
        assert method == "GET"
        return {
            "id": 12,
            "draft": False,
            "html_url": "https://github.com/acct/app/releases/tag/v1.2.3",
            "upload_url": "https://uploads.github.com/repos/acct/app/releases/12/assets{?name,label}",
            "assets": [{"id": 55, "name": "app.exe", "size": len(b"exe-content")}],
        }

    def fail_upload(*args, **kwargs):
        raise AssertionError("A matching existing release asset must not be uploaded again")

    monkeypatch.setattr(release_manager, "_github_request", fake_request)
    monkeypatch.setattr(release_manager, "_upload_asset_once", fail_upload)
    url = release_manager.publish_release("acct/app", "token", "1.2.3", asset, "notes")
    assert url == "https://github.com/acct/app/releases/tag/v1.2.3"
    assert len(calls) == 1


def test_publish_release_keeps_incomplete_draft_after_upload_failure(tmp_path, monkeypatch):
    asset = tmp_path / "app.exe"
    asset.write_bytes(b"exe")
    calls = []
    monkeypatch.setattr(release_manager, "RETRY_ATTEMPTS", 1)

    def fake_request(method, url, token, *, json_body=None, **kwargs):
        calls.append((method, url))
        if method == "GET" and "/releases/tags/" in url:
            raise release_manager.GitHubPublishError("GitHub returned HTTP 404: Not Found.")
        if method == "POST" and url.endswith("/releases"):
            return {
                "id": 45,
                "draft": True,
                "upload_url": "https://uploads.github.com/repos/acct/app/releases/45/assets{?name,label}",
            }
        if method == "GET" and url.endswith("/releases/45"):
            return {"id": 45, "assets": []}
        raise AssertionError(f"Unexpected request: {method} {url}")

    def fail_upload(*args, **kwargs):
        raise release_manager.GitHubPublishError("GitHub asset upload returned HTTP 502: Bad Gateway")

    monkeypatch.setattr(release_manager, "_github_request", fake_request)
    monkeypatch.setattr(release_manager, "_upload_asset_once", fail_upload)
    with pytest.raises(release_manager.GitHubPublishError, match="HTTP 502"):
        release_manager.publish_release("acct/app", "token", "1.2.3", asset, "notes")
    assert [method for method, _ in calls] == ["GET", "POST", "GET"]
    assert not any(method == "DELETE" for method, _ in calls)


def test_upload_timeout_recovers_when_github_received_asset(tmp_path, monkeypatch):
    asset = tmp_path / "app.exe"
    asset.write_bytes(b"exe-content")
    attempts = []

    def fail_after_send(*args, **kwargs):
        attempts.append(True)
        raise release_manager.GitHubPublishError("Upload timed out after sending asset")

    def release_request(method, url, token, **kwargs):
        assert method == "GET"
        return {
            "assets": [{"id": 9, "name": "app.exe", "size": asset.stat().st_size}],
        }

    monkeypatch.setattr(release_manager, "_upload_asset_once", fail_after_send)
    monkeypatch.setattr(release_manager, "_github_request", release_request)
    release_manager._upload_release_asset(
        "https://api.github.com/repos/acct/app", 7,
        "https://uploads.github.com/repos/acct/app/releases/7/assets?name=app.exe",
        "token", asset,
    )
    assert len(attempts) == 1


def test_publish_state_saves_resume_checkpoint_without_credentials(tmp_path):
    asset = tmp_path / "release.exe"
    asset.write_bytes(b"exe")
    target = release_manager.save_publish_state(
        tmp_path, "acct/app", "1.2.3", "release notes", False, asset
    )
    state = release_manager.load_publish_state(tmp_path)
    assert target.is_file()
    assert state["repository"] == "acct/app"
    assert state["version"] == "1.2.3"
    assert state["asset_path"] == str(asset.resolve())
    assert "token" not in state
    release_manager.clear_publish_state(tmp_path)
    assert release_manager.load_publish_state(tmp_path) is None


def test_build_release_exe_runs_tests_and_copies_stable_exe(tmp_path, monkeypatch):
    from types import SimpleNamespace

    for name in ("main.py", "core.py", "click_backend.py", "requirements.txt", "release_manager.py"):
        (tmp_path / name).write_text("# fixture", encoding="utf-8")
    (tmp_path / "core.py").write_text('APP_VERSION = "0.1.0"\n', encoding="utf-8")
    (tmp_path / "tests").mkdir()
    venv_python = tmp_path / ".venv" / "Scripts" / "python.exe"
    venv_python.parent.mkdir(parents=True)
    venv_python.write_bytes(b"python-stub")

    run_calls = []

    def fake_run(command, **kwargs):
        run_calls.append(command)
        return SimpleNamespace(returncode=0, stdout="tests passed", stderr="")

    class FakeProcess:
        stdout = ["Packaging production app\n", "Build complete\n"]

        def wait(self):
            return 0

    def fake_popen(command, **kwargs):
        assert Path(command[-1]).name == "main.py"
        assert Path(command[-1]).parent == tmp_path / "build" / "production-source"
        assert "dev_launcher.py" not in " ".join(command)
        dist = Path(command[command.index("--distpath") + 1])
        dist.mkdir(parents=True, exist_ok=True)
        (dist / f"{release_manager.PRODUCT_NAME}.exe").write_bytes(b"MZ-stable-exe")
        return FakeProcess()

    monkeypatch.setattr(release_manager.subprocess, "run", fake_run)
    monkeypatch.setattr(release_manager.subprocess, "Popen", fake_popen)
    output = release_manager.build_release_exe(tmp_path, "2.1.0")

    assert len(run_calls) == 2
    assert "compileall" in run_calls[0]
    assert "pytest" in run_calls[1]
    assert output.name == "Souls-Clicker-Shenanigans-v2.1.0-Windows-x64.exe"
    assert output.read_bytes() == b"MZ-stable-exe"


def test_build_release_exe_stops_before_packaging_when_tests_fail(tmp_path, monkeypatch):
    from types import SimpleNamespace

    for name in ("main.py", "core.py", "click_backend.py", "requirements.txt", "release_manager.py"):
        (tmp_path / name).write_text("# fixture", encoding="utf-8")
    (tmp_path / "core.py").write_text('APP_VERSION = "0.1.0"\n', encoding="utf-8")
    (tmp_path / "tests").mkdir()
    venv_python = tmp_path / ".venv" / "Scripts" / "python.exe"
    venv_python.parent.mkdir(parents=True)
    venv_python.write_bytes(b"python-stub")
    run_count = {"value": 0}

    def fake_run(*args, **kwargs):
        run_count["value"] += 1
        if run_count["value"] == 1:
            return SimpleNamespace(returncode=0, stdout="compile passed", stderr="")
        return SimpleNamespace(returncode=1, stdout="test failed", stderr="AssertionError")

    monkeypatch.setattr(release_manager.subprocess, "run", fake_run)
    monkeypatch.setattr(
        release_manager.subprocess,
        "Popen",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("PyInstaller must not run after test failure")),
    )
    with pytest.raises(RuntimeError, match="Automated tests failed"):
        release_manager.build_release_exe(tmp_path, "2.1.0")


def test_validate_repository_name():
    assert release_manager.validate_repository_name("Souls-Clicker-Shenanigans") == "Souls-Clicker-Shenanigans"
    for name in ("", "../repo", "with spaces", ".", "..", "x" * 101):
        with pytest.raises(ValueError):
            release_manager.validate_repository_name(name)


def test_create_repository_uses_authenticated_account_and_initializes(tmp_path, monkeypatch):
    calls = []

    def fake_request(method, url, token, *, json_body=None, **kwargs):
        calls.append((method, url, token, json_body))
        if url.endswith("/user"):
            return {"login": "ExampleOwner"}
        if url.endswith("/user/repos"):
            assert json_body == {
                "name": "Souls-Clicker-Shenanigans",
                "description": "A desktop clicker",
                "private": False,
                "auto_init": True,
                "gitignore_template": "Python",
                "has_issues": True,
                "has_projects": False,
                "has_wiki": False,
                "has_discussions": False,
            }
            return {
                "full_name": "ExampleOwner/Souls-Clicker-Shenanigans",
                "html_url": "https://github.com/ExampleOwner/Souls-Clicker-Shenanigans",
                "default_branch": "main",
            }
        raise AssertionError(f"Unexpected request: {method} {url}")

    monkeypatch.setattr(release_manager, "_github_request", fake_request)
    result = release_manager.create_github_repository(
        "secret-token", "Souls-Clicker-Shenanigans", "A desktop clicker", False
    )
    assert result["full_name"] == "ExampleOwner/Souls-Clicker-Shenanigans"
    assert [call[0] for call in calls] == ["GET", "POST"]
    assert all(call[2] == "secret-token" for call in calls)


def test_create_repository_explains_missing_repository_creation_permission(monkeypatch):
    def fake_request(method, url, token, **kwargs):
        if url.endswith("/user"):
            return {"login": "ExampleOwner"}
        raise release_manager.GitHubPublishError("GitHub returned HTTP 404: Not Found.")

    monkeypatch.setattr(release_manager, "_github_request", fake_request)
    with pytest.raises(release_manager.GitHubPublishError, match="Repository creation: Read and write"):
        release_manager.create_github_repository("token", "New-Repo")


def test_initialize_existing_empty_repository_adds_readme_and_default_branch(monkeypatch):
    import base64
    calls = []
    first = {"full_name": "ExampleOwner/Empty-Repo", "html_url": "https://github.com/ExampleOwner/Empty-Repo", "size": 0, "default_branch": None}
    ready = {"full_name": "ExampleOwner/Empty-Repo", "html_url": "https://github.com/ExampleOwner/Empty-Repo", "size": 1, "default_branch": "main"}

    def fake_request(method, url, token, *, json_body=None, **kwargs):
        calls.append((method, url, json_body))
        if method == "GET" and url.endswith("/repos/ExampleOwner/Empty-Repo"):
            return first if sum(1 for c in calls if c[0] == "GET") == 1 else ready
        if method == "PUT" and url.endswith("/contents/README.md"):
            decoded = base64.b64decode(json_body["content"]).decode("utf-8")
            assert "Souls Clicker Shenanigans" in decoded
            assert "GitHub Releases" in decoded
            return {"content": {"path": "README.md"}}
        raise AssertionError(f"Unexpected request: {method} {url}")

    monkeypatch.setattr(release_manager, "_github_request", fake_request)
    result = release_manager.initialize_existing_repository("ExampleOwner/Empty-Repo", "token")
    assert result["default_branch"] == "main"
    assert [call[0] for call in calls] == ["GET", "PUT", "GET"]


def test_initialize_existing_nonempty_repository_does_not_modify_files(monkeypatch):
    calls = []

    def fake_request(method, url, token, **kwargs):
        calls.append((method, url))
        return {
            "full_name": "ExampleOwner/Ready-Repo",
            "html_url": "https://github.com/ExampleOwner/Ready-Repo",
            "size": 10,
            "default_branch": "main",
        }

    monkeypatch.setattr(release_manager, "_github_request", fake_request)
    result = release_manager.initialize_existing_repository("ExampleOwner/Ready-Repo", "token")
    assert result["default_branch"] == "main"
    assert len(calls) == 1 and calls[0][0] == "GET"


def test_setup_ui_has_create_and_existing_repository_actions_and_never_saves_token():
    source = (PROJECT_DIR / "developer_tools.py").read_text(encoding="utf-8")
    assert "Create Repository Automatically" in source
    assert "Set Up Existing Repository" in source
    settings_block = source.split("def _save_settings(self):", 1)[1].split("\n    def ", 1)[0]
    assert "self.token" not in settings_block
    assert "create_github_repository" in source
    assert "initialize_existing_repository" in source


def test_collect_source_files_includes_project_code_but_excludes_generated_and_private_files(tmp_path):
    (tmp_path / "main.py").write_bytes(b"print('main')\n")
    (tmp_path / "README.md").write_text("# Project\n", encoding="utf-8")
    (tmp_path / "developer_tools.py").write_text("# Dev tools\n", encoding="utf-8")
    (tmp_path / "personal-token.txt").write_text("must not upload", encoding="utf-8")
    (tmp_path / ".env").write_text("GITHUB_TOKEN=secret", encoding="utf-8")
    (tmp_path / "dist").mkdir()
    (tmp_path / "dist" / "app.exe").write_bytes(b"MZ")
    (tmp_path / ".venv").mkdir()
    (tmp_path / ".venv" / "secret.py").write_text("secret", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_core.py").write_text("def test_ok(): pass\n", encoding="utf-8")

    files = dict(release_manager.collect_source_files(tmp_path))
    assert files["main.py"] == b"print('main')\n"
    assert "README.md" in files
    assert "developer_tools.py" in files
    assert "tests/test_core.py" in files
    assert "personal-token.txt" not in files
    assert ".env" not in files
    assert "dist/app.exe" not in files
    assert ".venv/secret.py" not in files


def test_sync_project_source_creates_git_commit_for_changed_files(tmp_path, monkeypatch):
    import hashlib

    (tmp_path / "main.py").write_text("print('updated app')\n", encoding="utf-8")
    (tmp_path / "README.md").write_text("# Updated readme\n", encoding="utf-8")
    (tmp_path / "token.txt").write_text("not uploaded", encoding="utf-8")
    calls = []

    def fake_request(method, url, token, *, json_body=None, **kwargs):
        calls.append((method, url, json_body))
        if method == "GET" and url.endswith("/repos/owner/repo"):
            return {"default_branch": "main", "full_name": "owner/repo"}
        if method == "GET" and url.endswith("/git/ref/heads/main"):
            return {"object": {"sha": "parent-commit"}}
        if method == "GET" and url.endswith("/git/commits/parent-commit"):
            return {"tree": {"sha": "parent-tree"}}
        if method == "GET" and url.endswith("/git/trees/parent-tree?recursive=1"):
            return {"tree": [{"path": "README.md", "sha": "old-readme-sha", "type": "blob"}]}
        if method == "POST" and url.endswith("/git/trees"):
            assert json_body["base_tree"] == "parent-tree"
            paths = {entry["path"] for entry in json_body["tree"]}
            assert "main.py" in paths and "README.md" in paths
            assert "token.txt" not in paths
            assert all(entry["mode"] == "100644" and entry["type"] == "blob" for entry in json_body["tree"])
            return {"sha": "new-tree"}
        if method == "POST" and url.endswith("/git/commits"):
            assert json_body["tree"] == "new-tree"
            assert json_body["parents"] == ["parent-commit"]
            assert json_body["message"] == "Update app from test"
            return {"sha": "new-commit", "html_url": "https://github.com/owner/repo/commit/new-commit"}
        if method == "PATCH" and url.endswith("/git/refs/heads/main"):
            assert json_body == {"sha": "new-commit", "force": False}
            return {"ref": "refs/heads/main"}
        raise AssertionError(f"Unexpected GitHub request: {method} {url}")

    monkeypatch.setattr(release_manager, "_github_request", fake_request)
    result = release_manager.sync_project_source(
        "owner/repo", "fake-token", tmp_path, "Update app from test"
    )

    assert result["updated_files"] == 2
    assert result["commit_sha"] == "new-commit"
    assert result["commit_url"].endswith("new-commit")
    assert [method for method, _, _ in calls] == ["GET", "GET", "GET", "GET", "POST", "POST", "PATCH"]


def test_sync_project_source_skips_commit_when_repository_is_current(tmp_path, monkeypatch):
    import hashlib

    local = {
        "main.py": b"print('current')\n",
        "README.md": b"# Current\n",
    }
    for name, content in local.items():
        (tmp_path / name).write_bytes(content)
    remote_tree = []
    for name, content in local.items():
        git_object = b"blob " + str(len(content)).encode("ascii") + b"\0" + content
        remote_tree.append({"path": name, "sha": hashlib.sha1(git_object).hexdigest(), "type": "blob"})

    calls = []

    def fake_request(method, url, token, **kwargs):
        calls.append((method, url))
        if url.endswith("/repos/owner/repo"):
            return {"default_branch": "main"}
        if url.endswith("/git/ref/heads/main"):
            return {"object": {"sha": "parent"}}
        if url.endswith("/git/commits/parent"):
            return {"tree": {"sha": "tree"}}
        if url.endswith("/git/trees/tree?recursive=1"):
            return {"tree": remote_tree}
        raise AssertionError(f"Unexpected request: {method} {url}")

    monkeypatch.setattr(release_manager, "_github_request", fake_request)
    result = release_manager.sync_project_source("owner/repo", "token", tmp_path)
    assert result["updated_files"] == 0
    assert result["message"] == "Already up to date"
    assert [method for method, _ in calls] == ["GET", "GET", "GET", "GET"]


def test_sync_project_source_requires_initialized_default_branch(tmp_path, monkeypatch):
    (tmp_path / "main.py").write_text("print('hi')", encoding="utf-8")
    monkeypatch.setattr(release_manager, "_github_request", lambda *a, **k: {"default_branch": None})
    with pytest.raises(release_manager.GitHubPublishError, match="Set Up Existing Repository"):
        release_manager.sync_project_source("owner/repo", "token", tmp_path)


def test_developer_ui_renames_add_button_and_offers_source_sync():
    main_source = (PROJECT_DIR / "main.py").read_text(encoding="utf-8")
    dev_source = (PROJECT_DIR / "developer_tools.py").read_text(encoding="utf-8")
    assert '("+ Add click position", self.add)' in main_source
    assert 'QPushButton("+ Add circle")' not in main_source
    assert 'QPushButton("Sync Dev Source to GitHub")' in dev_source
    assert "def sync_source(self):" in dev_source


def test_stable_release_syncs_source_before_building_customer_exe():
    source = (PROJECT_DIR / "developer_tools.py").read_text(encoding="utf-8")
    worker = source.split("class PublishWorker", 1)[1].split("class SourceSyncWorker", 1)[0]
    assert "sync_project_source(" in worker
    assert worker.index("sync_project_source(") < worker.index("build_release_exe(")


def test_github_request_retries_transient_failures_with_backoff(monkeypatch):
    attempts = []
    pauses = []

    def fake_request(method, url, token, **kwargs):
        attempts.append(method)
        if len(attempts) < 3:
            raise release_manager.GitHubPublishError("GitHub returned HTTP 503: unavailable")
        return {"ok": True}

    monkeypatch.setattr(release_manager, "_github_request", fake_request)
    monkeypatch.setattr(release_manager, "_retry_pause", pauses.append)
    result = release_manager._github_request_retry("GET", "https://api.github.com/test", "token")
    assert result == {"ok": True}
    assert attempts == ["GET", "GET", "GET"]
    assert pauses == [0, 1]


def test_upload_streams_chunks_uses_separate_timeouts_and_reports_progress(tmp_path, monkeypatch):
    asset = tmp_path / "large.exe"
    asset.write_bytes(b"0123456789")
    sent = bytearray()
    settings = {}
    progress = []

    class FakeSocket:
        def settimeout(self, value):
            settings["write_timeout"] = value

    class FakeResponse:
        status = 201
        reason = "Created"

        def read(self):
            return b'{"id":1}'

    class FakeConnection:
        def __init__(self, host, port, timeout):
            settings["host"] = host
            settings["port"] = port
            settings["connect_timeout"] = timeout
            self.sock = FakeSocket()

        def connect(self):
            settings["connected"] = True

        def putrequest(self, method, target):
            settings["request"] = (method, target)

        def putheader(self, name, value):
            settings[name.lower()] = value

        def endheaders(self):
            settings["headers_finished"] = True

        def send(self, chunk):
            sent.extend(chunk)

        def getresponse(self):
            return FakeResponse()

        def close(self):
            settings["closed"] = True

    monkeypatch.setattr(release_manager.http.client, "HTTPSConnection", FakeConnection)
    monkeypatch.setattr(release_manager, "UPLOAD_CHUNK_SIZE", 4)
    result = release_manager._upload_asset_once(
        "https://uploads.github.com/repos/acct/app/releases/2/assets?name=large.exe",
        "secret-token",
        asset,
        lambda filename, percentage, detail: progress.append((filename, percentage, detail)),
    )

    assert result == {"id": 1}
    assert bytes(sent) == b"0123456789"
    assert settings["connect_timeout"] == release_manager.UPLOAD_CONNECT_TIMEOUT
    assert settings["write_timeout"] == release_manager.UPLOAD_WRITE_TIMEOUT
    assert settings["content-length"] == "10"
    assert settings["authorization"] == "Bearer secret-token"
    assert settings["request"][0] == "POST"
    assert settings["closed"] is True
    assert progress[-1][0:2] == ("large.exe", 100)
    assert "MB/s" in progress[-1][2]


def test_release_create_timeout_recovers_existing_release(tmp_path, monkeypatch):
    asset = tmp_path / "app.exe"
    asset.write_bytes(b"exe")
    calls = []
    tag_checks = {"count": 0}

    def fake_request(method, url, token, *, json_body=None, **kwargs):
        calls.append((method, url))
        if method == "GET" and "/releases/tags/" in url:
            tag_checks["count"] += 1
            if tag_checks["count"] == 1:
                raise release_manager.GitHubPublishError("GitHub returned HTTP 404: Not Found")
            return {
                "id": 18,
                "draft": True,
                "upload_url": "https://uploads.github.com/repos/acct/app/releases/18/assets{?name,label}",
                "assets": [],
            }
        if method == "POST" and url.endswith("/releases"):
            raise release_manager.GitHubPublishError("Could not connect to GitHub: timed out")
        if method == "PATCH":
            return {"html_url": "https://github.com/acct/app/releases/tag/v1.2.3"}
        raise AssertionError(f"Unexpected request: {method} {url}")

    monkeypatch.setattr(release_manager, "_github_request", fake_request)
    monkeypatch.setattr(release_manager, "_upload_asset_once", lambda *args, **kwargs: {})
    result = release_manager.publish_release("acct/app", "token", "1.2.3", asset, "notes")
    assert result.endswith("/releases/tag/v1.2.3")
    assert [method for method, _ in calls].count("POST") == 1
    assert [method for method, _ in calls].count("PATCH") == 1


def test_mismatched_existing_asset_is_deleted_before_reupload(tmp_path, monkeypatch):
    asset = tmp_path / "app.exe"
    asset.write_bytes(b"replacement-exe")
    calls = []

    def fake_request(method, url, token, **kwargs):
        calls.append((method, url))
        if method == "GET" and "/releases/tags/" in url:
            return {
                "id": 23,
                "draft": True,
                "upload_url": "https://uploads.github.com/repos/acct/app/releases/23/assets{?name,label}",
                "assets": [{"id": 91, "name": "app.exe", "size": 2}],
            }
        if method == "DELETE" and url.endswith("/releases/assets/91"):
            return {}
        if method == "PATCH":
            return {"html_url": "https://github.com/acct/app/releases/tag/v1.2.3"}
        raise AssertionError(f"Unexpected request: {method} {url}")

    uploads = []
    monkeypatch.setattr(release_manager, "_github_request", fake_request)
    monkeypatch.setattr(release_manager, "_upload_asset_once", lambda url, token, path, progress=None: uploads.append(path.read_bytes()) or {})
    release_manager.publish_release("acct/app", "token", "1.2.3", asset, "notes")
    assert any(method == "DELETE" for method, _ in calls)
    assert uploads == [b"replacement-exe"]


def test_retry_release_publish_uses_checkpoint_and_clears_it(tmp_path, monkeypatch):
    asset = tmp_path / "release.exe"
    asset.write_bytes(b"windows-exe")
    release_manager.save_publish_state(tmp_path, "acct/app", "3.2.1", "saved notes", True, asset)
    calls = []

    def fake_publish(repository, token, version, path, notes, **kwargs):
        calls.append((repository, token, version, path, notes, kwargs["prerelease"]))
        return "https://github.com/acct/app/releases/tag/v3.2.1"

    monkeypatch.setattr(release_manager, "publish_release", fake_publish)
    url, asset_path = release_manager.retry_release_publish(tmp_path, "new-token")
    assert url.endswith("v3.2.1")
    assert asset_path == str(asset)
    assert calls == [("acct/app", "new-token", "3.2.1", asset, "saved notes", True)]
    assert release_manager.load_publish_state(tmp_path) is None
