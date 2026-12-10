"""AKA Studio — Windows Qt desktop console."""
import base64
from collections import deque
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
    QFileDialog, QMessageBox, QSplitter, QGroupBox)

HERE = Path(getattr(sys, '_MEIPASS', Path(__file__).parent))
WORK = Path(os.environ.get('AKA_STUDIO_HOME', str(Path.home()/'.aka-studio')))


def mix_keys(keys, speed):
    forward = int('W' in keys) - int('S' in keys)
    turn = int('D' in keys) - int('A' in keys)
    gain = .5 if forward else 1
    left, right = forward + turn * gain, forward - turn * gain
    scale = max(1, abs(left), abs(right))
    return round(left * speed / scale), round(right * speed / scale)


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
        self.setWindowTitle('AKA Studio · Robot Console')
        self.setWindowIcon(QIcon(str(HERE / 'logo.ico')))
        self.resize(1220, 810)
        self.settings = QSettings('QClab', 'AKA Studio')
        self.settings_timer = QTimer(self)
        self.settings_timer.setSingleShot(True)
        self.settings_timer.setInterval(250)
        self.settings_timer.timeout.connect(self.save_connection_settings)
        self.proc = None; self.terminal = None; self.serial = None
        self.preflight = None; self.connect_cancelled = False; self.closing = False
        self.boot_job = None; self.worker_remote = ''
        self.pending = bytearray(); self.ready = False; self.vector = None
        self.binary_frame = None
        self.camera = None; self.scanner = None; self.pix = None
        self.keys = set()
        self.frame_times = deque(maxlen=120); self.last_frame_log = 0
        shell = QWidget(); self.setCentralWidget(shell)
        layout = QHBoxLayout(shell); layout.setContentsMargins(0, 0, 0, 0); layout.setSpacing(0)
        side = QWidget(); side.setObjectName('sidebar'); side.setFixedWidth(215)
        sl = QVBoxLayout(side); sl.setContentsMargins(24, 30, 24, 22)
        logo = QLabel('AKA Studio'); logo.setObjectName('brand'); sl.addWidget(logo)
        subtitle = QLabel('机器人工作空间'); subtitle.setObjectName('muted'); sl.addWidget(subtitle)
        sl.addSpacing(28)
        self.nav = QListWidget(); self.nav.addItems(['总览与画面', '连接设备', '运动控制', '系统终端'])
        sl.addWidget(self.nav); sl.addStretch()
        self.connection = QLabel('●  未连接'); self.connection.setWordWrap(True); sl.addWidget(self.connection)
        self.boot_selector = QComboBox(); self.boot_selector.addItems(['选择下次启动系统…','厂商 Linux','StarryOS'])
        self.boot_selector.activated.connect(self.prepare_boot); sl.addWidget(self.boot_selector)
        self.boot_status = QLabel('选择系统后手动断电、上电'); self.boot_status.setWordWrap(True); sl.addWidget(self.boot_status)
        self.boot_cancel = QPushButton('取消启动监听'); self.boot_cancel.clicked.connect(self.cancel_boot)
        self.boot_cancel.setVisible(False); sl.addWidget(self.boot_cancel)
        sl.addWidget(QLabel('AKA-00 / SG2002'))
        layout.addWidget(side)
        right = QWidget(); rl = QVBoxLayout(right); rl.setContentsMargins(32, 26, 32, 22)
        top = QHBoxLayout(); self.heading = QLabel('总览与画面'); self.heading.setObjectName('heading'); top.addWidget(self.heading); top.addStretch()
        emergency = QPushButton('■  停止底盘'); emergency.setObjectName('stop'); emergency.clicked.connect(self.disable_drive); top.addWidget(emergency); rl.addLayout(top)
        self.pages = QStackedWidget(); rl.addWidget(self.pages)
        self.make_overview(); self.make_connection(); self.make_control(); self.make_terminal()
        self.nav.currentRowChanged.connect(self.select_page); self.nav.setCurrentRow(0)
        layout.addWidget(right)
        self.drive_timer = QTimer(self); self.drive_timer.setInterval(120); self.drive_timer.timeout.connect(self.drive_tick)
        QApplication.instance().installEventFilter(self)
        self.serial_timer = QTimer(self); self.serial_timer.setInterval(60); self.serial_timer.timeout.connect(self.read_serial); self.serial_timer.start()
        self.last_frame = 0
        self.stale_timer = QTimer(self); self.stale_timer.setInterval(1000); self.stale_timer.timeout.connect(self.frame_age); self.stale_timer.start()
        self.setStyleSheet('''
        QMainWindow,QWidget {background:#f5f5f7;color:#1d1d1f;font-family:"Microsoft YaHei UI";font-size:14px;}
        #sidebar {background:#eaeaf0;border-right:1px solid #dedee5;}
        #brand {font-size:21px;font-weight:650;background:transparent;} #heading {font-size:29px;font-weight:650;}
        #muted {color:#757580;} QListWidget {border:0;background:transparent;outline:0;}
        QListWidget::item {padding:13px 10px;margin:3px 0;border-radius:9px;}
        QListWidget::item:selected {background:#d9e7fc;color:#0066cc;}
        QGroupBox {background:white;border:1px solid #e3e3e8;border-radius:14px;margin-top:16px;padding:20px 16px 12px;}
        QGroupBox::title {subcontrol-origin:margin;left:16px;padding:0 6px;}
        QPushButton {background:#e9e9ee;border:0;border-radius:9px;padding:10px 16px;}
        QPushButton:hover {background:#dadae2;} QPushButton:pressed {background:#bed7fa;}
        QPushButton:disabled {color:#999;background:#ededf1;}
        #primary {background:#007aff;color:white;} #stop {background:#ffebe9;color:#c42620;font-weight:600;}
        QLineEdit,QComboBox,QSpinBox {background:white;border:1px solid #d6d6df;border-radius:7px;padding:8px;}
        QPlainTextEdit {background:#202127;color:#d9e2ee;border:0;border-radius:10px;font-family:Consolas;font-size:12px;}
        QCheckBox {background:transparent;} QLabel {background:transparent;}
        ''')

    def page(self):
        w = QWidget(); box = QVBoxLayout(w); box.setContentsMargins(0, 16, 0, 0); box.setSpacing(14); self.pages.addWidget(w); return box

    def button(self, text, handler, primary=False):
        b = QPushButton(text); b.clicked.connect(handler)
        if primary: b.setObjectName('primary')
        return b

    def make_overview(self):
        b = self.page()
        b.addWidget(QLabel('实时感知，让每一步都有反馈。'))
        self.image = QLabel('连接小车，开启实时画面'); self.image.setAlignment(Qt.AlignCenter)
        self.image.setMinimumSize(480, 310); self.image.setStyleSheet('background:#e8e9ee;border-radius:16px;color:#7b7d87;font-size:20px;')
        b.addWidget(self.image, 1)
        row = QHBoxLayout(); self.detect = QCheckBox('板端 TPU 识别叠加'); self.detect.setChecked(True); row.addWidget(self.detect)
        self.video_fps = QComboBox(); self.video_fps.addItems(['5 FPS','10 FPS','15 FPS','20 FPS']); self.video_fps.setCurrentIndex(2)
        row.addWidget(self.video_fps)
        row.addStretch(); row.addWidget(self.button('开启画面', self.start_video, True)); row.addWidget(self.button('停止画面', lambda: self.send(cmd='video_stop'))); b.addLayout(row)
        self.frame_status = QLabel('尚无画面 · 视频仅经 SSH 传输'); b.addWidget(self.frame_status)
        row=QHBoxLayout()
        self.preview_enable=QCheckBox('启用底盘 · WASD');row.addWidget(self.preview_enable)
        self.preview_speed=QSpinBox();self.preview_speed.setRange(15,60);self.preview_speed.setValue(25)
        row.addWidget(QLabel('速度 %'));row.addWidget(self.preview_speed)
        self.arm_keys=QCheckBox('启用机械臂按键');row.addWidget(self.arm_keys)
        self.arm_step=QSpinBox();self.arm_step.setRange(10,100);self.arm_step.setValue(40)
        row.addWidget(QLabel('单步脉宽'));row.addWidget(self.arm_step);row.addStretch();b.addLayout(row)
        b.addWidget(QLabel('底盘：按住 WASD，松开停车  ·  机械臂：I/K → ID 0，O/L → ID 1，U/J → ID 2（每按一次 ±单步）'))
        self.log = QPlainTextEdit(); self.log.setReadOnly(True); self.log.setMaximumBlockCount(600); self.log.setMaximumHeight(145); b.addWidget(self.log)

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
        box = QGroupBox('SSH 连接'); box.setLayout(form); b.addWidget(box)
        row = QHBoxLayout(); row.addWidget(self.button('连接 SSH',self.connect_ssh,True)); row.addWidget(self.button('断开',self.disconnect)); row.addWidget(self.button('导入配置 / 二维码图片',self.import_profile)); row.addWidget(self.button('摄像头扫码',self.scan_camera)); b.addLayout(row)
        self.qr_status=QLabel('二维码格式：aka00://172.20.10.2:22?user=root\n配置只填入地址，不自动连接或执行指令。'); self.qr_status.setWordWrap(True); b.addWidget(self.qr_status)
        row = QHBoxLayout(); self.com = QComboBox(); self.refresh_ports(); row.addWidget(self.com)
        row.addWidget(self.button('刷新串口',self.refresh_ports)); row.addWidget(self.button('打开串口',self.open_serial)); row.addWidget(self.button('关闭串口',self.close_serial)); b.addLayout(row)
        note=QLabel('串口：115200 / 8N1，DTR、RTS 关闭。用于主控登录、配网与启动日志。\nSSH 连接后仅部署临时代理，不会自动启动视频或执行动作。首次主机信任请在系统 SSH 终端核对指纹。'); note.setWordWrap(True); b.addWidget(note); b.addStretch()

    def make_control(self):
        b=self.page(); b.addWidget(QLabel('按住 W/S 前进或后退，A/D 转向，可组合联动。松开停车，保持启用。'))
        self.enable = QCheckBox('启用底盘控制（取消勾选后停用）'); self.enable.toggled.connect(self.enable_drive); b.addWidget(self.enable)
        self.preview_enable.toggled.connect(self.enable.setChecked)
        self.enable.toggled.connect(self.preview_enable.setChecked)
        self.speed=QSpinBox(); self.speed.setRange(15,60); self.speed.setValue(25)
        self.speed.valueChanged.connect(lambda _:self.update_keys() if self.keys else None)
        self.preview_speed.valueChanged.connect(self.speed.setValue)
        self.speed.valueChanged.connect(self.preview_speed.setValue)
        row=QHBoxLayout();row.addWidget(QLabel('速度上限 %'));row.addWidget(self.speed);row.addStretch();b.addLayout(row)
        for buttons in [[('W · 前进',1,1)],[('A · 左转',-1,1),('S · 后退',-1,-1),('D · 右转',1,-1)]]:
            row=QHBoxLayout()
            for name,l,r in buttons:
                key=QPushButton(name);key.setMinimumHeight(58);key.pressed.connect(lambda l=l,r=r:self.begin_drive(l,r));key.released.connect(self.stop_drive);row.addWidget(key)
            b.addLayout(row)
        group=QGroupBox('机械臂 · 单关节'); form=QFormLayout(group)
        self.joint=QSpinBox();self.joint.setRange(0,2)
        self.pulse=QSpinBox();self.pulse.setRange(500,2500);self.pulse.setValue(1500)
        self.duration=QSpinBox();self.duration.setRange(1000,5000);self.duration.setValue(2000)
        form.addRow('舵机 ID',self.joint);form.addRow('目标脉宽（不是角度）',self.pulse);form.addRow('动作时长 ms',self.duration)
        form.addRow(self.button('初始化已验证的 UART2 引脚',lambda:self.send(cmd='arm_uart')))
        form.addRow(self.button('读取三关节位置',lambda:self.send(cmd='arm_read')))
        form.addRow(self.button('执行单关节动作…',self.move_arm));b.addWidget(group)
        hint=QLabel('0 号回位偏差及温度单位尚未解决。界面不提供整臂自动抓取。\nUART2 需按已验证的 A28/A29 复用配置启用，连接不会自动改引脚。');hint.setWordWrap(True);b.addWidget(hint);b.addStretch()

    def make_terminal(self):
        b=self.page();row=QHBoxLayout();self.term_mode=QComboBox();self.term_mode.addItems(['SSH · 当前系统 Shell','串口 · 登录 / U-Boot / 系统启动'])
        row.addWidget(self.term_mode);row.addWidget(self.button('打开 SSH Shell',self.open_shell));b.addLayout(row)
        self.console=QPlainTextEdit();self.console.setReadOnly(True);self.console.setMaximumBlockCount(2000);b.addWidget(self.console,1)
        self.command=QLineEdit();self.command.setPlaceholderText('输入命令，Enter 发送；密码不会保存到配置');self.command.returnPressed.connect(self.run_command)
        self.command.setEchoMode(QLineEdit.Normal);b.addWidget(self.command)
        self.secret=QCheckBox('隐藏输入（密码）');self.secret.toggled.connect(lambda v:self.command.setEchoMode(QLineEdit.Password if v else QLineEdit.Normal));b.addWidget(self.secret)
        hint=QLabel('左下角选择下一次启动的系统，再手动断电、上电。保持 COM11 连接。\nStarryOS 使用已核验镜像及临时启动参数；不保存 U-Boot 环境。SSH Shell 为文本命令通道。');hint.setWordWrap(True);b.addWidget(hint)

    def select_page(self,n):
        if hasattr(self,'drive_timer') and self.pages.currentIndex() in (0,2) and n not in (0,2):self.stop_drive()
        self.pages.setCurrentIndex(n);self.heading.setText(self.nav.item(n).text())
    def message(self,s): self.log.appendPlainText(time.strftime('%H:%M:%S  ')+s)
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
        copy.start('scp',['-P',str(self.port.value())]+args[3:-1]+[str(HERE/'aka-infer-worker'),args[-1]+':'+self.worker_remote])

    def worker_uploaded(self,code,copy):
        if self.preflight is copy:self.preflight=None
        if self.connect_cancelled or self.closing:return
        if code!=0:
            self.connection.setText('●  SSH 连接失败');self.message('推理组件传输失败，请检查地址、端口和密钥');return
        self.launch_agent()

    def launch_agent(self):
        if self.connect_cancelled or self.closing:return
        args=self.ssh_args()
        self.pending.clear();self.frame_times.clear();self.proc=QProcess(self)
        self.binary_frame=None
        self.proc.readyReadStandardOutput.connect(self.read_agent)
        self.proc.readyReadStandardError.connect(lambda:self.message(bytes(self.proc.readAllStandardError()).decode(errors='replace')) if self.proc else None)
        self.proc.finished.connect(self.disconnected)
        self.proc.errorOccurred.connect(lambda e:self.message('SSH process: '+str(e)))
        source=base64.b64encode((HERE/'agent.py').read_bytes()).decode()
        remote="umask 077; if test -f "+self.worker_remote+"; then chmod 700 "+self.worker_remote+" || exit 1; fi; d=$(mktemp -d /tmp/aka-studio.XXXXXX) || exit 1; trap 'rm -f \"$d/agent.py\"; rmdir \"$d\"' EXIT; IFS= read -r code; printf '%s' \"$code\" | base64 -d > \"$d/agent.py\" || exit 1; python3 -u \"$d/agent.py\" "+self.worker_remote
        self.proc.started.connect(lambda:self.proc.write((source+'\n').encode()) if self.proc else None)
        self.proc.start('ssh',args+[remote]);self.connection.setText('●  正在连接…')

    def read_agent(self):
        self.pending.extend(bytes(self.proc.readAllStandardOutput()))
        newest=None
        while True:
            if self.binary_frame is not None:
                length=self.binary_frame['length']
                if len(self.pending)<length:break
                data=self.binary_frame;data['jpeg_bytes']=bytes(self.pending[:length])
                del self.pending[:length];self.binary_frame=None;newest=data;continue
            if b'\n' not in self.pending:break
            line,_,rest=self.pending.partition(b'\n');self.pending=bytearray(rest)
            try:data=json.loads(line)
            except Exception:self.message(line.decode(errors='replace'));continue
            kind=data.get('type');text=data.get('text','')
            if kind=='hello':self.ready=True;self.connection.setText('●  SSH 已连接\n'+text);self.message(text)
            elif kind=='frame':
                if 'length' in data:
                    if not 4<=data['length']<=2*1024*1024:
                        self.message('无效画面长度');self.disconnect();return
                    self.binary_frame=data
                else:newest=data
            elif kind=='error':
                self.message('错误 · '+text)
                if self.vector:self.stop_drive()
            elif kind!='ack':self.message(text)
        if newest:self.display_frame(newest)

    def display_frame(self,data):
        pix=QPixmap()
        raw=data['jpeg_bytes'] if 'jpeg_bytes' in data else base64.b64decode(data['jpeg'])
        if not pix.loadFromData(raw):return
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
        if self.detect.isChecked():
            status+=(' · 识别采样 %.1f 秒前 / %s ms'%(age,data.get('infer_ms')) if age is not None else ' · 模型加载中')
        self.frame_status.setText(status)
        if now-self.last_frame_log>3:
            self.message(data.get('text','实时预览')+' · '+status);self.last_frame_log=now

    def send(self,**data):
        if self.proc and self.ready:self.proc.write((json.dumps(data)+'\n').encode());return True
        self.message('请先连接 SSH');return False
    def disconnected(self,*args):
        self.keys.clear()
        self.arm_keys.setChecked(False);self.preview_enable.setChecked(False)
        self.ready=False;self.proc=None;self.vector=None;self.drive_timer.stop();self.enable.blockSignals(True);self.enable.setChecked(False);self.enable.blockSignals(False);self.connection.setText('●  未连接');self.message('SSH 连接已结束')
    def disconnect(self):
        self.connect_cancelled=True
        if self.preflight:self.preflight.kill()
        if self.proc:self.stop_drive();self.proc.closeWriteChannel();QTimer.singleShot(1500,self.kill_agent)
    def kill_agent(self):
        if self.proc:self.proc.kill()
    def start_video(self):
        self.frame_times.clear();self.last_frame=0
        self.send(cmd='video',root=self.root.text(),detect=self.detect.isChecked(),fps=int(self.video_fps.currentText().split()[0]),binary=True,inference_hz=1)
    def paint_frame(self):
        if self.pix:self.image.setPixmap(self.pix.scaled(self.image.size(),Qt.KeepAspectRatio,Qt.SmoothTransformation))
    def resizeEvent(self,event):super().resizeEvent(event);self.paint_frame()
    def frame_age(self):
        if self.last_frame and time.monotonic()-self.last_frame>3:self.frame_status.setText('画面已过期 · 最后更新 %.0f 秒前'%(time.monotonic()-self.last_frame))
    def enable_drive(self,v):
        if v:
            if not self.send(cmd='enable'):self.enable.setChecked(False)
        else:
            self.stop_drive()
            if self.ready:self.send(cmd='disable')
    def disable_drive(self):
        self.enable.setChecked(False)
        self.stop_drive()
    def eventFilter(self,obj,event):
        arm_mapping={'I':(0,1),'K':(0,-1),'O':(1,1),'L':(1,-1),'U':(2,1),'J':(2,-1)}
        if event.type() in (QEvent.KeyPress,QEvent.KeyRelease) and event.key() in tuple(ord(k) for k in arm_mapping):
            focus=QApplication.focusWidget()
            if (self.pages.currentIndex() in (0,2) and self.arm_keys.isChecked() and self.isActiveWindow()
                    and not isinstance(focus,(QLineEdit,QPlainTextEdit,QSpinBox,QComboBox))):
                if event.type()==QEvent.KeyPress and not event.isAutoRepeat():
                    i,direction=arm_mapping[chr(event.key())]
                    self.send(cmd='arm_jog',id=i,delta=direction*self.arm_step.value())
                return True
        if event.type() in (QEvent.KeyPress,QEvent.KeyRelease) and event.key() in (Qt.Key_W,Qt.Key_A,Qt.Key_S,Qt.Key_D):
            name=chr(event.key())
            if event.type()==QEvent.KeyRelease and name in self.keys:
                if not event.isAutoRepeat():self.keys.discard(name);self.update_keys()
                return True
            focus=QApplication.focusWidget()
            if (self.pages.currentIndex() in (0,2) and self.enable.isChecked() and self.isActiveWindow()
                    and not isinstance(focus,(QLineEdit,QPlainTextEdit,QSpinBox,QComboBox))):
                if not event.isAutoRepeat() and event.type()==QEvent.KeyPress:self.keys.add(name);self.update_keys()
                return True
        return super().eventFilter(obj,event)
    def update_keys(self):
        vector=mix_keys(self.keys,self.speed.value())
        if vector==(0,0):self.stop_drive(clear_keys=False)
        elif self.enable.isChecked():
            self.vector=vector;self.drive_tick();self.drive_timer.start()
    def begin_drive(self,l,r):
        if not self.enable.isChecked():return
        self.vector=(l*self.speed.value(),r*self.speed.value());self.drive_tick();self.drive_timer.start()
    def drive_tick(self):
        if self.vector:self.send(cmd='drive',left=self.vector[0],right=self.vector[1])
    def stop_drive(self,clear_keys=True):
        if clear_keys:self.keys.clear()
        self.vector=None;self.drive_timer.stop()
        if self.ready:self.send(cmd='stop')
    def changeEvent(self,e):
        super().changeEvent(e)
        if e.type()==e.Type.ActivationChange and not self.isActiveWindow() and hasattr(self,'drive_timer'):self.stop_drive()
    def move_arm(self):
        if not self.ready:self.message('请先连接 SSH');return
        self.send(cmd='arm_move',id=self.joint.value(),pulse=self.pulse.value(),ms=self.duration.value())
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
            self.close_serial();self.serial=serial.Serial(port=None,baudrate=115200,timeout=0,write_timeout=1);self.serial.dtr=False;self.serial.rts=False;self.serial.port=self.com.currentText();self.serial.open();self.message('串口已打开 '+self.serial.port);self.term_mode.setCurrentIndex(1);self.nav.setCurrentRow(3)
        except Exception as e:self.fail(str(e))
    def close_serial(self):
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
        self.save_connection_settings()
        self.closing=True;self.connect_cancelled=True
        if self.boot_job and self.boot_job.isRunning():
            self.boot_job.cancel.set()
            if not self.boot_job.wait(3000):event.ignore();return
        if self.preflight:self.preflight.kill();self.preflight.waitForFinished(1500)
        QApplication.instance().removeEventFilter(self)
        self.stop_drive();self.close_serial()
        if self.camera:self.camera.release()
        terminal, process = self.terminal, self.proc
        if terminal:terminal.kill();terminal.waitForFinished(1500)
        if process:
            process.closeWriteChannel()
            if not process.waitForFinished(1800):
                process.kill();process.waitForFinished(1000)
        event.accept()


if __name__=='__main__':
    app=QApplication(sys.argv)
    for font in ('C:/Windows/Fonts/msyh.ttc','C:/Windows/Fonts/msyhbd.ttc'):
        if Path(font).exists():QFontDatabase.addApplicationFont(font)
    app.setFont(QFont('Microsoft YaHei UI',10));window=Window();window.show()
    if '--smoke-test' in sys.argv:
        def finish_smoke():
            for i in range(4):window.nav.setCurrentRow(i);app.processEvents()
            window.nav.setCurrentRow(0);app.processEvents()
            window.grab().save(str(Path(sys.argv[sys.argv.index('--smoke-test')+1])))
            window.close();app.quit()
        QTimer.singleShot(500,finish_smoke)
    sys.exit(app.exec())
