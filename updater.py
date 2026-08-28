"""Download newer files from the GitHub Updating folder."""

from __future__ import annotations

import json
from pathlib import Path

import requests
from PyQt6.QtCore import QThread, pyqtSignal

UPDATE_API = "https://api.github.com/repos/actincide17/chatroom-updatinggg/contents/Updating?ref=main"
HEADERS = {"User-Agent": "Nightwire-Updater"}
SKIP_NAMES = {".update_state.json", "users.json", "profile.json"}


class UpdateWorker(QThread):
    progress = pyqtSignal(int)
    status = pyqtSignal(str)
    finished_ok = pyqtSignal(str)
    finished_err = pyqtSignal(str)

    def __init__(self, dest: Path, parent=None):
        super().__init__(parent)
        self.dest = dest
        self.state_path = dest / ".update_state.json"

    def run(self) -> None:
        try:
            self.status.emit("Checking GitHub for updates…")
            res = requests.get(UPDATE_API, headers=HEADERS, timeout=20)
            res.raise_for_status()
            items = res.json()
            if not isinstance(items, list):
                self.finished_err.emit("Unexpected GitHub response.")
                return

            files = [item for item in items if item.get("type") == "file"]
            if not files:
                self.finished_ok.emit("No update files were listed.")
                return

            previous = {}
            if self.state_path.exists():
                try:
                    previous = json.loads(self.state_path.read_text(encoding="utf-8"))
                except json.JSONDecodeError:
                    previous = {}

            changed = []
            for item in files:
                name = item.get("name") or ""
                if name in SKIP_NAMES:
                    continue
                sha = item.get("sha") or ""
                if previous.get(name) != sha:
                    changed.append(item)

            if not changed:
                self.finished_ok.emit("You already have the latest files.")
                return

            self.dest.mkdir(parents=True, exist_ok=True)
            shas = dict(previous)
            total = len(changed)
            for i, item in enumerate(changed, start=1):
                name = item["name"]
                url = item.get("download_url")
                if not url:
                    continue
                self.status.emit(f"Updating {name} ({i}/{total})…")
                download = requests.get(url, headers=HEADERS, timeout=60)
                download.raise_for_status()
                target = self.dest / name
                target.write_bytes(download.content)
                shas[name] = item.get("sha") or ""
                self.progress.emit(int(i / total * 100))

            self.state_path.write_text(json.dumps(shas, indent=2), encoding="utf-8")
            self.finished_ok.emit(f"Updated {len(changed)} file(s). Restart Nightwire to load them.")
        except Exception as exc:
            self.finished_err.emit(str(exc))
