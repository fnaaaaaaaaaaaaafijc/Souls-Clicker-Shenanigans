"""Dev-only publishing UI. This module is imported only by dev_launcher.py."""
from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import QThread, Signal, Qt
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPushButton, QTextEdit, QVBoxLayout, QProgressBar,
)

from core import APP_VERSION
from release_manager import (
    build_release_exe,
    find_project_root,
    normalize_version,
    publish_release,
    create_github_repository,
    initialize_existing_repository,
    validate_repository,
    validate_repository_name,
    sync_project_source,
    save_publish_state, load_publish_state, clear_publish_state,
    retry_release_publish, log_publisher_error,
)

APP_DIR = Path.home() / "AppData" / "Local" / "SoulsClickerShenanigans"
DEV_SETTINGS = APP_DIR / "developer-publisher.json"


class PublishWorker(QThread):
    progress = Signal(str)
    upload_progress = Signal(str, int, str)
    succeeded = Signal(str, str)
    failed = Signal(str)

    def __init__(self, project_root, repository, token, version, notes, prerelease):
        super().__init__()
        self.project_root = project_root
        self.repository = repository
        self.token = token
        self.version = version
        self.notes = notes
        self.prerelease = prerelease

    def run(self):
        try:
            sync_result = sync_project_source(
                self.repository,
                self.token,
                self.project_root,
                commit_message=f"Release v{self.version}: sync application source",
                progress=self.progress.emit,
            )
            if sync_result["updated_files"]:
                self.progress.emit(
                    f"Committed {sync_result['updated_files']} source file(s) before building the stable release."
                )
            else:
                self.progress.emit("Source repository already matches the current project.")
            asset = build_release_exe(
                self.project_root, self.version, progress=self.progress.emit
            )
            save_publish_state(
                self.project_root, self.repository, self.version, self.notes,
                self.prerelease, asset,
            )
            url = publish_release(
                self.repository,
                self.token,
                self.version,
                asset,
                self.notes,
                prerelease=self.prerelease,
                progress=self.progress.emit,
                upload_progress=self.upload_progress.emit,
            )
            clear_publish_state(self.project_root)
            self.succeeded.emit(url, str(asset))
        except Exception as exc:
            try:
                log_path = log_publisher_error("stable release publishing", exc)
                self.failed.emit(f"{exc}\n\nFull diagnostic log: {log_path}")
            except Exception:
                self.failed.emit(str(exc))
        finally:
            self.token = ""

class SourceSyncWorker(QThread):
    progress = Signal(str)
    succeeded = Signal(str, str, int)
    failed = Signal(str)

    def __init__(self, project_root, repository, token, commit_message):
        super().__init__()
        self.project_root = project_root
        self.repository = repository
        self.token = token
        self.commit_message = commit_message

    def run(self):
        try:
            result = sync_project_source(
                self.repository,
                self.token,
                self.project_root,
                commit_message=self.commit_message,
                progress=self.progress.emit,
            )
            self.succeeded.emit(
                result["repository"], str(result.get("commit_url") or ""),
                int(result.get("updated_files") or 0),
            )
        except Exception as exc:
            self.failed.emit(str(exc))
        finally:
            self.token = ""


class RetryPublishWorker(QThread):
    progress = Signal(str)
    upload_progress = Signal(str, int, str)
    succeeded = Signal(str, str)
    failed = Signal(str)

    def __init__(self, project_root, token):
        super().__init__()
        self.project_root = project_root
        self.token = token

    def run(self):
        try:
            url, asset = retry_release_publish(
                self.project_root,
                self.token,
                progress=self.progress.emit,
                upload_progress=self.upload_progress.emit,
            )
            self.succeeded.emit(url, asset)
        except Exception as exc:
            try:
                log_path = log_publisher_error("resuming GitHub release publishing", exc)
                self.failed.emit(f"{exc}\n\nFull diagnostic log: {log_path}")
            except Exception:
                self.failed.emit(str(exc))
        finally:
            self.token = ""

