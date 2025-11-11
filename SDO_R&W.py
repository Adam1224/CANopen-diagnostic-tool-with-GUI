import sys
import os
import time
import can
import struct
from datetime import datetime
from PyQt5.QtCore import QObject, QThread, QTimer, pyqtSignal, Qt
from PyQt5.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QTextEdit,
    QPushButton, QLabel, QLineEdit, QCheckBox, QScrollArea, QGroupBox,
    QMessageBox
)

# ==================== CAN Worker (gs_usb only) ====================
class CanWorker(QObject):
    message_received = pyqtSignal(str)

    def __init__(self, channel="0", bitrate=250000):
        super().__init__()
        self.channel = channel
        self.bitrate = bitrate
        self.bus = None
        self.listener = None
        self.notifier = None
        self.running = False

    def start_can(self):
        try:
            channel_for_bus = self.channel
            try:
                channel_for_bus = int(self.channel)
            except Exception:
                pass

            self.bus = can.interface.Bus(bustype="gs_usb", channel=channel_for_bus, bitrate=self.bitrate)
            self.listener = can.BufferedReader()
            self.notifier = can.Notifier(self.bus, [self.listener])
            self.running = True
            self._log(f"✅ Connected to CAN (gs_usb:{self.channel}) @ {self.bitrate} bps")
        except Exception as e:
            self._log(f"❌ CAN init error: {e}")

    def poll_can(self):
        if not self.running or not self.listener:
            return
        try:
            msg = self.listener.get_message(0.05)
            if msg:
                cobid = f"0x{msg.arbitration_id:X}"
                data_hex = msg.data.hex().upper()
                self._log(f"{datetime.now().strftime('%H:%M:%S.%f')[:-3]} | {cobid} | {data_hex}")
        except Exception as e:
            self._log(f"⚠️ CAN poll error: {e}")

    def stop(self):
        self.running = False
        if self.notifier:
            try:
                self.notifier.stop()
            except Exception:
                pass
            self.notifier = None
        if self.bus:
            try:
                self.bus.shutdown()
            except Exception:
                pass
            self.bus = None
        self._log("🛑 Stopped CAN worker.")

    def _log(self, text):
        self.message_received.emit(text)

    # ----------------- SDO Read (expedited) -----------------
    def sdo_read(self, node_id, index, subindex, timeout_s=1.0):
        if not self.bus:
            self._log("⚠️ Bus not connected for SDO read")
            return None
        try:
            tx_id = 0x600 + node_id
            rx_id = 0x580 + node_id
            req = bytes([0x40, index & 0xFF, (index >> 8) & 0xFF, subindex, 0, 0, 0, 0])
            self.bus.send(can.Message(arbitration_id=tx_id, data=req, is_extended_id=False))
            self._log(f"{datetime.now().strftime('%H:%M:%S.%f')[:-3]} | TX 0x{tx_id:X} | {req.hex().upper()}")

            start = datetime.now()
            while (datetime.now() - start).total_seconds() < timeout_s:
                rx = self.listener.get_message(0.05)
                if rx and rx.arbitration_id == rx_id:
                    self._log(f"{datetime.now().strftime('%H:%M:%S.%f')[:-3]} | RX 0x{rx_id:X} | {rx.data.hex().upper()}")
                    payload = bytes(rx.data[4:8]).rstrip(b'\x00')
                    return payload
            self._log("❌ SDO read timeout (no response)")
            return None
        except Exception as e:
            self._log(f"❌ SDO read error: {e}")
            return None

    # ----------------- SDO Write (expedited) -----------------
    def sdo_write(self, node_id, index, subindex, value_bytes, timeout_s=1.0):
        if not self.bus:
            self._log("⚠️ Bus not connected for SDO write")
            return False
        try:
            tx_id = 0x600 + node_id
            size = len(value_bytes)
            cmd_map = {1: 0x2F, 2: 0x2B, 3: 0x27, 4: 0x23}
            cmd = cmd_map.get(size, 0x23)
            req = bytes([cmd, index & 0xFF, (index >> 8) & 0xFF, subindex]) + value_bytes
            req = req.ljust(8, b'\x00')
            self.bus.send(can.Message(arbitration_id=tx_id, data=req, is_extended_id=False))
            self._log(f"{datetime.now().strftime('%H:%M:%S.%f')[:-3]} | TX 0x{tx_id:X} | {req.hex().upper()}")

            rx_id = 0x580 + node_id
            start = datetime.now()
            while (datetime.now() - start).total_seconds() < timeout_s:
                rx = self.listener.get_message(0.05)
                if rx and rx.arbitration_id == rx_id:
                    self._log(f"{datetime.now().strftime('%H:%M:%S.%f')[:-3]} | RX 0x{rx_id:X} | {rx.data.hex().upper()}")
                    return True
            self._log("⚠️ SDO write: no response received (write may still be performed)")
            return True
        except Exception as e:
            self._log(f"❌ SDO write error: {e}")
            return False

