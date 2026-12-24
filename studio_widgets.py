"""Native Qt materials and an offline, procedural 3-D robot explorer."""
import math
import time
from pathlib import Path
from PySide6.QtGui import QImageReader, QRadialGradient, QPainterPath
from PySide6.QtCore import QSize

from PySide6.QtCore import Qt, QTimer, QPointF, QRectF, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QLinearGradient, QPolygonF, QFont, QPixmap
from PySide6.QtWidgets import (QWidget, QPushButton, QHBoxLayout, QVBoxLayout,
                               QLabel, QListWidget, QCheckBox)

THEMES = {
    '曜石黑': ('#0a0e13','#0e141c','#131b25','#eef5fb','#92a6ba','#46e3ce','#283444'),
    '极地白': ('#eef2f6','#f9fbfd','#ffffff','#14202f','#536882','#007b72','#d8e0e9'),
    '浅雾': ('#f4f5f9', '#e9ecf3', '#ffffff', '#1b2436', '#68758c', '#0068d9', '#d8e1f0'),
    '深墨': ('#10141e', '#151c29', '#1c2636', '#edf3ff', '#91a1bb', '#6cbaff', '#33435b'),
    '暖沙': ('#f7f3ec', '#ede6da', '#fffdf9', '#302a23', '#756b5e', '#9a5b2e', '#ddd0bf'),
    '蓝灰': ('#edf3f7', '#dfe9ef', '#fafdff', '#1e2b35', '#637683', '#147b9c', '#c7d7df'),
    '金砂': ('#171513', '#211d19', '#2b251e', '#fff3dc', '#bca989', '#d5a64c', '#51422b'),
}


PARTS = [
    ('主控 SG2002', 'RISC-V 主控运行 StarryOS，接收相机图像、调用 TPU 推理，并向底盘和机械臂发送指令。', 'mainboard.jpg'),
    ('底盘控制器', 'ESP32-C3 接收 UART 速度指令，驱动四个麦克纳姆轮。模型按实拍轮组和车体比例做结构示意。', 'chassis-driver.jpg'),
    ('电源与降压', '7.4 V 电池与降压模块分配电源。机械臂前伸时需要更大力矩，软件速度值不等于供电电压或扭矩。', 'power-distribution.jpg'),
    ('机械臂 ID 0', '底部大关节承担整臂负载。U 抬升，J 下降。拆解层展开后可观察它与车体底座的连接关系。', 'arm.jpg'),
    ('机械臂 ID 1', '中间关节调整伸展与抬升姿态。I 抬升，K 下降，可与其他关节联动。', 'arm.jpg'),
    ('夹爪 ID 2', '末端夹爪张开或夹合网球。O 张开，L 夹合。模型演示用于理解结构，不代表夹取成功传感器。', 'arm.jpg'),
    ('舵机转接板', '独立 UART2 通路连接三个总线舵机，提供串口转接和供电连接。', 'arm.jpg'),
    ('相机与无线', 'USB 摄像头提供视觉输入，无线天线连接工作网络。视频、推理和控制运行在不同工作线程。', 'camera.jpg'),
]



def stage(p,rect,light):
    p.save()
    path=QPainterPath()
    path.addRoundedRect(rect,14,14)
    p.setClipPath(path)
    mid=rect.center()
    grad=QRadialGradient(mid,rect.width()*.64)
    grad.setColorAt(0,QColor('#f9fcff' if light else '#476172'))
    grad.setColorAt(1,QColor('#dbe6ef' if light else '#101b25'))
    p.fillRect(rect,grad)
    p.setPen(QPen(QColor(75,140,160,39),1))
    for x in range(0,int(rect.width()),28):
        for y in range(0,int(rect.height()),28):p.drawPoint(x,y)
    for r in (0.35,.41,.485):
        p.drawEllipse(mid,rect.height()*r,rect.height()*r)
    p.restore()


