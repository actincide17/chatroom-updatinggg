"""Local microphone capture and playback for voice rooms."""

from __future__ import annotations

from PyQt6.QtCore import QByteArray, QIODevice, QObject, QTimer, pyqtSignal
from PyQt6.QtMultimedia import QAudioFormat, QAudioSink, QAudioSource, QMediaDevices


def make_format() -> QAudioFormat:
    fmt = QAudioFormat()
    fmt.setSampleRate(16000)
    fmt.setChannelCount(1)
    fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
    return fmt


class VoiceEngine(QObject):
    frame_ready = pyqtSignal(bytes)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.format = make_format()
        self.source: QAudioSource | None = None
        self.sink: QAudioSink | None = None
        self.mic: QIODevice | None = None
        self.speaker: QIODevice | None = None
        self.timer = QTimer(self)
        self.timer.setInterval(40)
        self.timer.timeout.connect(self._pump)
        self.active = False

    def available(self) -> bool:
        ins = QMediaDevices.audioInputs()
        outs = QMediaDevices.audioOutputs()
        return bool(ins and outs)

    def start(self) -> bool:
        if self.active:
            return True
        if not self.available():
            return False
        inp = QMediaDevices.defaultAudioInput()
        out = QMediaDevices.defaultAudioOutput()
        self.source = QAudioSource(inp, self.format, self)
        self.sink = QAudioSink(out, self.format, self)
        self.mic = self.source.start()
        self.speaker = self.sink.start()
        self.active = True
        self.timer.start()
        return True

    def stop(self) -> None:
        self.timer.stop()
        self.active = False
        if self.source is not None:
            self.source.stop()
        if self.sink is not None:
            self.sink.stop()
        self.source = None
        self.sink = None
        self.mic = None
        self.speaker = None

    def play(self, pcm: bytes) -> None:
        if not self.active or self.speaker is None or not pcm:
            return
        self.speaker.write(QByteArray(pcm))

    def _pump(self) -> None:
        if not self.active or self.mic is None:
            return
        data = self.mic.readAll()
        if data:
            self.frame_ready.emit(bytes(data))