# ==================== GUI ====================
class CanMasterGUI(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("CANopen Master Monitor (gs_usb only)")
        self.resize(1200, 760)

        main_layout = QVBoxLayout()
        self.setLayout(main_layout)

        # Worker + thread
        self.worker = CanWorker()
        self.worker_thread = QThread()
        self.worker.moveToThread(self.worker_thread)
        self.worker_thread.start()
        self.worker.message_received.connect(self.append_log)

        # ---- Connection controls (gs_usb only) ----
        conn_layout = QHBoxLayout()
        conn_layout.addWidget(QLabel("Interface: gs_usb"))
        conn_layout.addWidget(QLabel("Channel:"))
        self.channel_input = QLineEdit("0"); self.channel_input.setMaximumWidth(60)
        conn_layout.addWidget(self.channel_input)
        conn_layout.addWidget(QLabel("Bitrate:"))
        self.bitrate_input = QLineEdit("250000"); self.bitrate_input.setMaximumWidth(100)
        conn_layout.addWidget(self.bitrate_input)
        self.start_btn = QPushButton("Start CAN")
        self.stop_btn = QPushButton("Stop CAN")
        conn_layout.addWidget(self.start_btn)
        conn_layout.addWidget(self.stop_btn)
        main_layout.addLayout(conn_layout)

        # ---- Log ----
        self.text_edit = QTextEdit(); self.text_edit.setReadOnly(True)
        main_layout.addWidget(self.text_edit)

        # ---- Manual SDO write/read ----
        sdo_layout = QHBoxLayout()
        self.nodeid_input = QLineEdit("1"); self.nodeid_input.setMaximumWidth(60); self.nodeid_input.setPlaceholderText("Node-ID")
        self.index_input = QLineEdit("1000"); self.index_input.setMaximumWidth(100); self.index_input.setPlaceholderText("Index(hex)")
        self.subindex_input = QLineEdit("00"); self.subindex_input.setMaximumWidth(60); self.subindex_input.setPlaceholderText("Subindex(hex)")
        self.sdo_read_btn = QPushButton("Read SDO")
        self.sdo_write_btn = QPushButton("Write SDO")
        self.value_input = QLineEdit("0x01"); self.value_input.setMaximumWidth(120)
        self.sdo_result_box = QLineEdit(); self.sdo_result_box.setReadOnly(True); self.sdo_result_box.setMinimumWidth(360)
        sdo_layout.addWidget(QLabel("Node:")); sdo_layout.addWidget(self.nodeid_input)
        sdo_layout.addWidget(QLabel("Index:")); sdo_layout.addWidget(self.index_input)
        sdo_layout.addWidget(QLabel("Sub:")); sdo_layout.addWidget(self.subindex_input)
        sdo_layout.addWidget(self.sdo_read_btn)
        sdo_layout.addWidget(QLabel("Value(hex):")); sdo_layout.addWidget(self.value_input)
        sdo_layout.addWidget(self.sdo_write_btn)
        sdo_layout.addWidget(QLabel("Result:")); sdo_layout.addWidget(self.sdo_result_box)
        main_layout.addLayout(sdo_layout)

        # ---- Periodic SDO read area (scrollable) ----
        main_layout.addWidget(QLabel("Periodic SDO Read-Out (checkbox enable, 0 = one-time)"))
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_content = QWidget()
        self.scroll_layout = QVBoxLayout(self.scroll_content)
        self.scroll_area.setWidget(self.scroll_content)
        main_layout.addWidget(self.scroll_area)

        # add slot button & limit
        add_layout = QHBoxLayout()
        self.add_slot_btn = QPushButton("+ Add Slot")
        self.slot_count_label = QLabel("Slots: 0")
        add_layout.addWidget(self.add_slot_btn)
        add_layout.addWidget(self.slot_count_label)
        add_layout.addStretch()
        main_layout.addLayout(add_layout)

        # worker state
        self.worker_started = False

        # internal lists for slot timers and widgets
        self.slot_widgets = []
        for _ in range(3):
            self.add_slot_ui()

        # ---------------- Signals ----------------
        self.start_btn.clicked.connect(self.start_can)
        self.stop_btn.clicked.connect(self.stop_can)
        self.sdo_read_btn.clicked.connect(self.manual_sdo_read)
        self.sdo_write_btn.clicked.connect(self.manual_sdo_write)
        self.add_slot_btn.clicked.connect(self.add_slot_ui)

        # poll timer for worker messages
        self.poll_timer = QTimer()
        self.poll_timer.timeout.connect(self.poll_worker)
        self.poll_timer.start(50)

    # ---------------- GUI helpers ----------------
    def append_log(self, text):
        timestamp = datetime.now().strftime("[%H:%M:%S]")
        self.text_edit.append(f"{timestamp} {text}")
        self.text_edit.ensureCursorVisible()

    def poll_worker(self):
        if self.worker_started:
            self.worker.poll_can()

    # ---------------- CAN start/stop ----------------
    def start_can(self):
        if self.worker_started:
            self.append_log("⚠️ CAN already started")
            return
        ch = self.channel_input.text().strip()
        try:
            br = int(self.bitrate_input.text().strip())
        except Exception:
            br = 250000
            self.append_log("Invalid bitrate; using 250000")
        self.worker.channel = ch
        self.worker.bitrate = br
        self.worker.start_can()
        self.worker_started = True
        self.append_log("▶ Starting CAN (gs_usb) ...")

    # def stop_can(self):
    #     if not self.worker_started:
    #         self.append_log("⚠️ CAN not running")
    #         return
    #     for w in self.slot_widgets:
    #         try:
    #             w["timer"].stop()
    #         except Exception:
    #             pass
    #         try:
    #             w["result"].clear()
    #             w["enable"].setChecked(False)
    #         except Exception:
    #             pass

    #     self.worker.stop()
    #     self.worker_started = False
    #     self.append_log("⏹ CAN stopped.")
    def stop_can(self):
        if not self.worker_started:
            self.append_log("⚠️ CAN not running")
            return
        for w in self.slot_widgets:
            try:
                w["timer"].stop()
            except Exception:
                pass
            try:
                w["result"].clear()
                w["enable"].setChecked(False)
            except Exception:
                pass

        self.worker.stop()
        self.worker_started = False
        self.append_log("⏹ CAN stopped. Restarting program ...")

        # Restart the program
        python = sys.executable
        os.execv(python, [python] + sys.argv)

    # ---------------- Manual SDO ----------------
    def manual_sdo_read(self):
        try:
            nid = int(self.nodeid_input.text().strip(), 0)
            idx = int(self.index_input.text().strip(), 16)
            sub = int(self.subindex_input.text().strip(), 16)
        except Exception as e:
            self.append_log(f"❌ SDO input parse error: {e}")
            return

        payload = self.worker.sdo_read(nid, idx, sub)
        if payload is None:
            self.sdo_result_box.setText("No response")
            return
        hexstr = payload.hex().upper() if len(payload) > 0 else ""
        self.sdo_result_box.setText(f"0x{hexstr} (len={len(payload)})" if hexstr else "(len=0)")
        self.append_log(f"✅ Manual SDO read: Node {nid} 0x{idx:04X}:{sub:02X} = 0x{hexstr} (len={len(payload)})")

    def manual_sdo_write(self):
        try:
            nid = int(self.nodeid_input.text().strip(), 0)
            idx = int(self.index_input.text().strip(), 16)
            sub = int(self.subindex_input.text().strip(), 16)
            val_text = self.value_input.text().strip().replace("0x", "").replace(" ", "")
            value_bytes = bytes.fromhex(val_text)
        except Exception as e:
            self.append_log(f"❌ SDO write input parse error: {e}")
            return

        ok = self.worker.sdo_write(nid, idx, sub, value_bytes)
        if ok:
            self.append_log(f"✅ Manual SDO write: Node {nid} 0x{idx:04X}:{sub:02X} = {value_bytes.hex().upper()}")
        else:
            self.append_log(f"❌ Manual SDO write failed: Node {nid}")

    # ---------------- Periodic SDO slots UI & behavior ----------------
    def add_slot_ui(self):
        if len(self.slot_widgets) >= 10:
            QMessageBox.warning(self, "Limit", "Maximum 10 periodic slots reached.")
            return

        row = QHBoxLayout()
        node_edit = QLineEdit("1"); node_edit.setMaximumWidth(50)
        index_edit = QLineEdit("2000"); index_edit.setMaximumWidth(90)
        submin_edit = QLineEdit("00"); submin_edit.setMaximumWidth(60)
        submax_edit = QLineEdit("00"); submax_edit.setMaximumWidth(60)
        interval_edit = QLineEdit("1000"); interval_edit.setMaximumWidth(80)
        enable_chk = QCheckBox("Enable")
        result_edit = QLineEdit(); result_edit.setReadOnly(True); result_edit.setMinimumWidth(420)

        row.addWidget(QLabel("Node:")); row.addWidget(node_edit)
        row.addWidget(QLabel("Index:")); row.addWidget(index_edit)
        row.addWidget(QLabel("SubMin:")); row.addWidget(submin_edit)
        row.addWidget(QLabel("SubMax:")); row.addWidget(submax_edit)
        row.addWidget(QLabel("Interval(ms):")); row.addWidget(interval_edit)
        row.addWidget(enable_chk)
        row.addWidget(QLabel("Result:")); row.addWidget(result_edit)

        grp = QGroupBox(f"Slot {len(self.slot_widgets) + 1}")
        grp.setLayout(row)
        self.scroll_layout.addWidget(grp)

        timer = QTimer()

        def runner():
            if not enable_chk.isChecked():
                return
            try:
                nid = int(node_edit.text().strip(), 0)
                idx = int(index_edit.text().strip(), 16)
                submin = int(submin_edit.text().strip(), 16)
                submax = int(submax_edit.text().strip(), 16)
                interval_ms = int(interval_edit.text().strip(), 0)
            except Exception as e:
                result_edit.setText(f"ERR:{e}")
                return

            results = []
            for s in range(submin, submax + 1):
                payload = self.worker.sdo_read(nid, idx, s)
                if payload is None:
                    continue
                hexstr = payload.hex().upper() if len(payload) > 0 else ""
                results.append(f"{s:02X}:0x{hexstr}({len(payload)})" if hexstr else f"{s:02X}:(len=0)")
            result_edit.setText("; ".join(results))
            if interval_ms == 0:
                enable_chk.setChecked(False)

        timer.timeout.connect(runner)

        def checkbox_changed(state):
            try:
                interval_ms = int(interval_edit.text().strip(), 0)
            except Exception as e:
                self.append_log(f"⚠️ Interval parse error: {e}")
                enable_chk.setChecked(False)
                return

            if state == Qt.Checked:
                if interval_ms <= 0:
                    runner()
                    enable_chk.setChecked(False)
                else:
                    timer.start(max(50, interval_ms))
                    self.append_log(f"⏱️ Periodic SDO started for slot {len(self.slot_widgets)+1} every {interval_ms} ms")
            else:
                timer.stop()
                result_edit.clear()
                self.append_log(f"⏹ Periodic SDO stopped for slot {len(self.slot_widgets)+1} and result cleared")

        enable_chk.stateChanged.connect(checkbox_changed)

        self.slot_widgets.append({
            "group": grp,
            "node": node_edit,
            "index": index_edit,
            "submin": submin_edit,
            "submax": submax_edit,
            "interval": interval_edit,
            "enable": enable_chk,
            "result": result_edit,
            "timer": timer
        })
        self.slot_count_label.setText(f"Slots: {len(self.slot_widgets)}")

    def closeEvent(self, event):
        try:
            self.worker.stop()
        except Exception:
            pass
        event.accept()

# ==================== Main ====================
if __name__ == "__main__":
    app = QApplication(sys.argv)
    gui = CanMasterGUI()
    gui.show()
    sys.exit(app.exec_())
