"""AKA Studio — Windows Qt desktop console."""
import base64
import tempfile
import importlib.util
import marshal
from collections import deque
from types import SimpleNamespace
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import socket
import sys
import time
from urllib.parse import urlparse, parse_qs

from PySide6.QtCore import Qt, QProcess, QTimer, QSettings, QEvent
from PySide6.QtGui import QPixmap, QImage, QFont, QFontDatabase, QIcon, QPainter, QColor, QPen
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QHBoxLayout,
    QVBoxLayout, QFormLayout, QLineEdit, QPushButton, QLabel, QComboBox,
    QSpinBox, QCheckBox, QPlainTextEdit, QStackedWidget, QListWidget,
    QFileDialog, QMessageBox, QSplitter, QGroupBox, QGridLayout)
from PySide6.QtCore import QSize, QPropertyAnimation, QEasingCurve, QPoint
from PySide6.QtWidgets import QScrollArea, QSizePolicy
from studio_widgets import icon, Monitor, GlassKey, RobotExplorer, THEMES, theme_style

HERE = Path(getattr(sys, '_MEIPASS', Path(__file__).parent))
WORK = Path(os.environ.get('AKA_STUDIO_HOME', str(Path.home()/'.aka-studio')))


def mix_keys(keys, speed):
    forward = int('W' in keys) - int('S' in keys)
    turn = int('D' in keys) - int('A' in keys)
    gain = .5 if forward else 1
    left, right = forward + turn * gain, forward - turn * gain
    scale = max(1, abs(left), abs(right))
    return round(left * speed / scale), round(right * speed / scale)


ARM_MAPPING = {'U':(0,-1),'J':(0,1),'I':(1,1),'K':(1,-1),'O':(2,1),'L':(2,-1)}
GRIPPER_OPEN_PULSE = 1484
GRIPPER_CLOSE_PULSE = 1051


def arm_directions(keys):
    values = [0, 0, 0]
    for key in keys:
        if key in ARM_MAPPING:
            joint, direction = ARM_MAPPING[key]
            values[joint] += direction
    return [max(-1,min(1,value)) for value in values]