class RepositoryCreateDialog(QDialog):
    """Collect repository details before creating anything on the user's GitHub account."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Create GitHub Repository")
        self.setMinimumWidth(430)
        self.name = QLineEdit("Souls-Clicker-Shenanigans")
        self.description = QLineEdit("A Windows desktop autoclicker with configurable screen-position hotkeys.")
        self.private = QCheckBox("Create as private repository")
        form = QFormLayout()
        form.addRow("Repository name", self.name)
        form.addRow("Description", self.description)
        form.addRow("Visibility", self.private)
        note = QLabel(
            "The app will create the repository under the GitHub account that owns the token, "
            "initialize it with a README and Python .gitignore, and fill in the publisher. "
            "No app source code is uploaded by this setup step."
        )
        note.setWordWrap(True)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Create repository")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(note)
        layout.addWidget(buttons)

    def values(self):
        return {
            "name": validate_repository_name(self.name.text()),
            "description": self.description.text().strip(),
            "private": self.private.isChecked(),
        }


class RepositorySetupWorker(QThread):
    progress = Signal(str)
    succeeded = Signal(str, str, str)
    failed = Signal(str)

    def __init__(self, mode, token, repository="", name="", description="", private=False):
        super().__init__()
        self.mode = mode
        self.token = token
        self.repository = repository
        self.name = name
        self.description = description
        self.private = private

    def run(self):
        try:
            if self.mode == "create":
                result = create_github_repository(
                    self.token, self.name, self.description, self.private, self.progress.emit
                )
            else:
                result = initialize_existing_repository(
                    self.repository, self.token, self.progress.emit
                )
            self.succeeded.emit(
                result["full_name"], result["html_url"], str(result.get("default_branch") or "")
            )
        except Exception as exc:
            self.failed.emit(str(exc))
        finally:
            self.token = ""


class DeveloperPublisherDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Developer Tools — Publish Stable Release")
        self.setMinimumSize(570, 590)
        self.project_root = find_project_root()
        self.worker = None
        self.setup_worker = None
        self.sync_worker = None
        self.retry_worker = None
        self.busy = False

        saved = self._load_settings()
        self.repository = QLineEdit(saved.get("repository", ""))
        self.repository.setPlaceholderText("GitHub owner/repository")
        self.version = QLineEdit(saved.get("version", APP_VERSION))
        self.version.setPlaceholderText("1.0.0")
        self.token = QLineEdit()
        self.token.setEchoMode(QLineEdit.Password)
        self.token.setPlaceholderText("ghp_… or github_pat_…")
        self.notes = QTextEdit()
        self.notes.setPlaceholderText("What's new in this release?")
        self.notes.setPlainText("Windows release of Souls Clicker Shenanigans.")
        self.prerelease = QCheckBox("Mark this as a prerelease")

        intro = QLabel(
            "This tool builds a separate customer-facing Windows EXE from main.py, "
            "then uploads it to a GitHub Release. Dev-only tools are not included in that EXE."
        )
        intro.setWordWrap(True)
        root = QVBoxLayout(self)
        root.addWidget(intro)

        if self.project_root:
            location_text = f"Project source found: {self.project_root}"
            location_color = "#9bd6a8"
        else:
            location_text = "Project source not found. Keep this Dev build inside the extracted project folder, then launch it again."
            location_color = "#ffbd7a"
        self.location = QLabel(location_text)
        self.location.setWordWrap(True)
        self.location.setStyleSheet(f"color:{location_color};font-size:11px")
        root.addWidget(self.location)

        form = QFormLayout()
        form.addRow("GitHub repository", self.repository)
        form.addRow("Release version", self.version)
        form.addRow("GitHub token (not saved)", self.token)
        root.addLayout(form)

        setup_buttons = QHBoxLayout()
        self.create_repository_button = QPushButton("Create Repository Automatically")
        self.create_repository_button.clicked.connect(self.create_repository)
        self.initialize_repository_button = QPushButton("Set Up Existing Repository")
        self.initialize_repository_button.clicked.connect(self.initialize_repository)
        setup_buttons.addWidget(self.create_repository_button)
        setup_buttons.addWidget(self.initialize_repository_button)
        root.addLayout(setup_buttons)

        self.sync_button = QPushButton("Sync Dev Source to GitHub")
        self.sync_button.setToolTip(
            "Commit the latest clicker source files to the selected repository's default branch. "
            "Generated builds, tokens, and local settings are excluded."
        )
        self.sync_button.clicked.connect(self.sync_source)
        root.addWidget(self.sync_button)

        token_help = QLabel(
            'For creating a new repository, use a fine-grained token with "Repository creation: Read and write" '
            'and "Contents: Read and write" permissions, available to all repositories. For an existing repository, '
            'grant that repository Contents: Read and write. '
            '<a href="https://github.com/settings/personal-access-tokens/new">Create a GitHub token</a>. '
            "The token is used only for setup, source sync, and publishing. It is never written to settings or logs. "
            "Source sync commits the current allowlisted app source files to the repository's default branch."
        )
        token_help.setOpenExternalLinks(True)
        token_help.setWordWrap(True)
        token_help.setStyleSheet("color:#bdaecb;font-size:11px")
        root.addWidget(token_help)

        root.addWidget(QLabel("Release notes"))
        self.notes.setMinimumHeight(125)
        root.addWidget(self.notes, 1)
        root.addWidget(self.prerelease)

        self.status = QLabel("Ready to build and publish the stable EXE.")
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        root.addWidget(self.status)
        self.upload_bar = QProgressBar()
        self.upload_bar.setRange(0, 100)
        self.upload_bar.setValue(0)
        self.upload_bar.setFormat("Upload progress: %p%")
        root.addWidget(self.upload_bar)

        buttons = QHBoxLayout()
        self.publish_button = QPushButton("Build Stable EXE & Publish to GitHub")
        self.publish_button.clicked.connect(self.publish)
        self.retry_button = QPushButton("Retry Publishing")
        self.retry_button.clicked.connect(self.retry_publish)
        self.retry_button.setEnabled(False)
        self.close_button = QPushButton("Close")
        self.close_button.clicked.connect(self.reject)
        buttons.addWidget(self.publish_button, 1)
        buttons.addWidget(self.retry_button)
        buttons.addWidget(self.close_button)
        root.addLayout(buttons)
        self.setStyleSheet("""
            QDialog { background:#17121f; color:#f3ebff; font-family:'Segoe UI'; }
            QLineEdit, QTextEdit { background:#211a2b; color:#f3ebff; border:1px solid #49365f; border-radius:6px; padding:7px; }
            QPushButton { background:#342343; border:1px solid #684b88; border-radius:7px; padding:9px; }
            QPushButton:hover { background:#4b3263; }
            QLabel { color:#f3ebff; }
        """)
        if not self.project_root:
            self.publish_button.setEnabled(False)
            self.sync_button.setEnabled(False)
        self._refresh_retry_button()

    def _load_settings(self):
        try:
            if DEV_SETTINGS.is_file():
                value = json.loads(DEV_SETTINGS.read_text(encoding="utf-8"))
                if isinstance(value, dict):
                    return value
        except Exception:
            pass
        return {}

    def _save_settings(self):
        # Intentionally persist only repo/version, never the GitHub token.
        try:
            APP_DIR.mkdir(parents=True, exist_ok=True)
            DEV_SETTINGS.write_text(
                json.dumps({
                    "repository": self.repository.text().strip(),
                    "version": normalize_version(self.version.text()),
                }, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass

    def _set_setup_busy(self, busy):
        self.busy = bool(busy)
        self.create_repository_button.setEnabled(not busy)
        self.initialize_repository_button.setEnabled(not busy)
        self.sync_button.setEnabled(not busy and self.project_root is not None)
        self.publish_button.setEnabled(not busy and self.project_root is not None)
        self.retry_button.setEnabled(not busy and self._has_retry_state())
        self.close_button.setEnabled(not busy)

    def _has_retry_state(self):
        return bool(self.project_root and load_publish_state(self.project_root))

    def _refresh_retry_button(self):
        state = load_publish_state(self.project_root) if self.project_root else None
        self.retry_button.setEnabled(bool(state) and not self.busy)
        if state:
            self.retry_button.setToolTip(
                f"Resume {state['repository']} release v{state['version']} using the already-built EXE. Enter your GitHub token again."
            )
            self.status.setText(
                f"A built release is ready to resume: {state['repository']} v{state['version']}. Paste your GitHub token and select Retry Publishing."
            )

    def create_repository(self):
        if self.busy:
            return
        token = self.token.text().strip()
        if not token:
            QMessageBox.warning(self, "GitHub token required", "Enter your GitHub token first. The token is not saved.")
            return
        dialog = RepositoryCreateDialog(self)
        if dialog.exec() != QDialog.Accepted:
            return
        try:
            values = dialog.values()
        except Exception as exc:
            QMessageBox.warning(self, "Invalid repository name", str(exc))
            return
        visibility = "private" if values["private"] else "public"
        answer = QMessageBox.question(
            self,
            "Create GitHub repository?",
            f"Create {values['name']} as a {visibility} repository under the GitHub account that owns your token?\n\n"
            "The app will initialize it with a README and Python .gitignore. No source code will be uploaded yet.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        self._start_repository_setup(
            "create", token, name=values["name"], description=values["description"], private=values["private"]
        )

    def initialize_repository(self):
        if self.busy:
            return
        token = self.token.text().strip()
        repository = self.repository.text().strip()
        if not token:
            QMessageBox.warning(self, "GitHub token required", "Enter your GitHub token first. The token is not saved.")
            return
        try:
            validate_repository(repository)
        except Exception as exc:
            QMessageBox.warning(self, "Repository required", str(exc))
            return
        answer = QMessageBox.question(
            self,
            "Set up existing repository?",
            f"Connect to {repository} and initialize it with a README if it is empty?\n\n"
            "This does not overwrite existing files or upload app source code.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        self._start_repository_setup("existing", token, repository=repository)

    def _start_repository_setup(self, mode, token, **kwargs):
        self._set_setup_busy(True)
        self.status.setText("Starting GitHub repository setup…")
        self.setup_worker = RepositorySetupWorker(mode, token, **kwargs)
        self.setup_worker.progress.connect(self.status.setText)
        self.setup_worker.succeeded.connect(self._repository_setup_succeeded)
        self.setup_worker.failed.connect(self._repository_setup_failed)
        self.setup_worker.finished.connect(self._repository_setup_finished)
        self.setup_worker.start()

    def _repository_setup_succeeded(self, repository, url, branch):
        self.repository.setText(repository)
        self._save_settings()
        self.status.setText(f"GitHub repository ready: {repository} ({branch or 'branch initialized'})")
        QMessageBox.information(
            self,
            "GitHub repository ready",
            f"Repository setup completed.\n\n{repository}\nDefault branch: {branch or 'not reported'}\n\n"
            f"Open repository: {url}\n\n"
            "Your repository is now selected in the publisher. Your token remains only in this app's current session. "
            "Click 'Build Stable EXE & Publish to GitHub' when you are ready to create the first release.",
        )

    def _repository_setup_failed(self, message):
        self.status.setText("GitHub repository setup failed. See the error details.")
        QMessageBox.critical(self, "GitHub setup failed", message)

    def _repository_setup_finished(self):
        self._set_setup_busy(False)
        self.setup_worker = None

    def sync_source(self):
        if self.busy:
            return
        try:
            repository = self.repository.text().strip()
            validate_repository(repository)
            token = self.token.text().strip()
            if not token:
                raise ValueError("Enter your GitHub personal access token to sync the source. The token is not saved.")
            if self.project_root is None:
                raise FileNotFoundError("Could not find the Souls Clicker Shenanigans source project.")
        except Exception as exc:
            QMessageBox.warning(self, "Check GitHub sync details", str(exc))
            return

        answer = QMessageBox.question(
            self,
            "Sync clicker source to GitHub?",
            f"Commit the current Souls Clicker Shenanigans source files to {repository}?\n\n"
            "This updates the repository's default branch. Build folders, EXEs, local settings, and tokens are excluded. "
            "Existing unrelated repository files are preserved.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return

        self._save_settings()
        self._set_setup_busy(True)
        self.status.setText("Starting source sync…")
        self.sync_worker = SourceSyncWorker(
            self.project_root,
            repository,
            token,
            "Update Souls Clicker Shenanigans source from Dev",
        )
        # Keep the token in this dialog's memory so the user can sync again or publish
        # immediately afterward; it is never written to the settings file.
        self.sync_worker.progress.connect(self.status.setText)
        self.sync_worker.succeeded.connect(self._source_sync_succeeded)
        self.sync_worker.failed.connect(self._source_sync_failed)
        self.sync_worker.finished.connect(self._source_sync_finished)
        self.sync_worker.start()

    def _source_sync_succeeded(self, repository, commit_url, updated_files):
        if updated_files:
            details = f"Updated {updated_files} source file(s) in {repository}."
            if commit_url:
                details += f"\n\nCommit: {commit_url}"
            self.status.setText(details)
            QMessageBox.information(self, "Source synced to GitHub", details)
        else:
            details = f"{repository} already has the latest source files. No new commit was needed."
            self.status.setText(details)
            QMessageBox.information(self, "Already up to date", details)

    def _source_sync_failed(self, message):
        self.status.setText("Source sync failed. See the error details.")
        QMessageBox.critical(self, "GitHub source sync failed", message)

    def _source_sync_finished(self):
        self._set_setup_busy(False)
        self.sync_worker = None

    def publish(self):
        if self.busy:
            return
        try:
            repository = self.repository.text().strip()
            validate_repository(repository)
            version = normalize_version(self.version.text())
            token = self.token.text().strip()
            if not token:
                raise ValueError("Enter a GitHub personal access token to publish the release.")
            if self.project_root is None:
                raise FileNotFoundError("Could not find the Souls Clicker Shenanigans source project.")
        except Exception as exc:
            QMessageBox.warning(self, "Check release details", str(exc))
            return

        tag = "v" + version
        answer = QMessageBox.question(
            self,
            "Build and publish stable release?",
            f"Sync the latest app source to {repository}, build the non-Dev EXE, and publish {tag}?\n\n"
            "The Dev app will commit changed source files first, then create a GitHub Release and upload the Windows executable.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return

        pending = load_publish_state(self.project_root)
        if pending:
            QMessageBox.warning(
                self,
                "A release is already waiting to resume",
                f"Finish or retry {pending['repository']} v{pending['version']} with Retry Publishing before starting another release. "
                "The saved build and checkpoint will be kept.",
            )
            self._refresh_retry_button()
            return

        self._save_settings()
        self.upload_bar.setValue(0)
        self._set_setup_busy(True)
        self.status.setText("Syncing the latest source to GitHub before the stable build…")
        self.worker = PublishWorker(
            self.project_root,
            repository,
            token,
            version,
            self.notes.toPlainText(),
            self.prerelease.isChecked(),
        )
        self.token.clear()
        self.worker.progress.connect(self.status.setText)
        self.worker.upload_progress.connect(self._upload_progress)
        self.worker.succeeded.connect(self._publish_succeeded)
        self.worker.failed.connect(self._publish_failed)
        self.worker.finished.connect(self._worker_finished)
        self.worker.start()

    def _upload_progress(self, filename, percentage, detail):
        self.upload_bar.setValue(percentage)
        self.status.setText(f"Uploading {filename} — {percentage}%\n{detail}")

    def _publish_succeeded(self, url, asset_path):
        self.upload_bar.setValue(100)
        self.retry_button.setEnabled(False)
        self.status.setText(f"Published successfully: {url}\nLocal EXE: {asset_path}")
        QMessageBox.information(
            self,
            "GitHub release published",
            f"The stable, non-Dev EXE was published successfully.\n\n{url}\n\n"
            f"A local copy is available at:\n{asset_path}",
        )

    def _publish_failed(self, message):
        pending = self._has_retry_state()
        self.status.setText(
            "Publishing failed. Your built EXE was kept; any GitHub draft is retained for retry." if pending
            else "Publishing failed. See the diagnostic log for details."
        )
        QMessageBox.critical(self, "Release publishing failed", message)

    def retry_publish(self):
        if self.busy:
            return
        state = load_publish_state(self.project_root) if self.project_root else None
        if not state:
            self._refresh_retry_button()
            QMessageBox.information(self, "Nothing to resume", "There is no saved release build to resume. Build a stable release first.")
            return
        token = self.token.text().strip()
        if not token:
            QMessageBox.warning(self, "GitHub token required", "Paste your GitHub personal access token again. It is not saved.")
            return
        self._set_setup_busy(True)
        self.upload_bar.setValue(0)
        self.status.setText(f"Resuming {state['repository']} v{state['version']}…")
        self.retry_worker = RetryPublishWorker(self.project_root, token)
        self.token.clear()
        self.retry_worker.progress.connect(self.status.setText)
        self.retry_worker.upload_progress.connect(self._upload_progress)
        self.retry_worker.succeeded.connect(self._publish_succeeded)
        self.retry_worker.failed.connect(self._publish_failed)
        self.retry_worker.finished.connect(self._retry_worker_finished)
        self.retry_worker.start()

    def _retry_worker_finished(self):
        self._set_setup_busy(False)
        self.retry_worker = None
        self._refresh_retry_button()

    def _worker_finished(self):
        self._set_setup_busy(False)
        self.worker = None
        self._refresh_retry_button()

    def closeEvent(self, event):
        if self.busy:
            QMessageBox.information(self, "Publish in progress", "Wait for the current build and upload to finish before closing this window.")
            event.ignore()
            return
        event.accept()
