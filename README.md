# Souls Clicker Shenanigans

A Windows desktop screen-position hotkey clicker.

## Circle behavior
- When you add a circle, first choose **Toggle Clicker** or **Single Press**.
- **Toggle Clicker:** press the assigned keyboard key once to start clicking at the configured rate; press it again to stop.
- **Single Press:** each press of the assigned keyboard key produces exactly one click.
- There is no clicks-per-key-press/burst setting. The only rate control is **Clicks per second** (1–100).
- Choose left, right, or middle mouse button.
- **No cursor movement** is the default: the app sends mouse messages directly to the window underneath the circle position, without moving the physical pointer.
- **Move cursor (compatibility)** is an optional fallback for games/apps that ignore window messages; this method moves the pointer to the target before clicking.
- Right-click a circle to assign/change its key, edit its settings, move it, or delete it. Left-click a circle to assign/change its key.
- Press **Insert** to hide/show circles; their hotkeys continue working while hidden.

## Placement
- Click **Add click position**, select its behavior, and the app minimizes.
- Move the mouse freely and left-click the desired screen position. There is no fullscreen overlay or mouse suppression. The placement click passes through to the application underneath.
- Press **Esc** to cancel placement.

## Saving and importing layouts
- Circles are temporary and are never automatically restored at startup.
- When closing with circles present, choose **Save .dot**, **Discard**, or **Cancel**.
- Use **Import .dot** to load a saved layout. Import replaces the current session after confirmation.
- Existing KeyCircle Clicker `.dot` layouts remain importable; the internal layout identifier is retained for compatibility.
- The app uses `%LOCALAPPDATA%\SoulsClickerShenanigans` for preferences and diagnostics. Existing default click settings are migrated from the prior `%LOCALAPPDATA%\KeyCircleClicker` folder when found.

## Running the normal app from source
Double-click `run.bat`. It creates a local `.venv` on first launch, installs runtime dependencies, and starts `main.py` directly.

## Development build
The project has a separate Dev entry point and build:

1. Extract the complete project folder.
2. Double-click `build_dev.bat`. It creates `.venv`, installs runtime/build/test dependencies, compiles the code, runs the test suite, and builds the Dev app.
3. Launch `dist\dev\Souls Clicker Shenanigans Dev\Souls Clicker Shenanigans Dev.exe` (or use `run_dev.bat` to run the Dev version from source).
4. In the Dev app, select **Developer Tools / Publish Release**.

The Dev build has a publishing window that builds a separate customer-facing Windows executable from `main.py`. It does **not** package the Dev launcher or show the Dev publishing controls in the stable app.

### Create or set up the GitHub repository automatically
Open **Developer Tools / Publish Release** and paste your GitHub fine-grained personal access token into **GitHub token**. The token is only held in memory for the current setup/publish operation and is never saved.

There are two setup buttons:

