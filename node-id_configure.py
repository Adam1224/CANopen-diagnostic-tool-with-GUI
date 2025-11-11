import sys
import can
import canopen
from datetime import datetime
from PyQt5.QtCore import QObject, QThread, QTimer, pyqtSignal
from PyQt5.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QTextEdit,
    QPushButton, QLabel, QLineEdit, QComboBox, QGroupBox
)

# ==================== CAN Worker ====================
class CanWorker(QObject):
    message_received = pyqtSignal(str)

    def __init__(self, bustype="gs_usb", channel="0", bitrate=250000):
        super().__init__()
        self.running = False
        self.bustype = bustype
        self.channel = channel
        self.bitrate = bitrate
        self.bus = None
        self.network = None
        self.notifier = None
        self.listener = None

    # ---------------- CAN Start ----------------
    def start_can(self):
        try:
            # Parse channel
            channel_for_bus = self.channel
            try:
                channel_for_bus = int(self.channel)
            except Exception:
                pass

            # Setup bus and network
            self.bus = can.interface.Bus(bustype=self.bustype, channel=channel_for_bus, bitrate=self.bitrate)
            self.network = canopen.Network()
            self.network.connect(bustype=self.bustype, channel=channel_for_bus, bitrate=self.bitrate)

            # BufferedReader listener + Notifier
            self.listener = can.BufferedReader()
            self.notifier = can.Notifier(self.bus, [self.listener])

            self.running = True
            self.message_received.emit(f"✅ Connected to CAN ({self.bustype}:{self.channel}) at {self.bitrate} bps")
        except Exception as e:
            self.message_received.emit(f"❌ CAN init error: {e}")

    # ---------------- CAN Stop ----------------
    def stop(self):
        self.running = False
        if self.notifier:
            try:
                self.notifier.stop()
            except Exception:
                pass
            self.notifier = None
        if self.network:
            try:
                self.network.disconnect()
            except Exception:
                pass
            self.network = None
        if self.bus:
            try:
                self.bus.shutdown()
            except Exception:
                pass
            self.bus = None
        self.message_received.emit("🛑 Stopped CAN worker.")

    # ---------------- LSS Configure ----------------
    def lss_configure_nodeid(self, vendor_id, product_code, revision, serial, new_node_id):
        try:
            lss = self.network.lss
            lss.send_switch_mode_global(lss.WAITING_STATE)
            ok = lss.send_switch_state_selective(vendor_id, product_code, revision, serial)
            if not ok:
                self.message_received.emit("⚠️ LSS target node not found.")
                return
            lss.configure_node_id(new_node_id)
            lss.store_configuration()
            self.message_received.emit(f"✅ LSS node reconfigured to Node-ID {new_node_id}")
        except Exception as e:
            self.message_received.emit(f"❌ LSS config error: {e}")


# ==================== GUI ====================
class CanMasterGUI(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("CANopen Master Monitor (LSS only)")
        self.resize(800, 500)

        main_layout = QVBoxLayout()
        self.setLayout(main_layout)

        # ---------------- Connection ----------------
        conn_layout = QHBoxLayout()
        self.bustype_box = QComboBox()
        self.bustype_box.addItems(["gs_usb"])
        self.channel_input = QLineEdit("0")
        self.bitrate_input = QLineEdit("250000")
        self.start_btn = QPushButton("Start CAN")
        self.stop_btn = QPushButton("Stop CAN")
        conn_layout.addWidget(QLabel("Interface:"))
        conn_layout.addWidget(self.bustype_box)
        conn_layout.addWidget(QLabel("Channel:"))
        conn_layout.addWidget(self.channel_input)
        conn_layout.addWidget(QLabel("Bitrate:"))
        conn_layout.addWidget(self.bitrate_input)
        conn_layout.addWidget(self.start_btn)
        conn_layout.addWidget(self.stop_btn)
        main_layout.addLayout(conn_layout)

        # ---------------- Log ----------------
        self.text_edit = QTextEdit()
        self.text_edit.setReadOnly(True)
        main_layout.addWidget(self.text_edit)

        # ---------------- LSS Configure ----------------
        self.lss_config_group = QGroupBox("Configure Node-ID")
        lss_config_layout = QHBoxLayout()
        self.lss_vid = QLineEdit("1"); self.lss_vid.setPlaceholderText("Vendor ID")
        self.lss_pid = QLineEdit("2"); self.lss_pid.setPlaceholderText("Product Code")
        self.lss_rev = QLineEdit("3"); self.lss_rev.setPlaceholderText("Revision")
        self.lss_sn = QLineEdit("4"); self.lss_sn.setPlaceholderText("Serial")
        self.lss_newid = QLineEdit("7"); self.lss_newid.setPlaceholderText("New Node-ID")
        self.lss_config_btn = QPushButton("⚙️ Configure Node-ID")
        lss_config_layout.addWidget(self.lss_vid)
        lss_config_layout.addWidget(self.lss_pid)
        lss_config_layout.addWidget(self.lss_rev)
        lss_config_layout.addWidget(self.lss_sn)
        lss_config_layout.addWidget(self.lss_newid)
        lss_config_layout.addWidget(self.lss_config_btn)
        self.lss_config_group.setLayout(lss_config_layout)
        main_layout.addWidget(self.lss_config_group)

        # ---------------- Worker ----------------
        self.worker_thread = QThread()
        self.worker = None

        # ---------------- Signals ----------------
        self.start_btn.clicked.connect(self.start_can)
        self.stop_btn.clicked.connect(self.stop_can)
        self.lss_config_btn.clicked.connect(self.lss_configure)

    # ---------------- Logging ----------------
    def append_log(self, text):
        timestamp = datetime.now().strftime("[%H:%M:%S]")
        self.text_edit.append(f"{timestamp} {text}")
        self.text_edit.ensureCursorVisible()

    # ---------------- CAN Start ----------------
    def start_can(self):
        bustype = self.bustype_box.currentText()
        channel = self.channel_input.text().strip()
        try:
            bitrate = int(self.bitrate_input.text().strip())
        except Exception:
            self.append_log("Invalid bitrate; using 250000")
            bitrate = 250000

        self.worker = CanWorker(bustype, channel, bitrate)
        self.worker.moveToThread(self.worker_thread)
        self.worker.message_received.connect(self.append_log)
        self.worker_thread.started.connect(self.worker.start_can)
        self.worker_thread.start()
        self.append_log("▶ Starting CAN worker...")

    # ---------------- CAN Stop ----------------
    def stop_can(self):
        if self.worker:
            self.worker.stop()
        try:
            self.worker_thread.quit()
            self.worker_thread.wait(timeout=2000)
        except Exception:
            pass
        self.append_log("⏹ CAN stopped.")

    # ---------------- LSS Configure ----------------
    def lss_configure(self):
        try:
            vid = int(self.lss_vid.text().strip(), 0)
            pid = int(self.lss_pid.text().strip(), 0)
            rev = int(self.lss_rev.text().strip(), 0)
            sn = int(self.lss_sn.text().strip(), 0)
            new_id = int(self.lss_newid.text().strip(), 0)
            if self.worker:
                self.worker.lss_configure_nodeid(vid, pid, rev, sn, new_id)
        except Exception as e:
            self.append_log(f"LSS config error: {e}")


# ==================== Main ====================
if __name__ == "__main__":
    app = QApplication(sys.argv)
    gui = CanMasterGUI()
    gui.show()
    sys.exit(app.exec_())