def decode_profile(text):
    if text.lstrip().startswith('{'):
        data = json.loads(text)
    else:
        u = urlparse(text)
        if u.scheme != 'aka00' or not u.hostname:
            raise ValueError('二维码须为 aka00://主机:端口 或 JSON 连接配置')
        data = dict(host=u.hostname, port=u.port or 22, user=parse_qs(u.query).get('user', ['root'])[0])
    allowed = {k: str(data[k]) for k in ('host', 'port', 'user', 'root') if k in data}
    if not re.fullmatch(r'[A-Za-z0-9_.:-]{1,253}', allowed.get('host', '')):
        raise ValueError('主机地址无效')
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_-]{0,31}', allowed.get('user', 'root')):
        raise ValueError('用户名无效')
    if not 1 <= int(allowed.get('port', 22)) <= 65535:
        raise ValueError('端口无效')
    return allowed


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle('AKA Studio  /  Robot Console')
        self.setWindowIcon(QIcon(str(HERE / 'logo.ico')))
        self.resize(QSize(1360,860).boundedTo(QApplication.primaryScreen().availableGeometry().size()-QSize(32,65)))
        self.settings = QSettings('QClab', 'AKA Studio')
        self.settings_timer = QTimer(self)
        self.settings_timer.setSingleShot(True)
        self.settings_timer.setInterval(250)
        self.settings_timer.timeout.connect(self.save_connection_settings)
        self.direct_video=False
        self.direct_stream=None
        self.handshake = None
        self.video_token = None
        self.mission_probe = None
        self.video_starting=False
        self.proc = None; self.video_proc = None; self.terminal = None; self.serial = None
        self.preflight = None; self.connect_cancelled = False; self.closing = False
        self.boot_job = None; self.worker_remote = ''
        self.pending = bytearray(); self.ready = False; self.vector = None
        self.binary_frame = None
        self.camera = None; self.scanner = None; self.pix = None
        self.keys = set();self.arm_held=set();self.caps={};self.control_seq=0;self.control_sent={};self.manual_ready=True;self.manual_epoch=0
        self.frame_times = deque(maxlen=120); self.last_frame_log = 0
        self.orbit=None
        self.round_mode=False
        self.shell=shell=QWidget()
        shell.setObjectName('shell')
        self.modes=QStackedWidget()
        self.setCentralWidget(self.modes)
        self.modes.addWidget(shell)
        layout=QHBoxLayout(shell)
        layout.setContentsMargins(0,0,0,0)
        layout.setSpacing(0)
        side=QWidget()
        side.setObjectName('sidebar')
        side.setFixedWidth(193)
        sl=QVBoxLayout(side)
        sl.setContentsMargins(16,22,16,18)
        sl.setSpacing(9)
        mark=QHBoxLayout()
        self.badge=QLabel()
        mark.addWidget(self.badge)
        logo=QLabel('AKA Studio')
        logo.setObjectName('brand')
        mark.addWidget(logo)
        mark.addStretch()
        sl.addLayout(mark)
        sl.addSpacing(18)
        self.nav=QListWidget()
        self.nav.setObjectName('nav')
        self.nav.addItems(['控制台','设备连接','无线网络','整车结构','终端'])
        self.nav.setIconSize(QSize(20,20))
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        sl.addWidget(self.nav,1)
        self.connection=QLabel('●  未连接')
        self.connection.setWordWrap(True)
        sl.addWidget(self.connection)
        self.boot_selector=QComboBox()
        self.boot_selector.addItems(['选择启动系统','厂商 Linux','StarryOS'])
        self.boot_selector.activated.connect(self.prepare_boot)
        sl.addWidget(self.boot_selector)
        self.boot_status=QLabel('选择系统后手动断电、上电')
        self.boot_status.setObjectName('muted')
        self.boot_status.setWordWrap(True)
        sl.addWidget(self.boot_status)
        self.boot_cancel=QPushButton('取消启动监听')
        self.boot_cancel.clicked.connect(self.cancel_boot)
        self.boot_cancel.hide()
        sl.addWidget(self.boot_cancel)
        sl.addSpacing(6)
        self.theme_selector=QComboBox()
        self.theme_selector.setAccessibleName('界面主题')
        self.theme_selector.addItems(list(THEMES))
        sl.addWidget(self.theme_selector)
        self.orbit_button=self.button('圆形窗口',lambda:self.set_round(True))
        sl.addWidget(self.orbit_button)
        layout.addWidget(side)
        right=QWidget()
        right.setObjectName('body')
        rl=QVBoxLayout(right)
        rl.setContentsMargins(22,17,22,17)
        rl.setSpacing(12)
        top=QHBoxLayout()
        self.heading=QLabel()
        self.heading.setObjectName('heading')
        top.addWidget(self.heading)
        top.addSpacing(10)
        code=QLabel('AKA-00   /   SG2002')
        code.setObjectName('code')
        top.addWidget(code)
        top.addStretch()
        self.quick=self.button('连接设备',lambda:self.nav.setCurrentRow(1))
        top.addWidget(self.quick)
        emergency=self.button('■   全部停止',self.stop_all)
        emergency.setObjectName('stop')
        top.addWidget(emergency)
        rl.addLayout(top)
        self.pages=QStackedWidget()
        self.scroll=QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setWidget(self.pages)
        rl.addWidget(self.scroll)
        self.make_overview()
        self.make_connection()
        self.make_network()
        self.make_terminal()
        self.explorer=RobotExplorer()
        self.pages.addWidget(self.explorer)
        self.transition=None
        self.nav.currentRowChanged.connect(self.select_page)
        self.nav.setCurrentRow(0)
        layout.addWidget(right)
        self.drive_timer = QTimer(self); self.drive_timer.setInterval(80); self.drive_timer.timeout.connect(self.drive_tick)
        QApplication.instance().installEventFilter(self)
        self.serial_timer = QTimer(self); self.serial_timer.setInterval(60); self.serial_timer.timeout.connect(self.read_serial)
        self.last_frame = 0
        self.stale_timer = QTimer(self); self.stale_timer.setInterval(1000); self.stale_timer.timeout.connect(self.frame_age); self.stale_timer.start()
        saved_theme=self.settings.value('theme','曜石黑')
        self.theme_selector.setCurrentText(saved_theme if saved_theme in THEMES else '曜石黑')
        self.theme_selector.currentTextChanged.connect(self.apply_theme)
        self.apply_theme(self.theme_selector.currentText())
        from PySide6.QtGui import QShortcut
        self.shape_shortcut=QShortcut('Ctrl+Shift+O',self)
        self.shape_shortcut.activated.connect(lambda:self.set_round(not self.round_mode))
        self.orbit_button.setToolTip('切换圆形与经典窗口   Ctrl+Shift+O')

    def set_round(self,enabled):
        if self.round_mode==enabled:return
        from PySide6.QtGui import QRegion
        from PySide6.QtWidgets import QLayout
        if self.keys or self.arm_held or self.vector:
            self.stop_drive()
            self.stop_arm()
        self.round_mode=enabled
        if enabled:
            if not self.orbit:
                from orbit import Orbit
                self.orbit=Orbit(self)
                self.modes.addWidget(self.orbit)
                for caps in self.caps.values():
                    for cap in caps:cap.material=self.theme_selector.currentText()
            self.classic_geometry=self.saveGeometry()
            self.classic_size=self.size()
            self.classic_screen=self.screen().availableGeometry()
            self.classic_maximized=self.isMaximized()
            self.classic_flags=self.windowFlags()
            bounds=self.screen().availableGeometry()
            d=min(842,bounds.width()-14,bounds.height()-14)
            center=self.frameGeometry().center()
            self.setWindowState(Qt.WindowNoState)
            self.layout().setSizeConstraint(QLayout.SetNoConstraint)
            self.modes.setCurrentWidget(self.orbit)
            self.setWindowFlag(Qt.FramelessWindowHint,True)
            self.setFixedSize(d,d)
            self.move(max(bounds.left(),min(center.x()-d//2,bounds.right()-d+1)),
                      max(bounds.top(),min(center.y()-d//2,bounds.bottom()-d+1)))
            self.setMask(QRegion(0,0,d,d,QRegion.Ellipse))
        else:
            self.clearMask()
            self.setWindowFlags(self.classic_flags)
            self.setMinimumSize(0,0)
            self.setMaximumSize(16777215,16777215)
            self.modes.setCurrentWidget(self.shell)
            self.layout().setSizeConstraint(QLayout.SetDefaultConstraint)
            self.restoreGeometry(self.classic_geometry)
            if not self.classic_maximized and self.screen().availableGeometry()==self.classic_screen:
                self.resize(self.classic_size)
        self.show()
        self.activateWindow()

    def apply_theme(self,name):
        if name not in THEMES:return
        self.setStyleSheet(theme_style(name));self.settings.setValue('theme',name)
        for caps in self.caps.values():
            for cap in caps:cap.material=name;cap.update()
        self.explorer.view.material=name
        self.explorer.view.update()
        self.image.material=name
        self.image.update()
        self.badge.setPixmap(icon(6,THEMES[name][5]).pixmap(30,30))
        self.orbit_button.setIcon(icon(5,THEMES[name][5]))
        if self.orbit:self.orbit.refresh()
        self.update_nav()

    def keycap(self,key,caption):
        cap=GlassKey(key,caption);self.caps.setdefault(key,[]).append(cap)
        cap.pressed.connect(lambda:self.set_held(key,True))
        cap.released.connect(lambda:self.set_held(key,False))
        return cap

    def set_held(self,key,pressed):
        held=self.arm_held if key in ARM_MAPPING else self.keys
        allowed=self.arm_keys.isChecked() if key in ARM_MAPPING else self.enable.isChecked()
        if pressed and allowed and self.manual_ready:held.add(key)
        else:held.discard(key)
        for cap in self.caps.get(key,[]):cap.setDown(key in held);cap.update()
        self.update_keys()

    def page(self):
        w = QWidget(); box = QVBoxLayout(w); box.setContentsMargins(0, 0, 0, 0); box.setSpacing(14); self.pages.addWidget(w); return box

    def button(self, text, handler, primary=False):
        b = QPushButton(text); b.clicked.connect(handler)
        if primary: b.setObjectName('primary')
        return b

    def make_overview(self):
        b=self.page()
        columns=QHBoxLayout()
        columns.setSpacing(16)
        b.addLayout(columns)
        left=QVBoxLayout()
        right=QVBoxLayout()
        columns.addLayout(left,7)
        columns.addLayout(right,5)
        for col in (left,right):col.setSpacing(14)
        def card(col,stretch=0):
            pane=QWidget()
            pane.setObjectName('card')
            layout=QVBoxLayout(pane)
            layout.setContentsMargins(16,14,16,14)
            layout.setSpacing(9)
            col.addWidget(pane,stretch)
            return layout
        def label(text,role='muted'):
            item=QLabel(text)
            item.setObjectName(role)
            return item
        def bar(layout,*items):
            row=QHBoxLayout()
            row.setSpacing(8)
            for item in items:
                if item is None:row.addStretch()
                else:row.addWidget(item)
            layout.addLayout(row)
        cam=card(left,5)
        self.detect=QCheckBox('TPU 识别')
        self.detect.setChecked(True)
        self.video_fps=QComboBox()
        self.video_fps.addItems(['5 FPS','10 FPS','15 FPS','20 FPS'])
        self.video_fps.setCurrentIndex(2)
        bar(cam,label('视觉监视','section'),None,self.detect,self.video_fps)
        self.image=Monitor()
        cam.addWidget(self.image,1)
        self.frame_status=label('等待画面 · SSH 视频通道')
        self.frame_status.setWordWrap(True)
        self.frame_status.setMinimumWidth(50)
        self.frame_status.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
        self.play=self.button('开启画面',self.start_video)
        self.pause=self.button('停止',self.stop_video)
        bar(cam,self.frame_status,self.play,self.pause)
        cam.itemAt(cam.count()-1).layout().setStretch(0,1)
        journal=card(left,2)
        self.log=QPlainTextEdit()
        self.log.setObjectName('log')
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(600)
        self.log.setMinimumHeight(65)
        self.log.setPlaceholderText('连接设备后，运行记录将显示在这里。')
        bar(journal,label('运行日志','section'),None,self.button('复制日志',lambda:QApplication.clipboard().setText(self.log.toPlainText())))
        journal.addWidget(self.log,1)
        task=card(right)
        bar(task,label('自动任务','section'),None,label('AUTO  /  01','code'))
        self.mission_mode=None
        self.mission_sent=False
        self.mission_timer=QTimer(self)
        self.mission_timer.setInterval(250)
        self.mission_timer.timeout.connect(self.mission_tick)
        self.cycle_button=self.button('追球    →    捡球    →    抬升',lambda:self.begin_mission('cycle'),True)
        self.cycle_button.setMinimumHeight(39)
        task.addWidget(self.cycle_button)
        self.trial_button=self.button('空载自检',lambda:self.begin_mission('trial'))
        self.release_button=self.button('松爪',lambda:self.begin_mission('release'))
        self.mission_stop=self.button('停止任务',self.cancel_mission)
        self.mission_stop.setEnabled(False)
        self.mission_stop.setObjectName('stop')
        bar(task,self.trial_button,self.release_button,self.mission_stop)
        self.aim_x=QSpinBox()
        self.aim_x.setRange(180,340)
        self.aim_x.setValue(220)
        self.stop_area=QSpinBox()
        self.stop_area.setRange(25,60)
        self.stop_area.setSuffix('%')
        self.stop_area.setValue(40)
        bar(task,label('瞄准 X'),self.aim_x,None,label('停车面积'),self.stop_area)
        self.mission_status=label('首次运行请先移走网球，完成空载自检。','notice')
        self.mission_status.setWordWrap(True)
        self.mission_status.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
        task.addWidget(self.mission_status)
        manual=card(right,1)
        bar(manual,label('手动操控','section'),None,label('MANUAL  /  02','code'))
        self.preview_enable=QCheckBox('底盘')
        self.preview_speed=QSpinBox()
        self.preview_speed.setRange(15,60)
        self.preview_speed.setValue(25)
        self.preview_speed.setSuffix(' %')
        self.enable=self.preview_enable
        self.speed=self.preview_speed
        self.enable.toggled.connect(self.enable_drive)
        self.speed.valueChanged.connect(lambda _:self.update_keys() if self.keys else None)
        self.arm_keys=QCheckBox('机械臂')
        self.arm_keys.setToolTip('手动操作时暂停 TPU 识别，取消后恢复。')
        self.preview_enable.setToolTip(self.arm_keys.toolTip())
        self.arm_step=QSpinBox()
        self.arm_step.setRange(10,550)
        self.arm_step.setValue(120)
        self.arm_step.setSuffix(' 单位/秒')
        self.arm_keys.toggled.connect(self.arm_mode_changed)
        bar(manual,self.preview_enable,None,label('速度上限'),self.preview_speed)
        pad=QGridLayout()
        pad.setSpacing(4)
        pad.addWidget(self.keycap('W','前进'),0,1)
        for col,(key,caption) in enumerate([('A','左转'),('S','后退'),('D','右转')]):
            pad.addWidget(self.keycap(key,caption),1,col)
        manual.addLayout(pad,1)
        line=label('','divider')
        line.setFixedHeight(1)
        manual.addWidget(line)
        bar(manual,self.arm_keys,None,label('关节速度'),self.arm_step)
        joints=QGridLayout()
        joints.setSpacing(4)
        for col,(up,down,title) in enumerate([('U','J','大臂  0'),('I','K','中臂  1'),('O','L','夹爪  2')]):
            title=label(title)
            title.setAlignment(Qt.AlignCenter)
            joints.addWidget(title,0,col)
            joints.addWidget(self.keycap(up,'张开' if col==2 else '抬升'),1,col)
            joints.addWidget(self.keycap(down,'夹合' if col==2 else '下降'),2,col)
        manual.addLayout(joints,1)
        self.control_status=label('按住运动，松开停止。手动控制时暂停识别。')
        self.control_status.setWordWrap(True)
        self.control_status.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
        manual.addWidget(self.control_status)
        self.mission_controls=[self.cycle_button,self.trial_button,self.release_button,
                               self.aim_x,self.stop_area,self.preview_enable,self.arm_keys,self.detect]

    def make_connection(self):
        b = self.page(); form = QFormLayout()
        self.host = QLineEdit(self.settings.value('host', '172.20.10.2'))
        self.port = QSpinBox(); self.port.setRange(1,65535); self.port.setValue(int(self.settings.value('port',2222)))
        self.user = QLineEdit(self.settings.value('user','root'))
        self.key = QLineEdit(self.settings.value('key',str(WORK / 'id_ed25519')))
        self.root = QLineEdit(self.settings.value('root','/mnt/data/aka-studio'))
        self.known = QLineEdit(self.settings.value('known',str(WORK / 'known_hosts')))
        self.alias = QLineEdit(self.settings.value('alias',''))
        for name in ('host','user','key','root','known','alias'):
            getattr(self,name).textChanged.connect(lambda _text:self.settings_timer.start())
        self.port.valueChanged.connect(lambda _value:self.settings_timer.start())
        for name, widget in [('主机地址',self.host),('SSH 端口',self.port),('用户名',self.user),('私钥路径',self.key),('板端应用目录',self.root),('known_hosts',self.known),('主机密钥别名',self.alias)]: form.addRow(name,widget)
        box=QGroupBox('SSH 连接')
        box.setLayout(form)
        b.addWidget(box)
        form.setHorizontalSpacing(22)
        form.setVerticalSpacing(9)
        row = QHBoxLayout(); row.addWidget(self.button('连接 SSH',self.connect_ssh,True)); row.addWidget(self.button('断开',self.disconnect)); row.addWidget(self.button('导入配置 / 二维码图片',self.import_profile)); row.addWidget(self.button('摄像头扫码',self.scan_camera)); b.addLayout(row)
        self.qr_status=QLabel('二维码格式：aka00://172.20.10.2:22?user=root\n配置只填入地址，不自动连接或执行指令。'); self.qr_status.setWordWrap(True); b.addWidget(self.qr_status)
        self.qr_status.setObjectName('muted')
        ports=QGroupBox('串口与诊断')
        b.addWidget(ports)
        port_layout=QVBoxLayout(ports)
        row = QHBoxLayout(); self.com = QComboBox(); self.refresh_ports(); row.addWidget(self.com)
        row.addWidget(self.button('刷新串口',self.refresh_ports)); row.addWidget(self.button('打开串口',self.open_serial)); row.addWidget(self.button('关闭串口',self.close_serial))
        self.read_arm=self.button('读取关节位置',self.read_positions)
        row.addWidget(self.read_arm)
        self.mission_controls.append(self.read_arm)
        port_layout.addLayout(row)
        self.port_note=QLabel()
        self.port_note.setObjectName('code')
        self.port_note.hide()
        port_layout.addWidget(self.port_note)
        note=QLabel('串口：115200 / 8N1，DTR、RTS 关闭。用于主控登录、配网与启动日志。\nSSH 连接后仅部署临时代理，不会自动启动视频或执行动作。首次主机信任请在系统 SSH 终端核对指纹。'); note.setWordWrap(True); note.setObjectName('muted'); port_layout.addWidget(note); b.addStretch()

    def read_positions(self):
        self.position_notes=[]
        self.port_note.show()
        self.port_note.setText('正在读取…' if self.send(cmd='arm_read') else '请先连接 SSH')

    def make_network(self):
        b = self.page()
        info=QLabel('在本机管理 Wi-Fi 配置，连接小车后再下发。密码保存在本机和板端配置文件中。')
        info.setWordWrap(True)
        info.setObjectName('muted')
        b.addWidget(info)
        form = QFormLayout()
        self.network_name = QLineEdit(); self.network_name.setPlaceholderText('例如：实验室网络')
        self.network_ssid = QLineEdit(); self.network_ssid.setPlaceholderText('区分大小写')
        self.network_password = QLineEdit(); self.network_password.setEchoMode(QLineEdit.Password)
        self.network_password.setPlaceholderText('WPA2-Personal 密码，8–63 个字符')
        form.addRow('配置名称', self.network_name); form.addRow('网络名称 SSID', self.network_ssid); form.addRow('网络密码', self.network_password)
        group = QGroupBox('手动添加 Wi‑Fi'); group.setLayout(form); b.addWidget(group)
        row = QHBoxLayout()
        row.addWidget(self.button('新建',self.new_network)); row.addWidget(self.button('保存网络', self.save_network, True)); row.addWidget(self.button('删除选中', self.delete_network)); row.addWidget(self.button('生成配置文件', self.export_network)); row.addWidget(self.button('下发到小车', self.deploy_network))
        b.addLayout(row)
        self.networks = QListWidget(); self.networks.setObjectName('networks'); self.networks.setMinimumHeight(120); b.addWidget(self.networks)
        self.networks.currentRowChanged.connect(self.select_network)
        self.network_status = QLabel('尚未添加网络 · 也可直接导入已有 wpa_supplicant.conf'); self.network_status.setWordWrap(True); b.addWidget(self.network_status)
        row = QHBoxLayout(); row.addWidget(self.button('导入 wpa_supplicant.conf', self.import_network)); row.addWidget(self.button('打开配置目录', self.open_network_folder)); row.addStretch(); b.addLayout(row)
        b.addStretch()
        self.network_store = WORK / 'networks.json'
        self.network_items = []
        self.load_networks()

    def load_networks(self):
        try:
            data = json.loads(self.network_store.read_text(encoding='utf-8'))
            self.network_items = [item for item in data if isinstance(item, dict) and item.get('ssid')]
        except (OSError, ValueError):
            self.network_items = []
        self.network_status.setText(f'本机已保存 {len(self.network_items)} 个网络' if self.network_items else '尚未添加网络，可导入已有配置文件')
        self.networks.clear()
        for item in self.network_items:
            self.networks.addItem('%s  ·  %s' % (item.get('name') or '未命名网络', item['ssid']))

    def new_network(self):
        self.networks.setCurrentRow(-1)
        for field in (self.network_name,self.network_ssid,self.network_password):field.clear()
        self.network_name.setFocus()
        self.network_status.setText('新建配置 · 保存后加入本机列表')

    def save_network(self):
        name, ssid, password = self.network_name.text().strip(), self.network_ssid.text(), self.network_password.text()
        if not name: name = ssid.strip() or '未命名网络'
        if not 1 <= len(ssid.encode('utf-8')) <= 32: self.fail('SSID 需要为 1–32 个 UTF-8 字节'); return
        if not 8 <= len(password) <= 63: self.fail('当前仅支持 8–63 个字符的 WPA2-Personal 密码'); return
        item = {'name': name, 'ssid': ssid, 'password': password, 'enabled': True}
        row = self.networks.currentRow()
        if 0 <= row < len(self.network_items): self.network_items[row] = item
        else: self.network_items.append(item)
        WORK.mkdir(parents=True, exist_ok=True); self.network_store.write_text(json.dumps(self.network_items, ensure_ascii=False, indent=2), encoding='utf-8')
        self.load_networks(); self.networks.setCurrentRow(min(row if row >= 0 else len(self.network_items)-1, len(self.network_items)-1)); self.network_status.setText('已保存到 %s · 密码不会写入日志' % self.network_store)

    def select_network(self, row):
        if 0 <= row < len(self.network_items):
            item = self.network_items[row]; self.network_name.setText(item.get('name','')); self.network_ssid.setText(item.get('ssid','')); self.network_password.setText(item.get('password',''))

    def delete_network(self):
        row = self.networks.currentRow()
        if not 0 <= row < len(self.network_items): return
        self.network_items.pop(row); WORK.mkdir(parents=True, exist_ok=True); self.network_store.write_text(json.dumps(self.network_items, ensure_ascii=False, indent=2), encoding='utf-8'); self.load_networks(); self.network_status.setText('已删除选中配置')

    def network_wpa_text(self):
        row = self.networks.currentRow()
        item = self.network_items[row] if 0 <= row < len(self.network_items) else {'ssid': self.network_ssid.text(), 'password': self.network_password.text()}
        ssid, password = item.get('ssid',''), item.get('password','')
        if not 1 <= len(ssid.encode('utf-8')) <= 32 or not 8 <= len(password) <= 63: raise ValueError('请先选择或保存有效的 Wi‑Fi 配置')
        def quote(value): return '"' + value.replace('\\','\\\\').replace('"','\\"').replace('\n','\\n') + '"'
        return 'ctrl_interface=/var/run/wpa_supplicant\nupdate_config=1\n\nnetwork={\n    ssid=%s\n    psk=%s\n    key_mgmt=WPA-PSK\n}\n' % (quote(ssid), quote(password))

    def export_network(self):
        try: text = self.network_wpa_text()
        except ValueError as e: self.fail(str(e)); return
        file, _ = QFileDialog.getSaveFileName(self, '保存 Wi‑Fi 配置', str(WORK / 'wpa_supplicant.conf'), '配置文件 (*.conf)')
        if file: Path(file).write_text(text, encoding='utf-8'); self.network_status.setText('已生成配置文件 · 可在串口或 SSH 连接后下发')

    def import_network(self):
        file, _ = QFileDialog.getOpenFileName(self, '选择 wpa_supplicant.conf', '', '配置文件 (*.conf);;全部文件 (*)')
        if not file: return
        text = Path(file).read_text(encoding='utf-8', errors='replace'); ssid = re.search(r'^\s*ssid="(.*)"\s*$', text, re.M); psk = re.search(r'^\s*psk="(.*)"\s*$', text, re.M)
        if not ssid or not psk: self.fail('未找到 WPA2-Personal 的 ssid 和 psk'); return
        self.network_name.setText('导入的网络'); self.network_ssid.setText(ssid.group(1)); self.network_password.setText(psk.group(1)); self.network_status.setText('已读取配置，请点击保存网络')

    def open_network_folder(self):
        WORK.mkdir(parents=True, exist_ok=True); QProcess.startDetached('explorer.exe', [str(WORK)])

    def deploy_network(self):
        try: text = self.network_wpa_text()
        except ValueError as e: self.fail(str(e)); return
        if not self.ready: self.network_status.setText('未连接小车 · 已完成本地校验，请连接 SSH 后再次下发'); return
        encoded = base64.b64encode(text.encode()).decode()
        remote = "umask 077; mkdir -p /etc/aka-studio; printf '%%s' %s | base64 -d > /etc/aka-studio/wpa_supplicant.conf; chmod 600 /etc/aka-studio/wpa_supplicant.conf"
        process = QProcess(self); process.setProcessChannelMode(QProcess.MergedChannels); process.finished.connect(lambda code, status: self.network_status.setText('已下发到板端 /etc/aka-studio/wpa_supplicant.conf' if code == 0 else '下发失败，请查看终端输出')); process.readyReadStandardOutput.connect(lambda: self.console.insertPlainText(bytes(process.readAllStandardOutput()).decode(errors='replace'))); process.start('ssh', self.ssh_args() + [remote % shlex.quote(encoded)])

    def make_terminal(self):
        b=self.page();row=QHBoxLayout();self.term_mode=QComboBox();self.term_mode.addItems(['SSH · 当前系统 Shell','串口 · 登录 / U-Boot / 系统启动'])
        row.addWidget(self.term_mode);row.addWidget(self.button('打开 SSH Shell',self.open_shell));b.addLayout(row)
        self.console=QPlainTextEdit();self.console.setReadOnly(True);self.console.setMaximumBlockCount(2000);b.addWidget(self.console,1)
        self.console.setPlaceholderText("等待 SSH Shell 或串口输出…")
        self.command=QLineEdit();self.command.setPlaceholderText('输入命令，Enter 发送；密码不会保存到配置');self.command.returnPressed.connect(self.run_command)
        self.command.setEchoMode(QLineEdit.Normal);b.addWidget(self.command)
        self.secret=QCheckBox('隐藏输入（密码）');self.secret.toggled.connect(lambda v:self.command.setEchoMode(QLineEdit.Password if v else QLineEdit.Normal));b.addWidget(self.secret)
        hint=QLabel('通过左侧选择启动系统后手动断电、上电。保持主控串口连接。\nStarryOS 使用已核验镜像及临时启动参数；不保存 U-Boot 环境。SSH Shell 为文本命令通道。');hint.setWordWrap(True);b.addWidget(hint)

    def select_page(self,n):
        if hasattr(self,'drive_timer') and n != 0:self.stop_drive();self.stop_arm()
        page_index = (0,1,2,4,3)[n]
        if self.transition:
            self.transition.stop()
            self.transition.targetObject().move(0,0)
            self.transition.deleteLater()
            self.transition=None
        self.pages.setCurrentIndex(page_index)
        self.nav.setFocus(Qt.OtherFocusReason)
        self.heading.setText(self.nav.item(n).text())
        self.quick.setVisible(n!=1)
        self.quick.setText('管理设备' if self.ready else '连接设备')
        self.scroll.verticalScrollBar().setValue(0)
        self.scroll.horizontalScrollBar().setValue(0)
        self.update_nav()
        if self.isVisible():
            page=self.pages.currentWidget()
            self.transition=QPropertyAnimation(page,b'pos',self)
            self.transition.setDuration(175)
            self.transition.setStartValue(QPoint(0,14))
            self.transition.setEndValue(QPoint(0,0))
            self.transition.setEasingCurve(QEasingCurve.OutCubic)
            self.transition.start()

    def update_nav(self):
        colors=THEMES[self.theme_selector.currentText()]
        for i in range(self.nav.count()):
            self.nav.item(i).setIcon(icon(i,colors[5 if i==self.nav.currentRow() else 4]))

    def message(self,s):
        self.log.appendPlainText(time.strftime('%H:%M:%S  ')+s)
        if self.round_mode and not self.ready:self.orbit.status.setText(s[:56])
    def fail(self,s): self.message(s);QMessageBox.warning(self,'AKA Studio',s)
    def ssh_args(self):
        decode_profile(json.dumps(dict(host=self.host.text(),user=self.user.text(),port=self.port.value())))
        args=['-T','-p',str(self.port.value()),'-o','BatchMode=yes','-o','ConnectTimeout=5','-o','ServerAliveInterval=3','-o','ServerAliveCountMax=2','-o','StrictHostKeyChecking=yes']
        if self.key.text():args+=['-i',self.key.text(),'-o','IdentitiesOnly=yes']
        if self.known.text():args+=['-o','UserKnownHostsFile='+self.known.text()]
        if self.alias.text():args+=['-o','HostKeyAlias='+self.alias.text()]
        return args+[self.user.text()+'@'+self.host.text()]

    def save_connection_settings(self):
        self.settings_timer.stop()
        for name in ('host','user','key','root','known','alias'):
            self.settings.setValue(name,getattr(self,name).text())
        self.settings.setValue('port',self.port.value())
        self.settings.sync()

    def connect_ssh(self):
        if self.proc or self.preflight:return
        self.save_connection_settings()
        try:
            if self.key.text() and not Path(self.key.text()).is_file():
                raise ValueError('私钥文件不存在，请在连接设备页面填写已有私钥的实际路径：'+self.key.text())
            if self.known.text() and not Path(self.known.text()).is_file():
                raise ValueError('known_hosts 文件不存在，请选择已核验的主机记录文件：'+self.known.text())
            args=self.ssh_args()
            helper=HERE/'aka-infer-worker'
            if not helper.is_file():
                self.worker_remote='/tmp/aka-infer-worker-unavailable'
                self.launch_agent();return
            self.worker_remote='/tmp/aka-infer-worker-'+hashlib.sha256(helper.read_bytes()).hexdigest()[:16]
        except Exception as e:self.fail(str(e));return
        self.connect_cancelled=False
        check=QProcess(self);self.preflight=check
        check.finished.connect(lambda code,status:self.worker_checked(code,check))
        check.errorOccurred.connect(lambda e:self.message('SSH 检查：'+check.errorString()))
        self.connection.setText('●  正在检查板端组件…')
        check.start('ssh',args+['test -x '+self.worker_remote])

    def worker_checked(self,code,check):
        if self.preflight is check:self.preflight=None
        if self.connect_cancelled or self.closing:return
        if code==0:self.launch_agent();return
        args=self.ssh_args()
        copy=QProcess(self);self.preflight=copy
        copy.readyReadStandardError.connect(lambda:self.message(bytes(copy.readAllStandardError()).decode(errors='replace')))
        copy.finished.connect(lambda code,status:self.worker_uploaded(code,copy))
        copy.errorOccurred.connect(lambda e:self.message('组件传输：'+copy.errorString()))
        self.connection.setText('●  正在传输常驻推理组件…')
        copy.start('scp',['-O','-P',str(self.port.value())]+args[3:-1]+[str(HERE/'aka-infer-worker'),args[-1]+':'+self.worker_remote])

    def worker_uploaded(self,code,copy):
        if self.preflight is copy:self.preflight=None
        if self.connect_cancelled or self.closing:return
        if code!=0:
            self.connection.setText('●  SSH 连接失败');self.message('推理组件传输失败，请检查地址、端口和密钥');return
        self.launch_agent()

    def launch_agent(self):
        if self.connect_cancelled or self.closing:return
        args=self.ssh_args()
        code=(HERE/'agent.py').read_bytes().replace(b'from mission import Mission',(HERE/'mission.py').read_bytes())
        # Compile locally to avoid StarryOS faults while parsing the full agent.
        # Source fallback keeps boards with a different CPython ABI usable.
        pyc=importlib.util.MAGIC_NUMBER + bytes(12) + marshal.dumps(compile(code,'agent.py','exec'))
        self.agent_files=tempfile.TemporaryDirectory(prefix='studio-agent-')
        self.agent_dir='/tmp/aka-'+os.urandom(10).hex()
        files=[]
        for ext,data in [('py',code),('pyc',pyc)]:
            path=Path(self.agent_files.name)/('agent.'+ext)
            path.write_bytes(data)
            files.append(str(path))
        self.agent_hashes=(hashlib.sha256(code).hexdigest(),hashlib.sha256(pyc).hexdigest())
        check=QProcess(self)
        self.preflight=check
        def upload(rc,status):
            if self.connect_cancelled or self.closing or rc:
                self.preflight=None
                self.message('临时目录创建失败或连接已取消')
                return
            copy=QProcess(self)
            self.preflight=copy
            copy.readyReadStandardError.connect(lambda:self.message(bytes(copy.readAllStandardError()).decode(errors='replace')))
            copy.finished.connect(lambda rc,status:self.agent_uploaded(rc,args))
            copy.start('scp',['-O','-P',args[2]]+args[3:-1]+files+[args[-1]+':'+self.agent_dir+'/'])
        check.finished.connect(upload)
        self.connection.setText('●  正在同步控制程序…')
        check.start('ssh',args+['umask 077; mkdir '+self.agent_dir])

    def agent_uploaded(self,rc,args):
        self.agent_files.cleanup()
        self.preflight=None
        if self.connect_cancelled or self.closing:return
        if rc:
            self.connection.setText('●  控制程序传输失败')
            return
        self.pending.clear();self.frame_times.clear();self.proc=QProcess(self)
        self.binary_frame=None
        self.proc.readyReadStandardOutput.connect(self.read_agent)
        self.proc.readyReadStandardError.connect(lambda:self.message(bytes(self.proc.readAllStandardError()).decode(errors='replace')) if self.proc else None)
        self.proc.finished.connect(self.disconnected)
        self.proc.errorOccurred.connect(lambda e:self.message('SSH process: '+str(e)))
        remote = """umask 077
worker=%s
if test -f "$worker"; then chmod 700 "$worker" || exit 1; fi
d=%s
trap 'rm -f "$d/agent.py" "$d/agent.pyc"; rmdir "$d"' EXIT
cd "$d" || exit 1
echo '%s  agent.py' | sha256sum -c - >/dev/null || exit 1
echo '%s  agent.pyc' | sha256sum -c - >/dev/null || exit 1
if test "$(python3 -c 'import sys;print(sys.implementation.cache_tag)')" = %s; then
    python3 -u agent.pyc "$worker"
else
    python3 -u agent.py "$worker"
fi""" % (self.worker_remote,self.agent_dir,*self.agent_hashes,shlex.quote(sys.implementation.cache_tag))
        self.proc.start('ssh',args+[remote]);self.connection.setText('●  正在连接…')

    def read_agent(self,source=None,video_channel=False):
        source=source or self.proc
        if source is None or (video_channel and source is not self.video_proc):return
        state=self.video_state if video_channel else self
        state.pending.extend(bytes(source.readAllStandardOutput()))
        newest=None
        while True:
            if state.binary_frame is not None:
                length=state.binary_frame['length']
                if len(state.pending)<length:break
                data=state.binary_frame;data['jpeg_bytes']=bytes(state.pending[:length])
                del state.pending[:length];state.binary_frame=None;newest=data;continue
            if b'\n' not in state.pending:break
            line,_,rest=state.pending.partition(b'\n');state.pending=bytearray(rest)
            try:data=json.loads(line)
            except Exception:self.message(line.decode(errors='replace'));continue
            kind=data.get('type');text=data.get('text','')
            if kind=='pong':
                seq=data.get('seq')
                if self.handshake and seq==self.handshake[0]:
                    _,identity=self.handshake
                    self.direct_video=identity.lower().startswith("starry")
                    self.handshake=None
                    self.ready=True
                    self.quick.setText('管理设备')
                    self.connection.setText('●  SSH 已连接\n'+identity)
                    self.message(identity+' · 双向通信正常')
                elif self.mission_probe and seq==self.mission_probe and self.mission_mode:
                    self.mission_probe=None
                    self.mission_sent=True
                    self.mission_ack=False
                    self.mission_dispatch_time=time.monotonic()
                    self.mission_status.setText('等待板端确认任务…')
                    self.send(cmd='mission',mode=self.mission_mode,area=self.stop_area.value(),
                              center=self.aim_x.value(),seq=seq)
            elif kind=='mission':
                self.mission_ack=True
                self.mission_progress=time.monotonic()
                self.message(text)
                if data.get('done'):self.finish_mission(text)
                else:self.mission_status.setText(text)
            elif kind=='arm':
                self.message(text)
                if hasattr(self,'position_notes'):
                    self.position_notes.append(text)
                    self.port_note.setText('    /    '.join(self.position_notes[-3:]))
            elif kind=='manual_ready':
                if data.get('epoch')==self.manual_epoch:
                    self.manual_ready=True
                    self.control_status.setText('手动控制就绪 · 识别已暂停' if data.get('active') else '手动控制已停用 · 识别恢复')
            elif kind=='video_channel':
                if not video_channel and self.video_token and data.get('seq')==self.video_token:self.open_video_channel(data.get('path',''))
            elif kind=='control_ack':
                sent=self.control_sent.pop(data.get('seq'),None)
                if sent:self.control_status.setText('控制确认往返 %.0f ms · 不含机械运动时间'%((time.monotonic()-sent)*1000))
            elif kind=='joint_position':
                self.joint_feedback=getattr(self,'joint_feedback',{})
                self.joint_feedback[data['id']]=data['pulse']
                self.control_status.setText('关节回读 · '+' / '.join('%s %s'%(name,self.joint_feedback.get(i,'—')) for i,name in enumerate(('大臂','中臂','夹爪'))))
            elif kind=='hello':
                if video_channel:source.write((json.dumps(self.video_request)+'\n').encode())
                else:
                    seq=os.urandom(12).hex()
                    self.handshake=(seq,text)
                    self.connection.setText('●  正在验证控制回包…')
                    source.write((json.dumps(dict(cmd='ping',seq=seq))+'\n').encode())
                    QTimer.singleShot(6000,lambda:self.verify_connection(source,seq))
            elif kind=='frame':
                if 'length' in data:
                    if not 4<=data['length']<=2*1024*1024:
                        self.message('无效画面长度');self.disconnect();return
                    state.binary_frame=data
                else:newest=data
            elif kind=='error':
                if hasattr(self,'position_notes') and len(self.position_notes)<3:
                    self.port_note.setText(text)
                    del self.position_notes
                self.message('错误 · '+text)
                if (self.video_token or self.direct_stream) and text.startswith(('Video:', 'Stop existing video')):
                    self.video_failed(text)
                if self.vector:self.stop_drive()
                if self.arm_held:self.stop_arm()
            elif kind!='ack':self.message(text)
        if newest and (not newest.get('stream') or newest['stream']==self.direct_stream):
            self.display_frame(newest)

    def display_frame(self,data):
        pix=QPixmap()
        raw=data['jpeg_bytes'] if 'jpeg_bytes' in data else base64.b64decode(data['jpeg'])
        if not pix.loadFromData(raw):return
        self.video_token=None
        if self.mission_mode and not self.mission_sent and not self.mission_probe:
            self.dispatch_mission()
        age=data.get('detect_age')
        if age is not None and age<2 and data.get('boxes'):
            painter=QPainter(pix);painter.setPen(QPen(QColor('#30d158'),2))
            for box in data['boxes']:
                x=round(box['cx']-box['w']/2);y=round(box['cy']-box['h']/2)
                painter.drawRect(x,y,round(box['w']),round(box['h']))
                painter.drawText(x,max(16,y-5),'网球 %.2f'%box['score'])
            painter.end()
        self.pix=pix;self.paint_frame();now=time.monotonic();self.last_frame=now
        self.frame_times.append(now)
        while self.frame_times and now-self.frame_times[0]>3:self.frame_times.popleft()
        fps=(len(self.frame_times)-1)/(now-self.frame_times[0]) if len(self.frame_times)>1 else 0
        status='%.1f FPS · %d × %d'%(fps,pix.width(),pix.height())
        if data.get('detect_paused'):
            status+=' · 识别暂停 / 控制优先'
        elif self.detect.isChecked():
            status+=(' · 识别采样 %.1f 秒前 / %s ms'%(age,data.get('infer_ms')) if age is not None else ' · 模型加载中')
        self.frame_status.setText(status)
        self.frame_status.setToolTip(status)
        if now-self.last_frame_log>3:
            self.message(data.get('text','实时预览')+' · '+status);self.last_frame_log=now

    def verify_connection(self,process,seq):
        if process is self.proc and self.handshake and seq==self.handshake[0]:
            self.handshake=None
            self.message('SSH 已启动但板端没有响应检测请求，请重新连接 SSH')
            process.kill()

    def send(self,**data):
        if self.proc and self.ready:self.proc.write((json.dumps(data)+'\n').encode());return True
        self.message('请先连接 SSH');return False
    def disconnected(self,*args):
        self.handshake=None
        self.ready=False
        self.stop_video()
        self.quick.setText('连接设备')
        self.keys.clear();self.arm_held.clear()
        self.arm_keys.setChecked(False);self.preview_enable.setChecked(False)
        self.ready=False;self.proc=None;self.vector=None;self.drive_timer.stop();self.enable.blockSignals(True);self.enable.setChecked(False);self.enable.blockSignals(False);self.connection.setText('●  未连接');self.message('SSH 连接已结束')
    def disconnect(self):
        self.connect_cancelled=True
        if self.preflight:self.preflight.kill()
        self.stop_video()
        if self.proc:self.stop_drive();self.stop_arm();self.proc.closeWriteChannel();QTimer.singleShot(1500,lambda p=self.proc:p.kill() if self.proc is p else None)
    def kill_agent(self):
        if self.proc:self.proc.kill()
    def begin_mission(self, mode):
        if not self.ready:
            self.message('请先连接 SSH')
            return
        if self.mission_mode:
            return
        if self.enable.isChecked() or self.arm_keys.isChecked():
            self.message('请取消手动底盘和机械臂控制后再启动')
            return
        prompt={
            'release':'请确认球已有支撑或位于桶口上方，夹爪周围无人。立即松爪？',
            'trial':'请移走球、清空机械臂行程，确认无异常发热或异响。预备位将下探再回升，抓球位将直接回升。首步使用反馈补偿，请勿手托。开始空载自检？',
            'cycle':'小车将自动行驶、下探、夹球并回升。确认场地平整开阔，人员已离开运动范围？',
        }
        if mode in prompt and QMessageBox.question(self,'确认操作',prompt[mode],QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
        if mode in ('cycle','follow','grab') and (self.video_proc or self.video_starting or self.direct_stream) and not self.video_request.get('detect'):
            self.message('请停止未启用识别的画面，再启动全流程')
            return
        self.mission_mode = mode
        self.mission_sent = False
        self.mission_started = time.monotonic()
        self.mission_status.setText('等待实时画面…')
        for control in self.mission_controls:
            control.setEnabled(False)
        self.mission_stop.setEnabled(True)
        self.mission_timer.start()
        if mode not in ('cycle','follow','grab'):
            self.dispatch_mission()
        elif not self.video_proc and not self.video_starting and not self.direct_stream:
            self.detect.setChecked(True)
            self.start_video()

    def dispatch_mission(self):
        self.mission_probe=os.urandom(12).hex()
        self.mission_dispatch_time=time.monotonic()
        self.mission_status.setText('正在确认控制连接…')
        self.send(cmd='ping',seq=self.mission_probe)

    def mission_tick(self):
        if not self.ready:
            self.finish_mission('连接中断')
        elif self.mission_probe and time.monotonic()-self.mission_dispatch_time>4:
            self.message('控制通道无响应，未下发任务，请重新连接 SSH')
            self.finish_mission('控制通道无响应，未下发任务，请重新连接 SSH')
        elif self.mission_sent and not self.mission_ack and time.monotonic()-self.mission_dispatch_time>4:
            self.cancel_mission()
            self.message('任务未收到板端确认，已请求停止，请检查设备并重连 SSH')
            self.mission_status.setText('任务未确认，已请求停止，请重连 SSH')
        elif self.mission_sent and self.mission_ack and time.monotonic()-self.mission_progress>12:
            self.cancel_mission()
            self.message('超过 12 秒未收到任务进度，已请求停止，请检查设备')
            self.mission_status.setText('任务进度超时，已请求停止')
        elif time.monotonic()-self.mission_started > ((170 if self.mission_mode=='cycle' else 110) if self.mission_sent else 12):
            self.cancel_mission()
        elif self.mission_sent:
            self.send(cmd='mission_beat')

    def cancel_mission(self):
        if not self.mission_mode:
            return
        if self.ready and self.mission_sent:
            self.send(cmd='mission_stop')
        self.finish_mission('已请求停止，等待板端回报' if self.mission_sent else '已取消')

    def finish_mission(self, text):
        self.mission_probe=None
        self.mission_timer.stop()
        self.mission_mode = None
        self.mission_sent = False
        self.mission_status.setText(text)
        for control in self.mission_controls:
            control.setEnabled(True)
        self.mission_stop.setEnabled(False)

    def start_video(self):
        if not self.ready:self.message('请先连接 SSH');return
        if self.video_token:
            self.message(self.frame_status.text())
            return
        if self.video_proc or self.direct_stream:
            self.message('已有视频进程，请先停止画面')
            return
        if self.mission_mode and self.mission_mode not in ('cycle','grab','follow'):
            self.message('机械臂任务期间不能启动视频')
            return
        self.frame_times.clear();self.last_frame=0
        self.video_request=dict(cmd='video',root=self.root.text(),detect=self.detect.isChecked(),
                                fps=int(self.video_fps.currentText().split()[0]),binary=True,inference_hz=4 if self.mission_mode else 2)
        self.video_starting=True
        self.video_token=os.urandom(12).hex()
        self.video_since=time.monotonic()
        if self.direct_video:
            self.video_starting=False
            self.direct_stream=self.video_token
            self.video_request.update(fps=min(5,self.video_request['fps']),stream=self.direct_stream)
            self.frame_status.setText('StarryOS 直传 · 等待相机首帧…')
            self.send(**self.video_request)
            return
        self.send(cmd='video_channel',seq=self.video_token)
        self.frame_status.setText('等待板端创建视频管道…')

    def open_video_channel(self,path):
        if not self.video_starting:return
        self.video_starting=False
        if not re.fullmatch(r'/tmp/aka-video-[A-Za-z0-9_-]+/frames\.fifo',path):
            self.video_failed('无效的视频通道路径');return
        self.frame_status.setText('视频管道已创建，等待相机首帧…')
        self.video_since=time.monotonic()
        self.video_state=SimpleNamespace(pending=bytearray(),binary_frame=None)
        process=QProcess(self);self.video_proc=process
        request=dict(self.video_request)
        process.readyReadStandardOutput.connect(lambda:self.read_agent(process,True))
        process.readyReadStandardError.connect(lambda:self.message(bytes(process.readAllStandardError()).decode(errors='replace')))
        process.finished.connect(lambda *args:self.video_finished(process))
        process.errorOccurred.connect(lambda error:self.video_failed('视频 SSH 启动失败 · '+process.errorString())
                                      if self.video_proc is process and error==QProcess.FailedToStart else None)
        process.started.connect(lambda:self.send(**request) if self.video_proc is process else None)
        process.start('ssh',self.ssh_args()+['cat '+shlex.quote(path)])

    def video_failed(self,reason):
        self.stop_video()
        self.frame_status.setText(reason)
        self.message(reason)

    def video_finished(self,process):
        if self.video_proc is not process:return
        self.video_proc=None
        if self.ready:self.send(cmd='video_stop')
        self.cancel_mission()
        reason='视频 SSH 已退出，未收到首帧' if self.video_token else '视频通道已停止'
        self.video_token=None
        self.last_frame=0
        self.clear_frame()
        self.frame_status.setText(reason)
        self.message(reason)

    def stop_video(self):
        self.cancel_mission()
        self.video_starting=False
        self.video_token=None
        self.last_frame=0
        if self.direct_stream:
            self.direct_stream=None
            if self.ready:self.send(cmd='video_stop')
        process=self.video_proc
        self.video_proc=None
        self.clear_frame()
        self.frame_status.setText('视频已停止')
        if process:
            if self.ready:self.send(cmd='video_stop')
            process.closeWriteChannel()
            QTimer.singleShot(2500,lambda:process.kill() if process.state()!=QProcess.NotRunning else None)

    def clear_frame(self):
        self.pix=None
        self.image.setPixmap(None)
        if self.orbit:self.orbit.screen_view.setPixmap(None)

    def paint_frame(self):
        if self.pix:self.image.setPixmap(self.pix)
        if self.round_mode:self.orbit.screen_view.setPixmap(self.pix)

    def frame_age(self):
        if self.round_mode:self.orbit.refresh()
        if self.video_token and time.monotonic()-self.video_since>(6 if self.video_starting else 12):
            self.video_failed('视频管道未响应，请重连 SSH' if self.video_starting else '相机首帧超时，请重新打开画面')
            return
        if self.last_frame and time.monotonic()-self.last_frame>3:
            self.frame_status.setText('画面已过期 · 最后更新 %.0f 秒前'%(time.monotonic()-self.last_frame))
            if self.pix:
                self.clear_frame()
    def sync_manual_priority(self):
        if not self.ready:return
        active=self.enable.isChecked() or self.arm_keys.isChecked()
        self.manual_epoch+=1;self.manual_ready=not active
        self.keys.clear();self.arm_held.clear();self.vector=None;self.drive_timer.stop()
        self.drive_tick()
        self.send(cmd='manual_priority',enabled=active,epoch=self.manual_epoch)
        if active:self.control_status.setText('正在暂停识别，等待手动控制就绪…')

    def arm_mode_changed(self,enabled):
        if not enabled:self.stop_arm()
        if hasattr(self,'drive_timer'):self.sync_manual_priority()

    def enable_drive(self,v):
        if v:
            if not self.send(cmd='enable'):self.enable.setChecked(False);return
        else:
            self.stop_drive()
            if self.ready:self.send(cmd='disable')
        self.sync_manual_priority()

    def disable_drive(self):
        self.enable.setChecked(False)
        self.stop_drive()
    def eventFilter(self,obj,event):
        if event.type() in (QEvent.KeyPress,QEvent.KeyRelease) and event.key() in tuple(ord(k) for k in 'WASDUIOKJL'):
            key=chr(event.key());held=self.arm_held if key in ARM_MAPPING else self.keys
            if event.type()==QEvent.KeyRelease and key in held:
                if not event.isAutoRepeat():self.set_held(key,False)
                return True
            # Use the event recipient for direct checkbox input. Propagated
            # text-entry events must never be interpreted as motion.
            focus=obj if obj is self.enable else QApplication.focusWidget()
            allowed=self.arm_keys.isChecked() if key in ARM_MAPPING else self.enable.isChecked()
            if (allowed and self.isActiveWindow()
                    and not isinstance(focus,(QLineEdit,QPlainTextEdit,QSpinBox,QComboBox))):
                if event.type()==QEvent.KeyPress and not event.isAutoRepeat():self.set_held(key,True)
                return True
        return super().eventFilter(obj,event)

    def update_keys(self):
        vector=mix_keys(self.keys,self.speed.value())
        self.vector=vector if vector!=(0,0) and self.enable.isChecked() else None
        self.drive_tick()
        if self.vector or self.arm_held:self.drive_timer.start()
        else:self.drive_timer.stop()

    def begin_drive(self,l,r):
        if not self.enable.isChecked():return
        self.vector=(l*self.speed.value(),r*self.speed.value());self.drive_tick();self.drive_timer.start()

    def drive_tick(self):
        if not self.ready:return
        self.control_seq+=1;seq=self.control_seq
        self.control_sent[seq]=time.monotonic()
        if len(self.control_sent)>100:self.control_sent.pop(next(iter(self.control_sent)))
        left,right=self.vector or (0,0)
        self.send(cmd='control',left=left,right=right,
                  joints=arm_directions(self.arm_held) if self.arm_keys.isChecked() else [0,0,0],
                  speed=self.arm_step.value(),seq=seq)

    def stop_arm(self):
        self.arm_held.clear()
        for key in ARM_MAPPING:
            for cap in self.caps.get(key,[]):cap.setDown(False);cap.update()
        if hasattr(self,'drive_timer'):
            self.drive_tick()
            if not self.vector:self.drive_timer.stop()

    def stop_drive(self,clear_keys=True):
        if clear_keys:self.keys.clear()
        self.vector=None
        for key in 'WASD':
            for cap in self.caps.get(key,[]):cap.setDown(False);cap.update()
        if hasattr(self,'drive_timer'):
            self.drive_tick()
            if not self.arm_held:self.drive_timer.stop()

    def stop_all(self):
        self.cancel_mission()
        self.arm_keys.setChecked(False);self.stop_arm();self.disable_drive()

    def changeEvent(self,e):
        super().changeEvent(e)
        if e.type()==e.Type.ActivationChange and not self.isActiveWindow() and hasattr(self,'drive_timer'):
            self.stop_drive();self.stop_arm()
    def move_arm(self,joint=0,pulse=1500,duration=2000):
        if self.mission_mode:return
        if not self.ready:self.message('请先连接 SSH');return
        if joint==2:pulse=max(GRIPPER_CLOSE_PULSE,min(GRIPPER_OPEN_PULSE,pulse))
        self.send(cmd='arm_move',id=joint,pulse=pulse,ms=duration)

    def prepare_boot(self,index):
        if index==0:return
        if self.boot_job and self.boot_job.isRunning():
            self.message('启动监听已运行，请先取消');return
        if not self.com.currentText():self.fail('请先接入主控 COM11 调试串口');return
        try:
            from boot_control import BootWorker
            with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as probe:
                probe.connect((self.host.text(),9));client_ip=probe.getsockname()[0]
            self.disable_drive();self.disconnect();self.close_serial()
            job=BootWorker(self.com.currentText(),self.boot_selector.itemText(index),
                           self.host.text(),client_ip,HERE,self)
            self.boot_job=job
            job.message.connect(self.boot_message)
            job.failed.connect(lambda text:(self.boot_status.setText('启动未完成'),self.message(text)))
            job.ready.connect(self.boot_ready)
            job.finished.connect(lambda:(self.boot_cancel.setVisible(False),self.boot_selector.setEnabled(True)))
            self.boot_selector.setEnabled(False);self.boot_cancel.setVisible(True);job.start()
        except Exception as error:self.fail(str(error))

    def boot_message(self,text):
        self.boot_status.setText(text);self.message(text)

    def cancel_boot(self):
        if self.boot_job:self.boot_job.cancel.set()

    def boot_ready(self,result):
        self.host.setText(result['host']);self.port.setValue(result['port'])
        self.boot_message('已启动 '+result['system']+' · SSH '+str(result['port']))
        QTimer.singleShot(1200,self.connect_ssh)

    def refresh_ports(self):
        from serial.tools import list_ports
        self.com.clear();self.com.addItems([p.device for p in list_ports.comports()])
    def open_serial(self):
        try:
            import serial
            self.close_serial();self.serial=serial.Serial(port=None,baudrate=115200,timeout=0,write_timeout=1);self.serial.dtr=False;self.serial.rts=False;self.serial.port=self.com.currentText();self.serial.open();self.serial_timer.start();self.message('串口已打开 '+self.serial.port);self.term_mode.setCurrentIndex(1);self.nav.setCurrentRow(4)
        except Exception as e:self.fail(str(e))
    def close_serial(self):
        self.serial_timer.stop()
        if self.serial:self.serial.close();self.serial=None
    def read_serial(self):
        if self.serial:
            try:
                data=self.serial.read(min(self.serial.in_waiting,65536))
                if data:self.console.insertPlainText(data.decode(errors='replace'));self.console.ensureCursorVisible()
            except Exception as e:self.message(str(e));self.close_serial()
    def open_shell(self):
        if self.terminal:return
        try:args=self.ssh_args()
        except Exception as e:self.fail(str(e));return
        self.terminal=QProcess(self);self.terminal.setProcessChannelMode(QProcess.MergedChannels)
        self.terminal.readyReadStandardOutput.connect(lambda:self.console.insertPlainText(bytes(self.terminal.readAllStandardOutput()).decode(errors='replace')) if self.terminal else None)
        self.terminal.finished.connect(lambda *a:setattr(self,'terminal',None));self.terminal.start('ssh',args+['/bin/sh -i']);self.term_mode.setCurrentIndex(0)
    def run_command(self):
        text=self.command.text();self.command.clear()
        if self.term_mode.currentIndex()==1:
            if not self.serial:self.message('请先打开串口');return
            try:self.serial.write((text+'\n').encode())
            except Exception as e:self.fail(str(e))
        elif self.terminal:self.terminal.write((text+'\n').encode())
        else:self.message('请先打开 SSH Shell')
    def apply_profile(self,text):
        d=decode_profile(text);self.host.setText(d['host']);self.port.setValue(int(d.get('port',22)));self.user.setText(d.get('user','root'))
        if 'root' in d:self.root.setText(d['root'])
        self.qr_status.setText('已导入 '+d['host']+' · 请核对后点击连接 SSH')
    def import_profile(self):
        file,_=QFileDialog.getOpenFileName(self,'选择连接配置或二维码图片','','配置 / 二维码 (*.json *.png *.jpg *.jpeg)')
        if not file:return
        try:
            if file.endswith('.json'):text=Path(file).read_text(encoding='utf-8')
            else:
                import cv2,numpy as np
                img=cv2.imdecode(np.fromfile(file,dtype=np.uint8),cv2.IMREAD_COLOR);text,_,_=cv2.QRCodeDetector().detectAndDecode(img)
            if not text:raise ValueError('未识别到二维码')
            self.apply_profile(text)
        except Exception as e:self.fail(str(e))
    def scan_camera(self):
        import cv2
        if self.camera:return
        self.camera=cv2.VideoCapture(0)
        if not self.camera.isOpened():self.camera.release();self.camera=None;self.fail('无法打开电脑摄像头，请使用图片导入');return
        self.scan_end=time.monotonic()+20;self.scanner=QTimer(self);self.scanner.setInterval(150);self.scanner.timeout.connect(self.scan_tick);self.scanner.start();self.qr_status.setText('正在使用电脑摄像头扫码（20 秒）…')
    def scan_tick(self):
        import cv2
        ok,img=self.camera.read();text=''
        if ok:text,_,_=cv2.QRCodeDetector().detectAndDecode(img)
        if text or time.monotonic()>self.scan_end:
            self.scanner.stop();self.camera.release();self.camera=None
            try:
                if not text:raise ValueError('扫码超时，请使用二维码图片导入')
                self.apply_profile(text)
            except Exception as e:self.fail(str(e))
    def closeEvent(self,event):
        self.cancel_mission()
        self.save_connection_settings()
        self.closing=True;self.connect_cancelled=True
        if self.boot_job and self.boot_job.isRunning():
            self.boot_job.cancel.set()
            if not self.boot_job.wait(3000):event.ignore();return
        if self.preflight:self.preflight.kill();self.preflight.waitForFinished(1500)
        QApplication.instance().removeEventFilter(self)
        self.stop_drive();self.stop_arm();self.close_serial()
        if self.camera:self.camera.release()
        video_process=self.video_proc
        self.stop_video()
        if video_process and not video_process.waitForFinished(2000):video_process.kill();video_process.waitForFinished(500)
        terminal, process = self.terminal, self.proc
        if terminal:terminal.kill();terminal.waitForFinished(1500)
        if process:
            process.closeWriteChannel()
            if not process.waitForFinished(1800):
                process.kill();process.waitForFinished(1000)
        event.accept()


if __name__=='__main__':
    if sys.platform=='win32':
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('QClab.AKAStudio')
    app=QApplication(sys.argv)
    app.setWindowIcon(QIcon(str(HERE/'logo.ico')))
    app.setStyle('Fusion')
    for font in ('C:/Windows/Fonts/msyh.ttc','C:/Windows/Fonts/msyhbd.ttc'):
        if Path(font).exists():QFontDatabase.addApplicationFont(font)
    app.setFont(QFont('Microsoft YaHei UI',10));window=Window();window.show()
    if '--ui-check' in sys.argv:
        def verify_build():
            directory=Path(sys.argv[sys.argv.index('--ui-check')+1])
            directory.mkdir(exist_ok=True,parents=True)
            # Isolate theme and connection preferences during design checks.
            window.settings=QSettings(str(directory/'preview.ini'),QSettings.IniFormat)
            window.resize(1280,800)
            def capture(name):
                if window.transition:window.transition.setCurrentTime(175)
                app.processEvents()
                pix=window.grab()
                if window.round_mode:
                    from PySide6.QtGui import QBitmap
                    mask=QBitmap(pix.size())
                    mask.clear()
                    painter=QPainter(mask)
                    painter.setBrush(Qt.color1)
                    painter.setPen(Qt.NoPen)
                    painter.drawEllipse(mask.rect())
                    painter.end()
                    pix.setMask(mask)
                if not pix.save(str(directory/(name+'.png'))):raise OSError(name)
            try:
                window.theme_selector.setCurrentIndex(0)
                capture('console')
                window.nav.setCurrentRow(3)
                window.explorer.modules.setCurrentRow(5)
                capture('structure')
                if not window.explorer.view.surface or window.explorer.reference.pixmap().isNull():
                    raise RuntimeError('Model or reference unavailable')
                window.explorer.reset()
                window.explorer.view.phase=3.7
                capture('pickup')
                window.nav.setCurrentRow(0)
                window.set_round(True)
                window.orbit.fx.setCurrentTime(330)
                capture('orbit')
                window.orbit.toggle_theme()
                window.orbit.toggle_manual()
                capture('manual')
                window.set_round(False)
                capture('light')
            except Exception as error:
                (directory/'error.txt').write_text(repr(error),encoding='utf8')
                window.close()
                app.exit(1)
                return
            window.close()
            app.quit()
        QTimer.singleShot(20,verify_build)
    elif '--smoke-test' in sys.argv:
        def finish_smoke():
            for i in range(5):window.nav.setCurrentRow(i);app.processEvents()
            window.nav.setCurrentRow(0);app.processEvents()
            if window.transition:window.transition.setCurrentTime(175)
            window.grab().save(str(Path(sys.argv[sys.argv.index('--smoke-test')+1])))
            window.close();app.quit()
        QTimer.singleShot(500,finish_smoke)
    sys.exit(app.exec())