class RobotView(QWidget):
    selected=Signal(int)
    def __init__(self):
        super().__init__()
        self.setMinimumSize(330,305)
        self.yaw=-.77
        self.pitch=.30
        self.zoom=1.
        self.part=-1
        self.material='深墨'
        self.animate=self.auto_rotate=self.exploded=False
        self.phase=self.spread=0.
        self.drag_start=None
        self.surface=None
        self.failed=False
        self.timer=QTimer(self,interval=33)
        self.timer.timeout.connect(self.tick)
        self.finish=QTimer(self,interval=120,singleShot=True)
        self.finish.timeout.connect(self.update)
        self.last=time.monotonic()
        self.setCursor(Qt.OpenHandCursor)

    def configure(self,attr,on):
        setattr(self,attr,on)
        self.sync()
        self.update()

    def sync(self):
        active=self.isVisible() and not self.failed and (
            self.animate or self.auto_rotate or self.spread!=float(self.exploded))
        if active and not self.timer.isActive():
            self.last=time.monotonic()
            self.timer.start()
        elif not active:self.timer.stop()

    def showEvent(self,e):self.sync()
    def hideEvent(self,e):
        self.timer.stop()
        self.finish.stop()
        self.drag_start=None

    def tick(self):
        now=time.monotonic()
        dt=min(.08,now-self.last)
        self.last=now
        if self.animate:self.phase=(self.phase+dt)%8
        if self.auto_rotate and self.drag_start is None:self.yaw+=dt*.46
        step=dt*3
        self.spread+=max(-step,min(step,float(self.exploded)-self.spread))
        if abs(float(self.exploded)-self.spread)<.001:self.spread=float(self.exploded)
        self.sync()
        self.update()

    def paintEvent(self,e):
        if not self.surface and not self.failed:
            try:
                from rover import Surface
                self.surface=Surface()
            except (OSError,ImportError,AttributeError):
                self.failed=True
                self.sync()
        p=QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        area=QRectF(self.rect())
        light=QColor(THEMES[self.material][0]).lightness()>128
        stage(p,area,light)
        if self.surface:
            moving=self.timer.isActive() or self.finish.isActive() or self.drag_start
            ratio=min(.92 if moving else 2.,(820 if moving else 1720)/max(self.width(),self.height()))
            w,h=max(1,int(self.width()*ratio)),max(1,int(self.height()*ratio))
            pose,grip=.425,-1.
            if self.animate or self.phase:
                # Forward and reverse the same pickup path, pausing to grip.
                t=min(self.phase,8-self.phase)
                def ease(x):
                    u=max(0.,min(1.,x))
                    return u*u*(3-2*u)
                pose=.425+.575*ease(t/1.5)-.675*ease((t-2.2)/1.55)
                if self.spread==0:grip=ease((t-1.5)/.7)
            frame=self.surface.render(w,h,self.yaw,self.pitch,self.zoom,
                pose,self.spread,self.part,grip)
            p.drawImage(area,frame)
        else:
            pic=QPixmap(str(Path(__file__).parent/'assets/robot/rover.png'))
            pic=pic.scaled(self.size(),Qt.KeepAspectRatio,Qt.SmoothTransformation)
            p.drawPixmap((self.width()-pic.width())//2,(self.height()-pic.height())//2,pic)
        p.setPen(QColor('#223842' if light else '#c5e2f2'))
        p.drawText(18,27,'AKA-00   /   3D' if self.surface else 'AKA-00   /   静态预览')
        p.end()

    def mousePressEvent(self,e):
        if e.button()!=Qt.LeftButton:return
        self.drag_start=self.previous=e.position()
        self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self,e):
        if self.drag_start is None:return
        delta=e.position()-self.previous
        self.previous=e.position()
        self.yaw-=delta.x()*.009
        self.pitch=max(-1.4,min(1.45,self.pitch+delta.y()*.008))
        self.update()

    def mouseReleaseEvent(self,e):
        if self.surface and self.surface.shape and self.drag_start is not None and (e.position()-self.drag_start).manhattanLength()<5:
            w,h=self.surface.shape
            x=int(e.position().x()*w/self.width())
            y=int(e.position().y()*h/self.height())
            if 0<=x<w and 0<=y<h:self.selected.emit(self.surface.hits[x+y*w]-1 if self.surface.hits[x+y*w]<=len(PARTS) else -1)
        self.drag_start=None
        self.setCursor(Qt.OpenHandCursor)
        self.update()

    def wheelEvent(self,e):
        self.zoom=max(.5,min(2.5,self.zoom*1.12**(e.angleDelta().y()/120)))
        self.finish.start()
        self.update()
        e.accept()


