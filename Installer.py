import sys, os, requests
from PyQt6.QtWidgets import QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QProgressBar, QCheckBox, QLineEdit, QFileDialog, QMessageBox
from PyQt6.QtCore import Qt, QThread, pyqtSignal, QPoint
from pyshortcuts import make_shortcut

# Fixed API configuration path
API_URL = "https://api.github.com/repos/actincide17/chatroom-updatinggg/contents/Installer?ref=main"

class DownloadWorker(QThread):
    progress_signal = pyqtSignal(int)
    status_signal = pyqtSignal(str)
    finished_signal = pyqtSignal(bool, str)

    def __init__(self, dest_path, create_shortcut):
        super().__init__()
        self.dest_path, self.create_shortcut = dest_path, create_shortcut

    def run(self):
        try:
            self.status_signal.emit("Fetching file list...")
            # Custom headers prevent GitHub API block issues
            headers = {"User-Agent": "Mozilla/5.0"}
            res = requests.get(API_URL, headers=headers)
            res.raise_for_status()
            items = res.json()
            
            files = [item for item in items if item['type'] == 'file']
            if not files:
                self.finished_signal.emit(False, "No files found in the folder.")
                return

            os.makedirs(self.dest_path, exist_ok=True)
            total_files = len(files)
            main_executable = None

            for i, file_info in enumerate(files):
                filename = file_info['name']
                download_url = file_info['download_url']
                
                if filename.endswith(".exe") or filename == "Secret.txt" or main_executable is None:
                    main_executable = os.path.join(self.dest_path, filename)
                
                self.status_signal.emit(f"Downloading ({i+1}/{total_files}): {filename}")
                
                f_res = requests.get(download_url, stream=True, headers=headers)
                f_res.raise_for_status()
                
                file_path = os.path.join(self.dest_path, filename)
                with open(file_path, 'wb') as f:
                    for chunk in f_res.iter_content(4096):
                        if chunk: f.write(chunk)
                
                self.progress_signal.emit(int(((i + 1) / total_files) * 100))

            if self.create_shortcut and main_executable:
                self.status_signal.emit("Creating desktop shortcut...")
                make_shortcut(main_executable, name="Chat Room")
                
            self.finished_signal.emit(True, self.dest_path)
        except Exception as e:
            self.finished_signal.emit(False, str(e))