- **Create Repository Automatically:** enter a repository name and description, choose public or private, and confirm. The app identifies the GitHub account that owns the token, creates the repository under that account, initializes it with a README and Python `.gitignore`, then fills in the `owner/repository` field automatically.
- **Set Up Existing Repository:** for a repository you already created (including GitHub's empty Quick setup page), enter `owner/repository` first and click this button. The app checks access and, when the repository is empty, adds a README to create its first commit/default branch. It does not overwrite existing files.

The automatic creation action requires a fine-grained personal access token with **Repository creation: Read and write** and **Contents: Read and write**, configured for **All repositories**. The existing-repository setup and release publishing require **Contents: Read and write** access to the selected repository. The publisher explains permission-related 403/404 responses. GitHub documents the repository-creation permission [here](https://docs.github.com/en/rest/repos/repos#create-a-repository-for-the-authenticated-user) and the authenticated-user creation endpoint [here](https://docs.github.com/en/rest/repos/repos#create-a-repository-for-the-authenticated-user).

After setup, the publisher remembers the repository and last version locally (not the token).

### Sync source updates to GitHub
- Click **Sync Dev Source to GitHub** to commit the current clicker source to the selected repository's default branch.
- The sync includes the main app, core settings, click backend, Dev publisher/release code, requirements, launch/build scripts, README, and `tests/*.py`.
- It deliberately excludes `.venv`, `build`, `dist`, EXEs, generated logs, settings, tokens, and arbitrary files. Existing unrelated repository files are preserved.
- GitHub receives a normal source commit. The app compares each local file to the current repository tree and skips unchanged files; it does not force-push.
- Every **Build Stable EXE & Publish to GitHub** operation automatically syncs changed source files before it runs source compilation/tests and builds the production EXE.
- The token is only held in memory and is not persisted.

Then set:

- **Release version:** semantic version such as `0.1.0`; the publisher creates the `v0.1.0` tag.
- **Release notes:** text shown on the GitHub release page.
- Optionally mark the release as a prerelease.

Click **Build Stable EXE & Publish to GitHub**. The tool first syncs changed source files, then compiles the source, runs all automated tests, builds a one-file, windowed Windows EXE using the production `main.py` entry point, creates or resumes the matching GitHub release, uploads the EXE, and publishes the release.

Uploads are streamed from disk instead of loading the full EXE into memory. The upload connection and write timeouts are configured separately. Temporary network/server failures are retried with exponential backoff. The publisher checks the release and its assets before creating or uploading anything, so retrying does not create a second release or duplicate an asset. If publishing is interrupted, the draft and already-built EXE are kept. **Retry Publishing** resumes from that saved build; paste your GitHub token again because it is never stored. The publisher shows the current filename, upload percentage, bytes sent, and transfer speed. A local EXE remains in `dist\github-release-assets\`.

A non-secret resume checkpoint is stored under `build\github-publish-state.json`. Complete a pending release with **Retry Publishing** before starting a different release. Repository setup only creates/initializes the repository metadata files. Source code is uploaded later by **Sync Dev Source to GitHub** or automatically before each stable release. The release publisher separately uploads the customer-facing EXE as a GitHub Release asset. A new version/tag is required for each new release; an existing tag is resumed rather than recreated.

GitHub documents [creating a repository for the authenticated user](https://docs.github.com/en/rest/repos/repos#create-a-repository-for-the-authenticated-user), [creating/updating repository files](https://docs.github.com/en/rest/repos/contents#create-or-update-file-contents), and [creating releases](https://docs.github.com/en/rest/releases/releases).

## Building a regular EXE manually
Run `build_windows.bat`; output is in `dist\Souls Clicker Shenanigans\`. This is the standard non-Dev entry point. For a single-file GitHub release, use the Dev publisher instead.

## Verification
Run `verify.bat` to compile the source modules and execute automated tests for the core settings, click-delivery backend, and GitHub release-building logic. `build_dev.bat` and the Dev publisher both run the automated checks before packaging. This does not replace testing actual Windows keyboard hooks, the Qt GUI, and mouse injection on a Windows machine.

## Troubleshooting
- The Qt message `SetProcessDpiAwarenessContext() failed: Access is denied` can occur when Windows or another loaded component has already established the process DPI-awareness context. It is a Qt warning and is separate from a Python traceback; investigate the traceback if startup actually stops.
- Before clicking, marker windows are temporarily hidden so the target window beneath the saved circle coordinate can be identified.
- The no-cursor method uses `WindowFromPoint`, `ScreenToClient`, and `SendMessageTimeoutW` to send `WM_MOUSEMOVE` plus the selected button-down/button-up messages directly to that window. It does not call `SetCursorPos` or `SendInput`.
- This is window-message automation, not a hardware-level mouse event. Some games, browsers, elevated apps, and software using Raw Input/DirectInput or custom input systems may ignore these messages. For those, explicitly choose **Move cursor (compatibility)** in the circle's settings.
- Errors are written to `%LOCALAPPDATA%\SoulsClickerShenanigans\diagnostics.log`.
- PyAutoGUI's fail-safe remains enabled only for the optional cursor-moving compatibility method.
- Test the no-cursor method in a harmless standard desktop application first.