class RobotExplorer(QWidget):
    def __init__(self):
        super().__init__()
        self.asset_dir=Path(__file__).parent/'assets'/'robot'
        row=QHBoxLayout(self)
        row.setContentsMargins(0,0,0,0)
        left=QVBoxLayout()
        row.addLayout(left,1)
        self.view=RobotView()
        left.addWidget(self.view,1)
        tools=QHBoxLayout()
        left.addLayout(tools)
        self.checks=[]
        for caption,attr in [('捡球演示','animate'),('环绕','auto_rotate'),('拆解','exploded')]:
            check=QCheckBox(caption)
            check.toggled.connect(lambda on,key=attr:self.view.configure(key,on))
            tools.addWidget(check)
            self.checks.append(check)
        tools.addStretch()
        reset=QPushButton('恢复视角')
        reset.clicked.connect(self.reset)
        tools.addWidget(reset)
        note=QLabel('拖动旋转   /   滚轮缩放   /   点击部件查看实拍 · 按实车照片估模，不控制实车')
        note.setWordWrap(True)
        note.setObjectName('muted')
        left.addWidget(note)
        info=QWidget()
        info.setObjectName('card')
        info.setFixedWidth(254)
        panel=QVBoxLayout(info)
        panel.setContentsMargins(15,14,15,14)
        row.addWidget(info)
        title=QLabel('部件索引    /    08')
        title.setObjectName('section')
        panel.addWidget(title)
        self.modules=QListWidget()
        self.modules.setObjectName('parts')
        self.modules.addItems([f'{i+1:02}     '+part[0] for i,part in enumerate(PARTS)])
        panel.addWidget(self.modules,1)
        self.detail_title=QLabel()
        self.detail_title.setObjectName('section')
        panel.addWidget(self.detail_title)
        self.description=QLabel()
        self.description.setWordWrap(True)
        self.description.setMinimumHeight(76)
        panel.addWidget(self.description)
        self.reference=QLabel()
        self.reference.setAlignment(Qt.AlignCenter)
        self.reference.setFixedSize(222,134)
        panel.addWidget(self.reference)
        self.modules.currentRowChanged.connect(self.choose)
        self.view.selected.connect(self.modules.setCurrentRow)
        self.cache={}
        self.choose(-1)

    def choose(self,index):
        self.view.part=index
        self.view.update()
        if index<0:
            self.detail_title.setText('AKA-00  /  整车')
            self.description.setText('四轮麦克纳姆底盘 · 三路总线舵机\n选择部件可在模型上高亮定位，查看实拍与功能。')
            self.reference.clear()
            self.reference.hide()
            return
        title,desc,name=PARTS[index]
        self.detail_title.setText(title)
        self.description.setText(desc)
        if name not in self.cache:
            reader=QImageReader(str(self.asset_dir/name))
            reader.setAutoTransform(True)
            reader.setScaledSize(reader.size().scaled(340,340,Qt.KeepAspectRatio))
            self.cache[name]=QPixmap.fromImage(reader.read()).scaled(self.reference.size(),Qt.KeepAspectRatio,Qt.SmoothTransformation)
        self.reference.show()
        self.reference.setPixmap(self.cache[name])

    def reset(self):
        for c in self.checks:c.setChecked(False)
        self.modules.setCurrentRow(-1)
        self.view.yaw=-.77
        self.view.pitch=.30
        self.view.zoom=1.
        self.view.phase=0.
        self.view.update()

from PySide6.QtCore import QVariantAnimation, QEasingCurve
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QSizePolicy

