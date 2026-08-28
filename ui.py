import base64
import json
import sys
from datetime import datetime
from pathlib import Path

from better_profanity import profanity
from PyQt6.QtCore import (
    Qt,
    QByteArray,
    QBuffer,
    QIODevice,
    QPoint,
    QPropertyAnimation,
    QEasingCurve,
    QSize,
    QTimer,
    QUrl,
    pyqtSignal,
    QObject,
)
from PyQt6.QtGui import QFont, QIcon, QPixmap, QTextCursor
from PyQt6.QtWebSockets import QWebSocket
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from updater import UpdateWorker
from voice import VoiceEngine

CHAT_DIR = Path(__file__).resolve().parent
ASSETS = CHAT_DIR / "Assets"
PROFILE_PATH = CHAT_DIR / "profile.json"
SERVER_URLS = [
    "wss://fgq1qw1h-5555.aue.devtunnels.ms/ws",
    "ws://127.0.0.1:5555/ws",
]
VOICE_ROOMS = (
    ("lounge", "Lounge"),
    ("stage", "Stage"),
)
DEFAULT_RULES = (
    "Nightwire rules\n"
    "1. Be respectful.\n"
    "2. No spam.\n"
    "3. Usernames are permanent.\n"
    "4. Keep DMs civil.\n"
    "5. Voice rooms hold up to 5 people.\n"
    "6. Only Root manages custom roles."
)


def format_clock(ts: int | None) -> str:
    if not ts:
        return datetime.now().strftime("%H:%M")
    return datetime.fromtimestamp(ts).strftime("%H:%M")


def html_escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def asset_pixmap(name: str, size: int) -> QPixmap:
    source = QPixmap(str(ASSETS / name))
    if source.isNull():
        return QPixmap()
    return source.scaled(
        size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
    )


def asset_icon(name: str, size: int = 22) -> QIcon:
    pixmap = asset_pixmap(name, size)
    return QIcon(pixmap) if not pixmap.isNull() else QIcon()


def load_profile() -> dict:
    if PROFILE_PATH.exists():
        try:
            data = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            pass
    return {}


def save_profile(data: dict) -> None:
    PROFILE_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")


