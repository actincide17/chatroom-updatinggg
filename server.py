"""Nightwire WebSocket server: chat, DMs, roles, voice relay."""

from __future__ import annotations

import argparse
import json
import secrets
import time
from pathlib import Path
from typing import Any

from aiohttp import WSMsgType, web

MAX_USERNAME = 24
MAX_MESSAGE = 2000
MAX_AVATAR = 80_000
VOICE_CAP = 5
ROOT_NAME = "Root"
DATA_PATH = Path(__file__).resolve().parent / "data" / "users.json"

VOICE_ROOMS = ("lounge", "stage")
TEXT_CHANNELS = ("general", "help")

RULES_TEXT = """Nightwire rules
1. Be respectful. No harassment, slurs, or targeting other people.
2. No spam, floods, or repeated pings.
3. Usernames are permanent. Do not try to impersonate someone else.
4. Keep DMs civil. If someone asks you to stop, stop.
5. Voice rooms are limited to 5 people. Do not blast music or noise.
6. Only Root can create or remove custom roles.
7. If you need help, use the Help channel."""


def now_ts() -> int:
    return int(time.time())


def is_root(name: str) -> bool:
    return name.lower() == ROOT_NAME.lower()


class Store:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.data: dict[str, Any] = {"users": {}, "roles": ["Vip"]}
        self.load()

    def load(self) -> None:
        if self.path.exists():
            try:
                self.data = json.loads(self.path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                pass
        self.data.setdefault("users", {})
        self.data.setdefault("roles", ["Vip"])
        if "Vip" not in self.data["roles"]:
            self.data["roles"].append("Vip")

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, indent=2), encoding="utf-8")

    def find_user(self, name: str) -> tuple[str, dict[str, Any]] | None:
        for saved, record in self.data["users"].items():
            if saved.lower() == name.lower():
                return saved, record
        return None

    def claim(self, name: str, token: str | None, avatar: str | None) -> tuple[str, str, str | None]:
        """Return (canonical_name, token, error)."""
        found = self.find_user(name)
        if found:
            saved, record = found
            if token and token == record.get("token"):
                if avatar:
                    record["avatar"] = avatar
                    self.save()
                return saved, record["token"], None
            if token:
                return saved, "", "That username is already taken."
            return saved, "", "That username is already taken."
        new_token = secrets.token_hex(16)
        record = {"token": new_token, "avatar": avatar or "", "roles": [], "created": now_ts()}
        self.data["users"][name] = record
        self.save()
        return name, new_token, None