def theme_style(name):
    bg,side,panel,text,muted,accent,line=THEMES[name]
    dark=QColor(bg).lightness()<128
    tint='#183537' if dark else '#def5f1'
    if name not in ('曜石黑','极地白'):tint=bg
    ui=(Path(__file__).resolve().parent/"assets/ui").as_posix()
    mode="dark" if dark else "light"
    red='#ff8188' if dark else '#be3546'
    return f"""
    QWidget {{color:{text};font-family:"Microsoft YaHei UI";font-size:13px;}}
    QMainWindow,#shell,#body,QScrollArea,QStackedWidget {{background:{bg};border:0;}}
    #sidebar {{background:{side};border-right:1px solid {line};}}
    #card {{background:{panel};border:1px solid {line};border-radius:14px;}}
    QLabel,QCheckBox {{background:transparent;}}
    #brand {{font: bold 19px 'Segoe UI';}}
    #heading {{font-size:24px;font-weight:700;}}
    #section {{font-size:15px;font-weight:650;}}
    #muted {{color:{muted};font-size:12px;}}
    #code {{color:{accent};font:bold 12px 'Consolas';letter-spacing:1px;}}
    #divider {{background:{line};}}
    #notice {{background:{side};border-radius:7px;color:{muted};font-size:12px;padding:7px;}}
    QListWidget {{background:transparent;border:0;outline:0;}}
    QListWidget#networks {{background:{panel};border:1px solid {line};border-radius:12px;padding:6px;}}
    QListWidget::item {{padding:9px 9px;margin:2px 0;border-radius:7px;color:{muted};}}
    QListWidget#nav::item {{padding:12px 10px;margin:3px 0;}}
    QListWidget#parts::item {{padding:6px 9px;margin:1px 0;}}
    QListWidget::item:hover {{background:{line};color:{text};}}
    QListWidget::item:selected {{background:{tint};color:{accent};font-weight:600;}}
    QGroupBox {{background:{panel};border:1px solid {line};border-radius:12px;margin-top:14px;padding:17px 14px 12px;}}
    QGroupBox::title {{subcontrol-origin:margin;left:16px;padding:0 6px;color:{accent};}}
    QPushButton {{background:{panel};border:1px solid {line};border-radius:8px;padding:7px 12px;min-height:17px;}}
    QPushButton:hover {{border-color:{accent};color:{accent};}}
    QPushButton:focus,QLineEdit:focus,QSpinBox:focus,QComboBox:focus {{border-color:{accent};}}
    QPushButton:pressed {{background:{tint};}}
    QPushButton#primary {{background:{accent};border-color:{accent};color:{bg};font-weight:650;}}
    QPushButton#primary:hover {{background:{QColor(accent).lighter(112).name()};}}
    QPushButton#primary:pressed {{background:{QColor(accent).darker(116).name()};}}
    QPushButton#stop {{color:{red};border-color:{red};}}
    QPushButton#stop:hover {{background:{red};color:{bg};}}
    QPushButton:disabled,QPushButton#stop:disabled,QPushButton#primary:disabled {{background:{side};color:{muted};border-color:{line};}}
    QLineEdit,QSpinBox,QComboBox {{background:{side};border:1px solid {line};border-radius:7px;padding:6px 9px;min-height:18px;selection-background-color:{accent};selection-color:{bg};}}
    QComboBox {{padding-right:21px;}} QComboBox::drop-down {{width:24px;border:none;}}
    QComboBox::down-arrow,QSpinBox::down-arrow {{image:url("{ui}/down-{mode}.png");width:12px;height:12px;}}
    QSpinBox::up-arrow {{image:url("{ui}/up-{mode}.png");width:12px;height:12px;}}
    QSpinBox::up-button,QSpinBox::down-button {{width:18px;border:0;background:transparent;}}
    QComboBox QAbstractItemView {{background:{panel};color:{text};selection-background-color:{line};padding:5px;border:1px solid {line};}}
    QCheckBox {{spacing:7px;padding:3px 0;}}
    QCheckBox::indicator {{width:14px;height:14px;border-radius:5px;background:{bg};border:1px solid {muted};}}
    QCheckBox::indicator:checked {{image:url("{ui}/tick-{mode}.png");background:{accent};border:1px solid {accent};}}
    QPlainTextEdit {{background:{side};color:{text};border:1px solid {line};border-radius:9px;padding:7px;font:13px 'Consolas';}}
    QPlainTextEdit#log {{background:{panel};color:{muted};padding:0;border:0;}}
    QScrollBar:vertical {{width:8px;background:transparent;}}
    QScrollBar::handle:vertical {{background:{line};min-height:24px;border-radius:3px;}}
    QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {{height:0;}}
    #orbit QPushButton {{padding:2px 3px;min-height:12px;font-size:12px;}}
    #orbit #brand {{letter-spacing:1px;}}
    #orbit #muted {{font-size:12px;}}
    QToolTip {{background:{panel};color:{text};border:1px solid {line};padding:5px;}}
    """