def encode_avatar_file(path: str) -> str:
    pixmap = QPixmap(path)
    if pixmap.isNull():
        return ""
    pixmap = pixmap.scaled(96, 96, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
    x = max(0, (pixmap.width() - 96) // 2)
    y = max(0, (pixmap.height() - 96) // 2)
    pixmap = pixmap.copy(x, y, min(96, pixmap.width()), min(96, pixmap.height()))
    blob = QByteArray()
    buffer = QBuffer(blob)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    pixmap.save(buffer, "PNG")
    raw = bytes(blob)
    if len(raw) > 60_000:
        return ""
    return "data:image/png;base64," + base64.b64encode(raw).decode("ascii")


def pixmap_from_avatar(avatar: str, size: int) -> QPixmap:
    if not avatar:
        return asset_pixmap("python_icon.png", size)
    if avatar.startswith("asset:"):
        return asset_pixmap(avatar.split(":", 1)[1], size)
    if avatar.startswith("data:image") and "," in avatar:
        raw = base64.b64decode(avatar.split(",", 1)[1])
        pixmap = QPixmap()
        pixmap.loadFromData(raw)
        if pixmap.isNull():
            return asset_pixmap("python_icon.png", size)
        return pixmap.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    return asset_pixmap("python_icon.png", size)


class ChatClient(QObject):
    packet = pyqtSignal(dict)
    binary = pyqtSignal(bytes)
    status = pyqtSignal(str)
    connected = pyqtSignal()
    disconnected = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.ws = QWebSocket()
        self._urls = list(SERVER_URLS)
        self._index = 0
        self._joining = False
        self._opened = False
        self.ws.connected.connect(self._on_connected)
        self.ws.disconnected.connect(self._on_disconnected)
        self.ws.textMessageReceived.connect(self._on_text)
        self.ws.binaryMessageReceived.connect(self._on_binary)
        self.ws.errorOccurred.connect(self._on_error)
        self.ws.sslErrors.connect(lambda _errors: self.ws.ignoreSslErrors())

    def is_open(self) -> bool:
        return self.ws.state() == self.ws.state().ConnectedState if False else self._opened

    def connected_state(self) -> bool:
        from PyQt6.QtNetwork import QAbstractSocket
        return self.ws.state() == QAbstractSocket.SocketState.ConnectedState

    def connect_to_server(self) -> None:
        self._joining = True
        self._opened = False
        self._index = 0
        self.status.emit("Joining room…")
        self._open_current()

    def _open_current(self) -> None:
        if self._index >= len(self._urls):
            self._joining = False
            self.status.emit("Could not reach the room")
            self.disconnected.emit()
            return
        url = self._urls[self._index]
        self.ws.close()
        self.ws.open(QUrl(url))

    def close(self) -> None:
        self._joining = False
        self.ws.close()

    def send(self, payload: dict) -> None:
        if not self.connected_state():
            return
        self.ws.sendTextMessage(json.dumps(payload, ensure_ascii=False))

    def send_binary(self, data: bytes) -> None:
        if not self.connected_state() or not data:
            return
        self.ws.sendBinaryMessage(QByteArray(data))

    def _on_connected(self) -> None:
        self._opened = True
        self._joining = False
        self.status.emit("Online")
        self.connected.emit()

    def _on_disconnected(self) -> None:
        self._opened = False
        if self._joining:
            self._index += 1
            QTimer.singleShot(250, self._open_current)
            return
        self.status.emit("Offline")
        self.disconnected.emit()

    def _on_error(self, _error) -> None:
        if self._joining and not self._opened:
            return
        self.status.emit(self.ws.errorString() or "Could not reach the room")

    def _on_text(self, text: str) -> None:
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return
        if isinstance(data, dict):
            self.packet.emit(data)

    def _on_binary(self, data: QByteArray) -> None:
        self.binary.emit(bytes(data))


class MinimalDarkGUI(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.resize(1040, 680)
        python_icon = asset_icon("python_icon.png", 32)
        if not python_icon.isNull():
            self.setWindowIcon(python_icon)

        self.profile = load_profile()
        self.drag_position = QPoint()
        self._dragging = False
        self.username = str(self.profile.get("username") or "")
        self.token = str(self.profile.get("token") or "")
        self.avatar = str(self.profile.get("avatar") or "")
        self.is_root = False
        self.rules_text = DEFAULT_RULES
        self.roles: list[str] = ["Vip"]
        self.roster: list[dict] = []
        self.voice_state: dict[str, list[str]] = {"lounge": [], "stage": []}
        self.active_thread = "general"
        self.threads: dict[str, list[dict]] = {"general": [], "help": [], "rules": []}
        self.unread: set[str] = set()
        self.pending_join = False
        self.current_voice = ""
        self.update_worker: UpdateWorker | None = None

        self.net = ChatClient(self)
        self.net.packet.connect(self.on_packet)
        self.net.binary.connect(self.on_voice_bytes)
        self.net.status.connect(self.on_net_status)
        self.net.connected.connect(self.on_socket_connected)
        self.net.disconnected.connect(self.on_socket_disconnected)

        self.voice = VoiceEngine(self)
        self.voice.frame_ready.connect(self.net.send_binary)

        central_widget = QWidget(self)
        central_widget.setObjectName("CentralWidget")
        self.setCentralWidget(central_widget)
        main_layout = QVBoxLayout(central_widget)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)
        main_layout.addWidget(self.build_title_bar())

        self.view_stack = QStackedWidget()
        main_layout.addWidget(self.view_stack)
        self.create_username_prompt_view()
        self.create_main_content_view()
        self.create_settings_view()
        self.create_root_dashboard()
        self.apply_theme()

        if self.username and self.token:
            self.username_input.setText(self.username)
            self.username_input.setReadOnly(True)
            QTimer.singleShot(400, self.validate_and_proceed)

    def build_title_bar(self) -> QWidget:
        title_bar = QWidget()
        title_bar.setObjectName("TitleBar")
        title_bar.setFixedHeight(44)
        layout = QHBoxLayout(title_bar)
        layout.setContentsMargins(16, 0, 0, 0)
        layout.setSpacing(8)

        brand = QLabel()
        brand.setPixmap(asset_pixmap("python_icon.png", 22))
        brand.setFixedSize(22, 22)
        layout.addWidget(brand)

        self.title_label = QLabel("Nightwire")
        self.title_label.setObjectName("TitleLabel")
        layout.addWidget(self.title_label)
        layout.addStretch()

        self.status_chip = QLabel("Offline")
        self.status_chip.setObjectName("StatusChip")
        layout.addWidget(self.status_chip)

        self.root_btn = QPushButton("Dashboard")
        self.root_btn.setObjectName("GhostButton")
        self.root_btn.setFixedHeight(28)
        self.root_btn.hide()
        self.root_btn.clicked.connect(lambda: self.view_stack.setCurrentWidget(self.root_page))
        layout.addWidget(self.root_btn)

        self.settings_btn = QPushButton("Settings")
        self.settings_btn.setObjectName("GhostButton")
        self.settings_btn.setFixedHeight(28)
        self.settings_btn.clicked.connect(lambda: self.view_stack.setCurrentWidget(self.settings_page))
        layout.addWidget(self.settings_btn)

        self.btn_minimize = QPushButton("—")
        self.btn_minimize.setObjectName("MinButton")
        self.btn_minimize.setFixedSize(46, 44)
        self.btn_minimize.clicked.connect(self.animate_minimize)
        layout.addWidget(self.btn_minimize)

        self.btn_exit = QPushButton("✕")
        self.btn_exit.setObjectName("ExitButton")
        self.btn_exit.setFixedSize(46, 44)
        self.btn_exit.clicked.connect(self.animate_exit)
        layout.addWidget(self.btn_exit)
        return title_bar

    def apply_theme(self) -> None:
        self.setStyleSheet("""
            #CentralWidget { background-color: #101014; border-radius: 14px; border: 1px solid #2A2A32; }
            #TitleBar { background-color: #16161C; border-top-left-radius: 14px; border-top-right-radius: 14px; border-bottom: 1px solid #25252D; }
            #TitleLabel { color: #C8C8D0; font-family: 'Segoe UI'; font-size: 13px; font-weight: 600; }
            #StatusChip { color: #9AA0B4; background-color: #1E1E26; border: 1px solid #2E2E38; border-radius: 10px; padding: 4px 10px; font-size: 11px; }
            QPushButton { border: none; background: transparent; color: #888896; font-size: 13px; }
            #MinButton:hover { background-color: #24242C; color: #FFFFFF; }
            #ExitButton:hover { background-color: #E81123; color: #FFFFFF; border-top-right-radius: 13px; }
            QLineEdit, QComboBox { background-color: #1A1A22; color: #F2F2F6; border: 1px solid #32323C; border-radius: 8px; padding: 8px 10px; font-family: 'Segoe UI'; font-size: 13px; }
            QLineEdit:focus, QComboBox:focus { border: 1px solid #6C8CFF; }
            QComboBox QAbstractItemView { background: #1A1A22; color: #F2F2F6; selection-background-color: #2A3558; }
            #SubmitButton, #SendButton, #PrimaryButton { background-color: #6C8CFF; color: #FFFFFF; border-radius: 8px; font-family: 'Segoe UI'; font-size: 13px; font-weight: 700; }
            #SubmitButton:hover, #SendButton:hover, #PrimaryButton:hover { background-color: #5878F0; }
            #SubmitButton:disabled { background-color: #2E3350; color: #8A8A96; }
            #GhostButton { background-color: #1E1E26; color: #D0D0DA; border: 1px solid #32323C; border-radius: 8px; padding: 4px 10px; font-size: 12px; }
            #GhostButton:hover { background-color: #2A2A34; color: #FFFFFF; }
            #TabButton { background-color: transparent; color: #8A8A98; padding: 8px 16px; border-bottom: 2px solid transparent; font-weight: 600; }
            #TabButton:checked { color: #F4F4F8; border-bottom: 2px solid #6C8CFF; }
            #Sidebar { background-color: #141418; border-right: 1px solid #25252D; }
            #SidebarTitle { color: #EDEDF2; font-size: 15px; font-weight: 700; }
            #SidebarHint { color: #7A7A88; font-size: 11px; }
            QListWidget { background: transparent; border: none; color: #D8D8E0; font-family: 'Segoe UI'; font-size: 13px; outline: none; }
            QListWidget::item { padding: 8px 10px; margin: 2px 8px; border-radius: 8px; }
            QListWidget::item:selected { background-color: #24283A; color: #FFFFFF; }
            QListWidget::item:hover { background-color: #1C1C24; }
            #ChatHeader { background-color: #121216; border-bottom: 1px solid #25252D; }
            #ChatTitle { color: #F4F4F8; font-size: 16px; font-weight: 700; }
            #ChatSubtitle { color: #8A8A98; font-size: 12px; }
            #Transcript { background-color: #101014; border: none; color: #E8E8EE; font-family: 'Segoe UI'; font-size: 13.5px; padding: 12px 18px; }
            #ComposerBar { background-color: #141418; border-top: 1px solid #25252D; }
            #MeLabel { color: #A8B4FF; font-size: 12px; }
            #VoiceCard { background-color: #16161C; border: 1px solid #2A2A32; border-radius: 12px; }
            #PageTitle { color: #F4F4F8; font-size: 22px; font-weight: 700; }
            QProgressBar { background: #1A1A22; border: 1px solid #32323C; border-radius: 6px; color: #EEE; text-align: center; }
            QProgressBar::chunk { background: #6C8CFF; border-radius: 6px; }
        """)

    def create_username_prompt_view(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.setContentsMargins(56, 20, 56, 36)

        logo = QLabel()
        logo.setPixmap(asset_pixmap("python_icon.png", 84))
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        logo.setFixedWidth(360)
        layout.addWidget(logo)

        hero = QLabel("Drop into the room")
        hero.setStyleSheet("color: #F4F4F8; font-family: 'Segoe UI'; font-size: 26px; font-weight: 700;")
        layout.addWidget(hero)
        sub = QLabel("Your username is saved forever once you join.")
        sub.setStyleSheet("color: #8A8A98; font-family: 'Segoe UI'; font-size: 13px; margin-bottom: 18px;")
        layout.addWidget(sub)

        prompt_lbl = QLabel("Username")
        prompt_lbl.setStyleSheet("color: #C8C8D0; font-family: 'Segoe UI'; font-size: 12px; font-weight: 600;")
        layout.addWidget(prompt_lbl)
        self.username_input = QLineEdit()
        self.username_input.setPlaceholderText("At least 3 characters…")
        self.username_input.setFixedWidth(360)
        self.username_input.returnPressed.connect(self.validate_and_proceed)
        layout.addWidget(self.username_input)

        self.error_lbl = QLabel("")
        self.error_lbl.setStyleSheet("color: #FF5C7A; font-family: 'Segoe UI'; font-size: 12px; margin-top: 8px;")
        self.error_lbl.setFixedWidth(360)
        self.error_lbl.setWordWrap(True)
        layout.addWidget(self.error_lbl)

        self.submit_btn = QPushButton("Enter the room")
        self.submit_btn.setObjectName("SubmitButton")
        self.submit_btn.setFixedSize(360, 44)
        self.submit_btn.clicked.connect(self.validate_and_proceed)
        layout.addWidget(self.submit_btn)
        self.view_stack.addWidget(page)

    def make_tab_button(self, text: str, tab_id: str) -> QPushButton:
        btn = QPushButton(text)
        btn.setObjectName("TabButton")
        btn.setCheckable(True)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.clicked.connect(lambda: self.set_main_tab(tab_id))
        return btn

    def create_main_content_view(self):
        self.main_content_page = QWidget()
        root = QHBoxLayout(self.main_content_page)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(248)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(14, 16, 8, 14)
        side.setSpacing(6)
        brand_row = QHBoxLayout()
        side_logo = QLabel()
        side_logo.setPixmap(asset_pixmap("python_icon.png", 28))
        side_logo.setFixedSize(28, 28)
        brand_row.addWidget(side_logo)
        side_title = QLabel("Nightwire")
        side_title.setObjectName("SidebarTitle")
        brand_row.addWidget(side_title)
        brand_row.addStretch()
        side.addLayout(brand_row)
        self.me_label = QLabel("Signed in as —")
        self.me_label.setObjectName("MeLabel")
        side.addWidget(self.me_label)
        hint = QLabel("Channels, rules, and DMs")
        hint.setObjectName("SidebarHint")
        side.addWidget(hint)
        self.conversation_list = QListWidget()
        self.conversation_list.setIconSize(QSize(22, 22))
        self.conversation_list.currentItemChanged.connect(self.on_conversation_changed)
        side.addWidget(self.conversation_list, 1)
        root.addWidget(sidebar)

        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)
        tab_row = QHBoxLayout()
        tab_row.setContentsMargins(12, 6, 12, 0)
        self.tab_general = self.make_tab_button("General", "general")
        self.tab_help = self.make_tab_button("Help", "help")
        self.tab_voice = self.make_tab_button("Voice Calls", "voice")
        self.tab_general.setChecked(True)
        tab_row.addWidget(self.tab_general)
        tab_row.addWidget(self.tab_help)
        tab_row.addWidget(self.tab_voice)
        tab_row.addStretch()
        right.addLayout(tab_row)

        self.main_stack = QStackedWidget()
        self.main_stack.addWidget(self.build_chat_pane())
        self.main_stack.addWidget(self.build_voice_pane())
        right.addWidget(self.main_stack, 1)
        root.addLayout(right, 1)
        self.view_stack.addWidget(self.main_content_page)
        self.refresh_sidebar()

    def build_chat_pane(self) -> QWidget:
        page = QWidget()
        chat_col = QVBoxLayout(page)
        chat_col.setContentsMargins(0, 0, 0, 0)
        chat_col.setSpacing(0)
        header = QWidget()
        header.setObjectName("ChatHeader")
        header.setFixedHeight(62)
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(16, 10, 20, 10)
        self.header_icon = QLabel()
        self.header_icon.setPixmap(asset_pixmap("room_icon.png", 32))
        self.header_icon.setFixedSize(32, 32)
        header_layout.addWidget(self.header_icon)
        header_text = QVBoxLayout()
        self.chat_title = QLabel("# general")
        self.chat_title.setObjectName("ChatTitle")
        self.chat_subtitle = QLabel("Everyone in the room can see these messages.")
        self.chat_subtitle.setObjectName("ChatSubtitle")
        header_text.addWidget(self.chat_title)
        header_text.addWidget(self.chat_subtitle)
        header_layout.addLayout(header_text, 1)
        chat_col.addWidget(header)

        self.transcript = QTextBrowser()
        self.transcript.setObjectName("Transcript")
        self.transcript.setOpenExternalLinks(False)
        font = QFont("Segoe UI", 10)
        self.transcript.setFont(font)
        chat_col.addWidget(self.transcript, 1)

        composer = QWidget()
        composer.setObjectName("ComposerBar")
        self.composer = composer
        row = QHBoxLayout(composer)
        row.setContentsMargins(16, 12, 16, 14)
        self.message_input = QLineEdit()
        self.message_input.setPlaceholderText("Message #general…")
        self.message_input.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.message_input.returnPressed.connect(self.send_current_message)
        row.addWidget(self.message_input)
        self.send_btn = QPushButton()
        self.send_btn.setObjectName("SendButton")
        self.send_btn.setIcon(asset_icon("send_icon.png", 20))
        self.send_btn.setIconSize(QSize(20, 20))
        self.send_btn.setFixedSize(44, 40)
        self.send_btn.clicked.connect(self.send_current_message)
        row.addWidget(self.send_btn)
        chat_col.addWidget(composer)
        return page

    def build_voice_pane(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 18, 24, 18)
        layout.setSpacing(16)
        title = QLabel("Voice Calls")
        title.setObjectName("PageTitle")
        layout.addWidget(title)
        sub = QLabel("Two rooms. Up to 5 people each. Your mic is sent to everyone else in the room.")
        sub.setObjectName("SidebarHint")
        layout.addWidget(sub)
        row = QHBoxLayout()
        row.setSpacing(16)
        self.voice_cards = {}
        for room_id, label in VOICE_ROOMS:
            card = QFrame()
            card.setObjectName("VoiceCard")
            v = QVBoxLayout(card)
            v.setContentsMargins(16, 16, 16, 16)
            head = QLabel(label)
            head.setObjectName("ChatTitle")
            cap = QLabel("0 / 5")
            cap.setObjectName("ChatSubtitle")
            members = QListWidget()
            members.setMinimumHeight(180)
            join_btn = QPushButton(f"Join {label}")
            join_btn.setObjectName("PrimaryButton")
            join_btn.setFixedHeight(40)
            join_btn.clicked.connect(lambda _=False, r=room_id: self.toggle_voice(r))
            v.addWidget(head)
            v.addWidget(cap)
            v.addWidget(members, 1)
            v.addWidget(join_btn)
            self.voice_cards[room_id] = {"cap": cap, "members": members, "button": join_btn, "label": label}
            row.addWidget(card)
        layout.addLayout(row, 1)
        return page

    def create_settings_view(self):
        self.settings_page = QWidget()
        layout = QVBoxLayout(self.settings_page)
        layout.setContentsMargins(28, 20, 28, 20)
        layout.setSpacing(10)
        top = QHBoxLayout()
        title = QLabel("Settings")
        title.setObjectName("PageTitle")
        top.addWidget(title)
        top.addStretch()
        back = QPushButton("Back")
        back.setObjectName("GhostButton")
        back.clicked.connect(self.back_from_overlay)
        top.addWidget(back)
        layout.addLayout(top)

        layout.addWidget(self.section_label("Profile picture"))
        pic_row = QHBoxLayout()
        self.settings_avatar = QLabel()
        self.settings_avatar.setFixedSize(84, 84)
        self.settings_avatar.setPixmap(pixmap_from_avatar(self.avatar, 84))
        pic_row.addWidget(self.settings_avatar)
        pickers = QVBoxLayout()
        presets = QHBoxLayout()
        for name in ("python_icon.png", "room_icon.png", "dm_icon.png", "send_icon.png"):
            btn = QPushButton()
            btn.setIcon(asset_icon(name, 36))
            btn.setIconSize(QSize(36, 36))
            btn.setFixedSize(48, 48)
            btn.setObjectName("GhostButton")
            btn.clicked.connect(lambda _=False, n=name: self.choose_preset_avatar(n))
            presets.addWidget(btn)
        presets.addStretch()
        pickers.addLayout(presets)
        browse = QPushButton("Choose image…")
        browse.setObjectName("GhostButton")
        browse.clicked.connect(self.browse_avatar)
        pickers.addWidget(browse)
        pic_row.addLayout(pickers, 1)
        layout.addLayout(pic_row)

        layout.addSpacing(8)
        layout.addWidget(self.section_label("Updating"))
        hint = QLabel("Checks GitHub /Updating and replaces local files when a newer SHA is listed.")
        hint.setObjectName("SidebarHint")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.update_status = QLabel("Idle")
        self.update_status.setObjectName("ChatSubtitle")
        layout.addWidget(self.update_status)
        self.update_bar = QProgressBar()
        self.update_bar.setValue(0)
        layout.addWidget(self.update_bar)
        check = QPushButton("Check for updates")
        check.setObjectName("PrimaryButton")
        check.setFixedSize(180, 40)
        check.clicked.connect(self.start_update)
        layout.addWidget(check)
        layout.addStretch()
        self.view_stack.addWidget(self.settings_page)

    def create_root_dashboard(self):
        self.root_page = QWidget()
        layout = QVBoxLayout(self.root_page)
        layout.setContentsMargins(28, 20, 28, 20)
        top = QHBoxLayout()
        title = QLabel("Root dashboard")
        title.setObjectName("PageTitle")
        top.addWidget(title)
        top.addStretch()
        back = QPushButton("Back")
        back.setObjectName("GhostButton")
        back.clicked.connect(self.back_from_overlay)
        top.addWidget(back)
        layout.addLayout(top)
        sub = QLabel("Create and remove custom roles, assign them, and see who is online.")
        sub.setObjectName("SidebarHint")
        layout.addWidget(sub)

        self.dash_roster = QListWidget()
        self.dash_roster.setMinimumHeight(180)
        layout.addWidget(self.dash_roster, 1)

        role_row = QHBoxLayout()
        self.role_name_input = QLineEdit()
        self.role_name_input.setPlaceholderText("New role, e.g. Vip")
        add_role = QPushButton("Add role")
        add_role.setObjectName("PrimaryButton")
        add_role.setFixedHeight(36)
        add_role.clicked.connect(self.root_add_role)
        role_row.addWidget(self.role_name_input, 1)
        role_row.addWidget(add_role)
        layout.addLayout(role_row)

        remove_row = QHBoxLayout()
        self.role_remove_combo = QComboBox()
        remove_btn = QPushButton("Remove role")
        remove_btn.setObjectName("GhostButton")
        remove_btn.clicked.connect(self.root_remove_role)
        remove_row.addWidget(self.role_remove_combo, 1)
        remove_row.addWidget(remove_btn)
        layout.addLayout(remove_row)

        grant_row = QHBoxLayout()
        self.grant_user = QComboBox()
        self.grant_role = QComboBox()
        grant_btn = QPushButton("Grant")
        grant_btn.setObjectName("PrimaryButton")
        grant_btn.clicked.connect(lambda: self.root_role_user("grant"))
        revoke_btn = QPushButton("Revoke")
        revoke_btn.setObjectName("GhostButton")
        revoke_btn.clicked.connect(lambda: self.root_role_user("revoke"))
        kick_btn = QPushButton("Kick")
        kick_btn.setObjectName("GhostButton")
        kick_btn.clicked.connect(self.root_kick)
        grant_row.addWidget(self.grant_user, 1)
        grant_row.addWidget(self.grant_role, 1)
        grant_row.addWidget(grant_btn)
        grant_row.addWidget(revoke_btn)
        grant_row.addWidget(kick_btn)
        layout.addLayout(grant_row)
        self.view_stack.addWidget(self.root_page)

    def section_label(self, text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setStyleSheet("color:#C8C8D0; font-weight:600; font-size:13px;")
        return lbl

    def back_from_overlay(self):
        if self.username and not self.pending_join:
            self.view_stack.setCurrentWidget(self.main_content_page)
        else:
            self.view_stack.setCurrentIndex(0)

    def set_main_tab(self, tab_id: str):
        self.tab_general.setChecked(tab_id == "general")
        self.tab_help.setChecked(tab_id == "help")
        self.tab_voice.setChecked(tab_id == "voice")
        if tab_id == "voice":
            self.main_stack.setCurrentIndex(1)
            return
        self.main_stack.setCurrentIndex(0)
        self.active_thread = tab_id
        self.unread.discard(tab_id)
        self.refresh_sidebar()
        self.apply_thread_header()
        self.render_thread()

    def set_joining(self, busy: bool) -> None:
        self.submit_btn.setEnabled(not busy)
        self.submit_btn.setText("Entering…" if busy else "Enter the room")

    def validate_and_proceed(self):
        raw_text = self.username_input.text().strip() or self.username
        if not raw_text:
            self.error_lbl.setText("Username cannot be empty.")
            return
        if len(raw_text) < 3:
            self.error_lbl.setText("Username must contain at least 3 characters.")
            return
        if not self.token and profanity.contains_profanity(raw_text):
            self.error_lbl.setText("Inappropriate text detected. Please choose another username.")
            return
        self.username = raw_text
        self.error_lbl.setText("")
        self.set_joining(True)
        self.pending_join = True
        self.net.connect_to_server()

    def on_socket_connected(self):
        self.net.send({
            "type": "join",
            "username": self.username,
            "token": self.token,
            "avatar": self.avatar,
        })

    def on_socket_disconnected(self):
        self.set_joining(False)
        if self.pending_join and self.view_stack.currentIndex() == 0:
            if not self.error_lbl.text():
                self.error_lbl.setText("Could not join. Start server.py or check the tunnel.")
            self.pending_join = False
        elif self.view_stack.currentWidget() is self.main_content_page:
            self.append_local("general", "system", "Lost the room connection.", None)
            self.render_thread()

    def on_net_status(self, text: str):
        self.status_chip.setText(text)

    def on_packet(self, data: dict):
        kind = data.get("type")
        if kind == "error":
            message = str(data.get("message") or "Server error")
            if self.pending_join:
                self.error_lbl.setText(message)
                self.set_joining(False)
                self.pending_join = False
                self.net.close()
            else:
                self.append_local(self.active_thread if self.active_thread != "voice" else "general", "system", message, data.get("ts"))
                self.render_thread()
            return
        if kind == "kicked":
            self.append_local("general", "system", str(data.get("message") or "You were kicked."), data.get("ts"))
            self.status_chip.setText("Kicked")
            return
        if kind == "welcome":
            self.username = str(data.get("username") or self.username)
            self.token = str(data.get("token") or self.token)
            self.is_root = bool(data.get("root"))
            self.rules_text = str(data.get("rules") or DEFAULT_RULES)
            self.roles = list(data.get("roles") or ["Vip"])
            self.roster = list(data.get("users") or [])
            self.voice_state = dict(data.get("voice") or {})
            self.pending_join = False
            self.profile.update({"username": self.username, "token": self.token, "avatar": self.avatar})
            save_profile(self.profile)
            self.title_label.setText(f"Nightwire — {self.username}")
            self.me_label.setText(f"Signed in as {self.username}")
            self.root_btn.setVisible(self.is_root)
            self.status_chip.setText("Online")
            self.view_stack.setCurrentWidget(self.main_content_page)
            self.threads["rules"] = [{"kind": "system", "text": self.rules_text, "ts": None, "author": "", "roles": []}]
            self.append_local("general", "system", "You joined the room.", data.get("ts"))
            self.refresh_sidebar()
            self.refresh_dashboard()
            self.refresh_voice_cards()
            self.render_thread()
            return
        if kind == "state":
            self.roster = list(data.get("users") or [])
            self.roles = list(data.get("roles") or self.roles)
            self.voice_state = dict(data.get("voice") or self.voice_state)
            self.refresh_sidebar()
            self.refresh_dashboard()
            self.refresh_voice_cards()
            return
        if kind == "system":
            channel = str(data.get("channel") or "general")
            self.append_local(channel, "system", str(data.get("text") or ""), data.get("ts"))
            if self.active_thread == channel:
                self.render_thread()
            else:
                self.unread.add(channel)
                self.refresh_sidebar()
            return
        if kind == "chat":
            channel = str(data.get("channel") or "general")
            self.append_local(channel, "chat", str(data.get("text") or ""), data.get("ts"), str(data.get("from") or ""), list(data.get("roles") or []))
            if self.active_thread == channel:
                self.render_thread()
            else:
                self.unread.add(channel)
                self.refresh_sidebar()
            return
        if kind == "dm":
            sender = str(data.get("from") or "")
            target = str(data.get("to") or "")
            other = target if sender == self.username else sender
            self.append_local(other, "dm", str(data.get("text") or ""), data.get("ts"), sender, list(data.get("roles") or []))
            if self.active_thread != other:
                self.unread.add(other)
            self.refresh_sidebar()
            if self.active_thread == other:
                self.render_thread()

    def on_voice_bytes(self, payload: bytes):
        if len(payload) < 2:
            return
        self.voice.play(payload[1:])

    def append_local(self, thread_id: str, kind: str, text: str, ts, author: str = "", roles: list | None = None) -> None:
        if thread_id not in self.threads:
            self.threads[thread_id] = []
        self.threads[thread_id].append({"kind": kind, "text": text, "ts": ts, "author": author, "roles": roles or []})

    def user_row(self, name: str) -> dict | None:
        for row in self.roster:
            if str(row.get("name") or "").lower() == name.lower():
                return row
        return None

    def refresh_sidebar(self) -> None:
        current = self.active_thread
        self.conversation_list.blockSignals(True)
        self.conversation_list.clear()

        def add_channel(key: str, label: str, icon: str):
            text = f"  {label}"
            if key in self.unread:
                text += "  •"
            item = QListWidgetItem(asset_icon(icon, 22), text)
            item.setData(Qt.ItemDataRole.UserRole, key)
            self.conversation_list.addItem(item)

        add_channel("general", "general", "room_icon.png")
        add_channel("help", "help", "room_icon.png")
        add_channel("rules", "rules", "room_icon.png")

        for row in self.roster:
            name = str(row.get("name") or "")
            if name.lower() == self.username.lower():
                continue
            roles = ", ".join(row.get("roles") or [])
            state = "online" if row.get("online") else "offline"
            label = f"  {name}"
            if roles:
                label += f"  · {roles}"
            label += f"  ({state})"
            if name in self.unread:
                label += "  •"
            item = QListWidgetItem(asset_icon("dm_icon.png", 22), label)
            item.setData(Qt.ItemDataRole.UserRole, name)
            self.conversation_list.addItem(item)

        for i in range(self.conversation_list.count()):
            item = self.conversation_list.item(i)
            if item.data(Qt.ItemDataRole.UserRole) == current:
                self.conversation_list.setCurrentItem(item)
                break
        self.conversation_list.blockSignals(False)

    def on_conversation_changed(self, current: QListWidgetItem | None, _previous=None):
        if current is None:
            return
        thread_id = current.data(Qt.ItemDataRole.UserRole)
        if thread_id in {"general", "help"}:
            self.set_main_tab(thread_id)
            return
        if thread_id == "voice":
            self.set_main_tab("voice")
            return
        self.tab_general.setChecked(False)
        self.tab_help.setChecked(False)
        self.tab_voice.setChecked(False)
        self.main_stack.setCurrentIndex(0)
        self.active_thread = thread_id
        self.unread.discard(thread_id)
        self.apply_thread_header()
        self.render_thread()

    def apply_thread_header(self):
        rules_mode = self.active_thread == "rules"
        self.composer.setVisible(not rules_mode)
        if self.active_thread == "general":
            self.header_icon.setPixmap(asset_pixmap("room_icon.png", 32))
            self.chat_title.setText("# general")
            self.chat_subtitle.setText("Main room chat.")
            self.message_input.setPlaceholderText("Message #general…")
        elif self.active_thread == "help":
            self.header_icon.setPixmap(asset_pixmap("room_icon.png", 32))
            self.chat_title.setText("# help")
            self.chat_subtitle.setText("Ask questions and get a hand.")
            self.message_input.setPlaceholderText("Message #help…")
        elif self.active_thread == "rules":
            self.header_icon.setPixmap(asset_pixmap("room_icon.png", 32))
            self.chat_title.setText("# rules")
            self.chat_subtitle.setText("Read-only channel.")
        else:
            self.header_icon.setPixmap(asset_pixmap("dm_icon.png", 32))
            row = self.user_row(self.active_thread)
            state = "online" if row and row.get("online") else "offline"
            roles = ", ".join((row or {}).get("roles") or []) or "no roles"
            self.chat_title.setText(f"@{self.active_thread}")
            self.chat_subtitle.setText(f"Private message · {state} · {roles}")
            self.message_input.setPlaceholderText(f"Message {self.active_thread} privately…")

    def render_thread(self) -> None:
        messages = self.threads.get(self.active_thread, [])
        chunks = ['<html><body style="background:#101014;">']
        for msg in messages:
            kind = msg["kind"]
            text = html_escape(msg["text"]).replace("\n", "<br>")
            clock = format_clock(msg.get("ts"))
            author = html_escape(msg.get("author") or "")
            if kind == "system":
                chunks.append(f'<p align="center" style="color:#9AA0B4;font-size:13px;margin:12px 0;">{text}</p>')
                continue
            is_self = author == html_escape(self.username)
            roles = ", ".join(msg.get("roles") or [])
            label = "You" if is_self else author
            if roles:
                label += f" · {html_escape(roles)}"
            align = "right" if is_self else "left"
            bubble = "#2A3558" if is_self else "#1C1C24"
            chunks.append(
                f'<table width="100%" cellspacing="0" cellpadding="0"><tr><td align="{align}">'
                f'<table cellspacing="0" cellpadding="8" style="background:{bubble};"><tr><td>'
                f'<span style="color:#A8B4FF;font-size:11px;font-weight:700;">{label}</span>'
                f'&nbsp;&nbsp;<span style="color:#6E6E7A;font-size:11px;">{clock}</span><br>'
                f'<span style="color:#EEEFF4;font-size:13px;">{text}</span>'
                f"</td></tr></table></td></tr></table><br>"
            )
        chunks.append("</body></html>")
        self.transcript.setHtml("".join(chunks))
        cursor = self.transcript.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        self.transcript.setTextCursor(cursor)

    def send_current_message(self):
        text = self.message_input.text().strip()
        if not text or self.active_thread == "rules":
            return
        if not self.net.connected_state():
            return
        if self.active_thread in {"general", "help"}:
            self.net.send({"type": "chat", "channel": self.active_thread, "text": text})
        else:
            row = self.user_row(self.active_thread)
            if row and not row.get("online"):
                self.append_local(self.active_thread, "system", f"{self.active_thread} is not online.", None)
                self.render_thread()
                return
            self.net.send({"type": "dm", "to": self.active_thread, "text": text})
        self.message_input.clear()

    def refresh_voice_cards(self):
        for room_id, widgets in self.voice_cards.items():
            members = list(self.voice_state.get(room_id) or [])
            widgets["cap"].setText(f"{len(members)} / 5")
            widgets["members"].clear()
            for name in members:
                widgets["members"].addItem(name)
            joined = self.username in members
            widgets["button"].setText("Leave" if joined else f"Join {widgets['label']}")

    def toggle_voice(self, room: str):
        if not self.net.connected_state():
            return
        if self.current_voice == room:
            self.net.send({"type": "voice_leave"})
            self.voice.stop()
            self.current_voice = ""
            return
        if not self.voice.start():
            self.append_local("general", "system", "Microphone or speakers are not available.", None)
            return
        self.current_voice = room
        self.net.send({"type": "voice_join", "room": room})

    def choose_preset_avatar(self, name: str):
        self.avatar = f"asset:{name}"
        self.settings_avatar.setPixmap(pixmap_from_avatar(self.avatar, 84))
        self.profile["avatar"] = self.avatar
        save_profile(self.profile)
        if self.net.connected_state():
            self.net.send({"type": "profile", "avatar": self.avatar})

    def browse_avatar(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose profile picture", "", "Images (*.png *.jpg *.jpeg *.webp)")
        if not path:
            return
        encoded = encode_avatar_file(path)
        if not encoded:
            self.update_status.setText("That image is too large or unreadable.")
            return
        self.avatar = encoded
        self.settings_avatar.setPixmap(pixmap_from_avatar(self.avatar, 84))
        self.profile["avatar"] = self.avatar
        save_profile(self.profile)
        if self.net.connected_state():
            self.net.send({"type": "profile", "avatar": self.avatar})

    def start_update(self):
        if self.update_worker and self.update_worker.isRunning():
            return
        self.update_bar.setValue(0)
        self.update_status.setText("Checking…")
        worker = UpdateWorker(CHAT_DIR, self)
        worker.progress.connect(self.update_bar.setValue)
        worker.status.connect(self.update_status.setText)
        worker.finished_ok.connect(self.update_status.setText)
        worker.finished_err.connect(lambda msg: self.update_status.setText(f"Update failed: {msg}"))
        self.update_worker = worker
        worker.start()

    def refresh_dashboard(self):
        self.dash_roster.clear()
        for row in self.roster:
            state = "online" if row.get("online") else "offline"
            roles = ", ".join(row.get("roles") or []) or "no roles"
            mark = "Root · " if row.get("root") else ""
            self.dash_roster.addItem(f"{mark}{row.get('name')}  —  {state}  —  {roles}")
        self.role_remove_combo.clear()
        self.grant_role.clear()
        for role in self.roles:
            self.role_remove_combo.addItem(role)
            self.grant_role.addItem(role)
        self.grant_user.clear()
        for row in self.roster:
            self.grant_user.addItem(str(row.get("name") or ""))

    def root_add_role(self):
        name = self.role_name_input.text().strip()
        if name:
            self.net.send({"type": "root", "action": "add_role", "role": name})
            self.role_name_input.clear()

    def root_remove_role(self):
        role = self.role_remove_combo.currentText().strip()
        if role:
            self.net.send({"type": "root", "action": "remove_role", "role": role})

    def root_role_user(self, action: str):
        self.net.send({
            "type": "root",
            "action": action,
            "user": self.grant_user.currentText().strip(),
            "role": self.grant_role.currentText().strip(),
        })

    def root_kick(self):
        user = self.grant_user.currentText().strip()
        if user:
            self.net.send({"type": "root", "action": "kick", "user": user})

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() <= 44:
            self._dragging = True
            self.drag_position = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
        else:
            self._dragging = False

    def mouseMoveEvent(self, event):
        if self._dragging and event.buttons() == Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self.drag_position)
            event.accept()

    def animate_exit(self):
        self.voice.stop()
        self.net.close()
        self.anim = QPropertyAnimation(self, b"windowOpacity")
        self.anim.setDuration(200)
        self.anim.setStartValue(1.0)
        self.anim.setEndValue(0.0)
        self.anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.anim.finished.connect(QApplication.instance().quit)
        self.anim.start()

    def animate_minimize(self):
        self.anim = QPropertyAnimation(self, b"windowOpacity")
        self.anim.setDuration(180)
        self.anim.setStartValue(1.0)
        self.anim.setEndValue(0.0)
        self.anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.anim.finished.connect(self.hide_and_minimize)
        self.anim.start()

    def hide_and_minimize(self):
        self.showMinimized()
        self.setWindowOpacity(1.0)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    gui = MinimalDarkGUI()
    gui.show()
    sys.exit(app.exec())