class ChatServer:
    def __init__(self) -> None:
        self.store = Store(DATA_PATH)
        self.sockets: dict[web.WebSocketResponse, str] = {}
        self.by_name: dict[str, web.WebSocketResponse] = {}
        self.voice: dict[str, set[str]] = {room: set() for room in VOICE_ROOMS}
        self.kicked: set[str] = set()

    def online_names(self) -> list[str]:
        return sorted(self.by_name.keys(), key=str.lower)

    def roster(self) -> list[dict[str, Any]]:
        online = {n.lower() for n in self.by_name}
        rows = []
        names = set(self.store.data["users"].keys()) | set(self.by_name.keys())
        for name in sorted(names, key=str.lower):
            saved = self.store.find_user(name)
            record = saved[1] if saved else {"roles": [], "avatar": ""}
            canonical = saved[0] if saved else name
            rows.append({
                "name": canonical,
                "online": canonical.lower() in online,
                "roles": list(record.get("roles") or []),
                "avatar": record.get("avatar") or "",
                "root": is_root(canonical),
            })
        return rows

    def state_packet(self) -> dict[str, Any]:
        return {
            "type": "state",
            "users": self.roster(),
            "roles": list(self.store.data["roles"]),
            "voice": {room: sorted(members) for room, members in self.voice.items()},
            "online": self.online_names(),
        }

    async def send(self, ws: web.WebSocketResponse, payload: dict[str, Any]) -> None:
        if ws.closed:
            return
        try:
            await ws.send_json(payload)
        except Exception:
            pass

    async def send_bin(self, ws: web.WebSocketResponse, data: bytes) -> None:
        if ws.closed:
            return
        try:
            await ws.send_bytes(data)
        except Exception:
            pass

    async def broadcast(self, payload: dict[str, Any], exclude: web.WebSocketResponse | None = None) -> None:
        for ws in list(self.sockets):
            if ws is exclude:
                continue
            await self.send(ws, payload)

    async def push_state(self) -> None:
        await self.broadcast(self.state_packet())

    def find_online(self, target: str) -> tuple[str, web.WebSocketResponse] | None:
        for name, ws in self.by_name.items():
            if name.lower() == target.lower():
                return name, ws
        return None

    async def handle_ws(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(max_msg_size=2_000_000)
        await ws.prepare(request)
        username: str | None = None
        try:
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    try:
                        data = json.loads(msg.data)
                    except json.JSONDecodeError:
                        await self.send(ws, {"type": "error", "message": "Invalid JSON."})
                        continue
                    if not isinstance(data, dict):
                        continue
                    username = await self._on_packet(ws, username, data)
                elif msg.type == WSMsgType.BINARY:
                    if username:
                        await self._voice_frame(username, bytes(msg.data))
                elif msg.type in (WSMsgType.CLOSE, WSMsgType.CLOSING, WSMsgType.ERROR):
                    break
        finally:
            await self._disconnect(ws, username)
        return ws

    async def _on_packet(self, ws: web.WebSocketResponse, username: str | None, data: dict[str, Any]) -> str | None:
        kind = data.get("type")
        if username is None:
            if kind != "join":
                await self.send(ws, {"type": "error", "message": "Send a join packet first."})
                return None
            return await self._join(ws, data)

        if kind == "chat":
            await self._chat(username, data)
        elif kind == "dm":
            await self._dm(ws, username, data)
        elif kind == "profile":
            await self._profile(username, data)
        elif kind == "voice_join":
            await self._voice_join(ws, username, data)
        elif kind == "voice_leave":
            await self._voice_leave(username)
        elif kind == "root":
            await self._root(ws, username, data)
        else:
            await self.send(ws, {"type": "error", "message": f"Unknown type: {kind}"})
        return username

    async def _join(self, ws: web.WebSocketResponse, data: dict[str, Any]) -> str | None:
        name = str(data.get("username") or "").strip()
        token = str(data.get("token") or "").strip() or None
        avatar = str(data.get("avatar") or "")
        if avatar and len(avatar) > MAX_AVATAR:
            avatar = ""

        if not name or len(name) < 3:
            await self.send(ws, {"type": "error", "message": "Username must be at least 3 characters."})
            return None
        if len(name) > MAX_USERNAME:
            await self.send(ws, {"type": "error", "message": f"Username must be {MAX_USERNAME} characters or fewer."})
            return None
        if any(ch in name for ch in "\n\r\t"):
            await self.send(ws, {"type": "error", "message": "Username cannot contain whitespace control characters."})
            return None

        online = self.find_online(name)
        if online:
            await self.send(ws, {"type": "error", "message": f"{online[0]} is already online."})
            return None

        name, saved_token, error = self.store.claim(name, token, avatar or None)
        if error:
            await self.send(ws, {"type": "error", "message": error})
            return None

        self.sockets[ws] = name
        self.by_name[name] = ws
        await self.send(ws, {
            "type": "welcome",
            "username": name,
            "token": saved_token,
            "root": is_root(name),
            "rules": RULES_TEXT,
            "roles": list(self.store.data["roles"]),
            "users": self.roster(),
            "voice": {room: sorted(members) for room, members in self.voice.items()},
            "online": self.online_names(),
        })
        await self.broadcast(
            {"type": "system", "channel": "general", "text": f"{name} joined the room.", "ts": now_ts()},
            exclude=ws,
        )
        await self.push_state()
        return name

    async def _chat(self, username: str, data: dict[str, Any]) -> None:
        channel = str(data.get("channel") or "general").lower()
        text = str(data.get("text") or "").strip()
        if channel == "rules":
            return
        if channel not in TEXT_CHANNELS or not text:
            return
        if len(text) > MAX_MESSAGE:
            return
        await self.broadcast({
            "type": "chat",
            "channel": channel,
            "from": username,
            "text": text,
            "ts": now_ts(),
            "roles": self._roles_of(username),
        })

    def _roles_of(self, username: str) -> list[str]:
        found = self.store.find_user(username)
        if not found:
            return []
        return list(found[1].get("roles") or [])

    async def _dm(self, ws: web.WebSocketResponse, username: str, data: dict[str, Any]) -> None:
        target = str(data.get("to") or "").strip()
        text = str(data.get("text") or "").strip()
        if not target or not text:
            return
        if target.lower() == username.lower():
            await self.send(ws, {"type": "error", "message": "You cannot DM yourself."})
            return
        found = self.find_online(target)
        if found is None:
            await self.send(ws, {"type": "error", "message": f"{target} is not online."})
            return
        target, dest = found
        packet = {
            "type": "dm",
            "from": username,
            "to": target,
            "text": text,
            "ts": now_ts(),
            "roles": self._roles_of(username),
        }
        await self.send(dest, packet)
        await self.send(ws, packet)

    async def _profile(self, username: str, data: dict[str, Any]) -> None:
        avatar = str(data.get("avatar") or "")
        if len(avatar) > MAX_AVATAR:
            return
        found = self.store.find_user(username)
        if not found:
            return
        found[1]["avatar"] = avatar
        self.store.save()
        await self.push_state()

    async def _voice_join(self, ws: web.WebSocketResponse, username: str, data: dict[str, Any]) -> None:
        room = str(data.get("room") or "").lower()
        if room not in self.voice:
            await self.send(ws, {"type": "error", "message": "Unknown voice room."})
            return
        await self._voice_leave(username, push=False)
        if len(self.voice[room]) >= VOICE_CAP:
            await self.send(ws, {"type": "error", "message": f"{room} is full (max {VOICE_CAP})."})
            await self.push_state()
            return
        self.voice[room].add(username)
        await self.push_state()

    async def _voice_leave(self, username: str, push: bool = True) -> None:
        changed = False
        for members in self.voice.values():
            if username in members:
                members.discard(username)
                changed = True
        if changed and push:
            await self.push_state()

    async def _voice_frame(self, username: str, payload: bytes) -> None:
        room = None
        for name, members in self.voice.items():
            if username in members:
                room = name
                break
        if room is None or len(payload) < 2:
            return
        packet = bytes([VOICE_ROOMS.index(room)]) + payload
        for member in list(self.voice[room]):
            if member == username:
                continue
            dest = self.by_name.get(member)
            if dest is not None:
                await self.send_bin(dest, packet)

    async def _root(self, ws: web.WebSocketResponse, username: str, data: dict[str, Any]) -> None:
        if not is_root(username):
            await self.send(ws, {"type": "error", "message": "Only Root can do that."})
            return
        action = str(data.get("action") or "").strip().lower()
        if action == "add_role":
            role = str(data.get("role") or "").strip()
            if len(role) < 2 or len(role) > 16 or not role.replace(" ", "").isalnum():
                await self.send(ws, {"type": "error", "message": "Role names must be 2–16 letters or numbers."})
                return
            if role.lower() in {"root", "admin"}:
                await self.send(ws, {"type": "error", "message": "That role name is reserved."})
                return
            existing = {r.lower() for r in self.store.data["roles"]}
            if role.lower() in existing:
                await self.send(ws, {"type": "error", "message": "That role already exists."})
                return
            self.store.data["roles"].append(role)
            self.store.save()
            await self.push_state()
        elif action == "remove_role":
            role = str(data.get("role") or "").strip()
            kept = [r for r in self.store.data["roles"] if r.lower() != role.lower()]
            if len(kept) == len(self.store.data["roles"]):
                await self.send(ws, {"type": "error", "message": "Role not found."})
                return
            self.store.data["roles"] = kept
            for record in self.store.data["users"].values():
                record["roles"] = [r for r in record.get("roles") or [] if r.lower() != role.lower()]
            self.store.save()
            await self.push_state()
        elif action in {"grant", "revoke"}:
            target = str(data.get("user") or "").strip()
            role = str(data.get("role") or "").strip()
            found = self.store.find_user(target)
            if not found:
                await self.send(ws, {"type": "error", "message": "User is not registered."})
                return
            if not any(r.lower() == role.lower() for r in self.store.data["roles"]):
                await self.send(ws, {"type": "error", "message": "Unknown role."})
                return
            roles = list(found[1].get("roles") or [])
            if action == "grant":
                if not any(r.lower() == role.lower() for r in roles):
                    canonical = next(r for r in self.store.data["roles"] if r.lower() == role.lower())
                    roles.append(canonical)
            else:
                roles = [r for r in roles if r.lower() != role.lower()]
            found[1]["roles"] = roles
            self.store.save()
            await self.push_state()
        elif action == "kick":
            target = str(data.get("user") or "").strip()
            online = self.find_online(target)
            if not online:
                await self.send(ws, {"type": "error", "message": f"{target} is not online."})
                return
            target, dest = online
            if is_root(target):
                await self.send(ws, {"type": "error", "message": "Root cannot be kicked."})
                return
            self.kicked.add(target)
            await self.send(dest, {"type": "kicked", "message": f"You were kicked by {username}.", "ts": now_ts()})
            await dest.close()
        else:
            await self.send(ws, {"type": "error", "message": "Unknown Root action."})

    async def _disconnect(self, ws: web.WebSocketResponse, username: str | None) -> None:
        self.sockets.pop(ws, None)
        if username and self.by_name.get(username) is ws:
            self.by_name.pop(username, None)
            await self._voice_leave(username, push=False)
            if username in self.kicked:
                self.kicked.discard(username)
                notice = f"{username} was kicked from the room."
            else:
                notice = f"{username} left the room."
            await self.broadcast({"type": "system", "channel": "general", "text": notice, "ts": now_ts()})
            await self.push_state()


async def health(_request: web.Request) -> web.Response:
    return web.Response(text="Nightwire OK")


def build_app() -> web.Application:
    chat = ChatServer()
    app = web.Application()
    app["chat"] = chat
    app.router.add_get("/", health)
    app.router.add_get("/ws", chat.handle_ws)
    app.router.add_get("/health", health)
    return app


def main() -> None:
    parser = argparse.ArgumentParser(description="Nightwire chat server")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=5555)
    args = parser.parse_args()
    print(f"Chat server listening on http://{args.host}:{args.port}")
    print("WebSocket path: /ws")
    print("Root username:", ROOT_NAME)
    web.run_app(build_app(), host=args.host, port=args.port, print=None)


if __name__ == "__main__":
    main()