class TitleBar(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.parent = parent
        self._drag_pos = QPoint()
        self.setStyleSheet("background:#1e1e24; border-top-left-radius:12px; border-top-right-radius:12px;")
        
        t_lay = QHBoxLayout(self)
        t_lay.setContentsMargins(15, 5, 5, 5)
        
        lbl = QLabel("Chat Room Installer")
        lbl.setStyleSheet("color:white; font-weight:bold; font-size:11px;")
        
        self.close_btn = QPushButton("✕")
        self.close_btn.setFixedSize(30, 30)
        self.close_btn.setStyleSheet("background:transparent; color:#aaa; border:none; font-size:13px; font-weight:bold; border-top-right-radius:12px;")
        self.close_btn.clicked.connect(self.parent.close)
        
        t_lay.addWidget(lbl)
        t_lay.addStretch()
        t_lay.addWidget(self.close_btn)

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = e.globalPosition().toPoint() - self.parent.pos()

    def mouseMoveEvent(self, e):
        if e.buttons() == Qt.MouseButton.LeftButton:
            self.parent.move(e.globalPosition().toPoint() - self._drag_pos)

class InstallerWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(420, 260)
        
        cw = QWidget()
        cw.setObjectName("Container")
        cw.setStyleSheet("QWidget#Container { background:#f8f9fa; border-radius:12px; border:1px solid #cbd5e0; }")
        self.setCentralWidget(cw)
        
        main_lay = QVBoxLayout(cw)
        main_lay.setContentsMargins(0, 0, 0, 0)
        main_lay.setSpacing(0)
        
        self.t_bar = TitleBar(self)
        main_lay.addWidget(self.t_bar)
        
        body = QWidget()
        body.setStyleSheet("QLabel, QCheckBox { color: black; }") 
        b_lay = QVBoxLayout(body)
        b_lay.setContentsMargins(20, 15, 20, 20)
        b_lay.setSpacing(12)
        
        self.status = QLabel("Ready to install")
        self.status.setStyleSheet("font-size:15px; font-weight:bold; color:black;")
        b_lay.addWidget(self.status)
        
        p_lay = QHBoxLayout()
        def_dir = os.path.join(os.path.expanduser("~"), "AppData", "Local", "ChatRoom") if sys.platform == "win32" else os.path.join(os.path.expanduser("~"), "ChatRoom")
        self.path_in = QLineEdit(def_dir)
        self.path_in.setStyleSheet("background:white; border:1px solid #cbd5e0; padding:5px; border-radius:4px; color:black;")
        self.browse_btn = QPushButton("Browse...")
        self.browse_btn.clicked.connect(self.browse)
        p_lay.addWidget(self.path_in)
        p_lay.addWidget(self.browse_btn)
        b_lay.addLayout(p_lay)
        
        self.chk = QCheckBox("Create Desktop Shortcut")
        self.chk.setChecked(True)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setVisible(False)
        self.bar.setStyleSheet("QProgressBar{border:1px solid #cbd5e0; border-radius:8px; text-align:center; height:16px; color:black; font-weight:bold;} QProgressBar::chunk{background:#48bb78; border-radius:7px;}")
        b_lay.addWidget(self.chk)
        b_lay.addWidget(self.bar)
        b_lay.addStretch()
        
        btn_lay = QHBoxLayout()
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.clicked.connect(self.close)
        self.inst_btn = QPushButton("Install")
        self.inst_btn.setStyleSheet("background:#3182ce; color:white; font-weight:bold;")
        self.inst_btn.clicked.connect(self.install)
        btn_lay.addWidget(self.cancel_btn)
        btn_lay.addWidget(self.inst_btn)
        b_lay.addLayout(btn_lay)
        
        main_lay.addWidget(body)

        self.setStyleSheet("QPushButton{padding:5px 12px; border-radius:4px; border:1px solid #cbd5e0; background:#edf2f7; color:black;} QPushButton:hover{background:#e2e8f0;} QPushButton#CloseButton:hover{background:#e81123; color:white;}")
        self.t_bar.close_btn.setObjectName("CloseButton")

    def browse(self):
        f = QFileDialog.getExistingDirectory(self, "Select Folder")
        if f: self.path_in.setText(f)

    def install(self):
        self.path_in.setEnabled(False)
        self.browse_btn.setEnabled(False)
        self.chk.setEnabled(False)
        self.inst_btn.setEnabled(False)
        self.t_bar.close_btn.setEnabled(False)
        self.bar.setValue(0)
        self.bar.setVisible(True)
        
        self.worker = DownloadWorker(self.path_in.text().strip(), self.chk.isChecked())
        self.worker.progress_signal.connect(self.bar.setValue)
        self.worker.status_signal.connect(self.status.setText)
        self.worker.finished_signal.connect(self.done)
        self.worker.start()

    def done(self, success, msg):
        self.t_bar.close_btn.setEnabled(True)
        if success:
            self.status.setText("Success!")
            QMessageBox.information(self, "Done", "Installation completed.")
            self.inst_btn.setText("Finish")
            self.inst_btn.setEnabled(True)
            self.inst_btn.clicked.disconnect()
            self.inst_btn.clicked.connect(self.close)
        else:
            self.status.setText("Failed")
            QMessageBox.critical(self, "Error", f"Failed: {msg}")
            self.path_in.setEnabled(True)
            self.browse_btn.setEnabled(True)
            self.chk.setEnabled(True)
            self.inst_btn.setEnabled(True)
            self.bar.setVisible(False)

if __name__ == "__main__":
    app = QApplication(sys.argv)
    w = InstallerWindow()
    w.show()
    sys.exit(app.exec())