def ink(p,color,size,bold=False,family='Microsoft YaHei UI'):
    font=QFont(family)
    font.setPixelSize(size)
    font.setBold(bold)
    p.setFont(font)
    p.setPen(QColor(color))

def icon(index,color):
    pix=QPixmap(48,48)
    pix.fill(Qt.transparent)
    p=QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(2,2)
    p.setPen(QPen(QColor(color),1.7,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
    def path(*v):p.drawPolyline(QPolygonF([QPointF(*a) for a in v]))
    if index==0:
        for x in (3,14):
            for y in (3,14):p.drawRoundedRect(QRectF(x,y,7,7),1.4,1.4)
    elif index==1:
        p.drawRoundedRect(QRectF(3,4,18,13),2,2)
        path((8,21),(16,21));path((12,17),(12,21));path((7,9),(11,9))
    elif index==2:
        for r in (5,10,15):p.drawArc(QRectF(12-r,20-r,r*2,r*2),48*16,84*16)
        p.drawPoint(12,20)
    elif index==3:
        path((12,2),(21,7),(21,17),(12,22),(3,17),(3,7),(12,2))
        path((3,7),(12,12),(21,7));path((12,12),(12,22))
    elif index==4:
        p.drawRoundedRect(QRectF(2,4,20,16),2,2)
        path((6,9),(9,12),(6,15));path((12,15),(17,15))
    elif index==5:
        p.drawEllipse(QRectF(3,3,18,18));p.drawEllipse(QRectF(8,8,8,8))
    else:
        p.setPen(Qt.NoPen);p.setBrush(QColor(color))
        p.drawPolygon(QPolygonF([QPointF(x,y) for x,y in ((0,21),(10,3),(15,3),(5,21))]))
        p.drawPolygon(QPolygonF([QPointF(x,y) for x,y in ((9,21),(15,10),(22,21),(17,21),(15,18),(14,21))]))
    p.end()
    pix.setDevicePixelRatio(2)
    return QIcon(pix)

class GlassKey(QPushButton):
    def __init__(self,key,caption,parent=None):
        super().__init__(parent)
        self.key,self.caption=key,caption
        self.material='曜石黑'
        self.setMinimumSize(62,42)
        self.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Expanding)
        self.setFocusPolicy(Qt.NoFocus)
        self.setAccessibleName(key+' '+caption)
        self.setToolTip('按住 '+key+' · '+caption+'，松开停止')
        self.hover=0.
        self.fx=QVariantAnimation(self,duration=125)
        self.fx.valueChanged.connect(self.highlight)

    def highlight(self,v):
        self.hover=v
        self.update()

    def event(self,e):
        if e.type() in (e.Type.Enter,e.Type.Leave) and hasattr(self,'fx'):
            self.fx.stop()
            self.fx.setStartValue(self.hover)
            self.fx.setEndValue(1. if e.type()==e.Type.Enter else 0.)
            self.fx.start()
        return super().event(e)

    def paintEvent(self,e):
        bg,side,panel,text,muted,accent,line=THEMES[self.material]
        p=QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        box=QRectF(self.rect()).adjusted(1,1, -1,-2)
        down=self.isDown()
        if down:box.translate(0,1)
        p.setPen(QPen(QColor(accent if down else line),1))
        p.setBrush(QColor(accent if down else side))
        p.drawRoundedRect(box,8,8)
        if self.hover:
            p.setOpacity(.16*self.hover)
            p.fillRect(box.adjusted(3,3,-3,-3),QColor(accent))
            p.setOpacity(1)
        if box.width()>77:
            ink(p,bg if down else text,19,True,'Segoe UI')
            p.drawText(box.adjusted(0,0,-34,0),Qt.AlignCenter,self.key)
            ink(p,bg if down else muted,12)
            p.drawText(box.adjusted(24,0,0,0),Qt.AlignCenter,self.caption)
        else:
            ink(p,bg if down else text,16,True,'Segoe UI')
            p.drawText(box.adjusted(0,0,0,-14),Qt.AlignCenter,self.key)
            ink(p,bg if down else muted,10)
            p.drawText(box.adjusted(0,19,0,0),Qt.AlignCenter,self.caption)
        p.end()

class Monitor(QWidget):
    def __init__(self):
        super().__init__()
        self.material='曜石黑'
        self.frame=None
        self.cover=None
        self.setMinimumSize(292,188)
        self.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Expanding)

    def setPixmap(self,pix):
        self.frame=pix
        self.update()

    def paintEvent(self,e):
        p=QPainter(self)
        p.setRenderHints(QPainter.Antialiasing|QPainter.SmoothPixmapTransform)
        area=QRectF(self.rect())
        if self.frame and not self.frame.isNull():
            p.fillRect(area,QColor('#070a0e'))
            r=self.frame.size().scaled(self.size(),Qt.KeepAspectRatio)
            dst=QRectF(0,0,r.width(),r.height())
            dst.moveCenter(area.center())
            p.drawPixmap(dst,self.frame,QRectF(self.frame.rect()))
            return
        bg,_,_,text,muted,accent,_=THEMES[self.material]
        light=QColor(bg).lightness()>128
        stage(p,area,light)
        w,h=self.width(),self.height()
        c=QColor('#39505c' if light else '#bdd3df')
        p.setPen(QPen(c,1.4))
        for i in (1,-1):
            for j in (1,-1):
                origin=area.center()+QPointF(i*(w/2-14),j*(h/2-14))
                p.drawLine(origin,origin-QPointF(i*13,0))
                p.drawLine(origin,origin-QPointF(0,j*13))
        if self.cover is None:self.cover=QPixmap(str(Path(__file__).parent/'assets/robot/rover.png'))
        scale=min(w/self.cover.width(),h/self.cover.height())*.98 if self.cover.width() else 1.
        dst=QRectF(0,0,self.cover.width()*scale,self.cover.height()*scale)
        dst.moveCenter(area.center())
        shadow=QRectF(w*.5-dst.width()*.37,h*.5+dst.height()*.30,dst.width()*.54,dst.height()*.14)
        p.save()
        p.translate(shadow.center())
        p.scale(1,shadow.height()/shadow.width())
        g=QRadialGradient(QPointF(0,0),shadow.width()/2)
        g.setColorAt(0,QColor(0,10,20,105))
        g.setColorAt(1,QColor(0,0,0,0))
        p.setBrush(g)
        p.setPen(Qt.NoPen)
        p.drawEllipse(QPointF(0,0),shadow.width()/2,shadow.width()/2)
        p.restore()
        p.drawPixmap(dst,self.cover,QRectF(self.cover.rect()))
        ink(p,c,12,True,'Consolas')
        p.drawText(28,36,'AKA–00')
        ink(p,c,11,False,'Consolas')
        p.drawText(28,52,'SG2002')
        if w>365:
            ink(p,c,12)
            p.drawText(QRectF(w-147,h-44,120,20),Qt.AlignRight,'模型预览  /  无视频')
        p.end()
