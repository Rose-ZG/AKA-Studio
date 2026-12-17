"""Native Qt materials and an offline, procedural 3-D robot explorer."""
import math
import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QPointF, QRectF, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QLinearGradient, QPolygonF, QFont, QPixmap
from PySide6.QtWidgets import (QWidget, QPushButton, QHBoxLayout, QVBoxLayout,
                               QLabel, QListWidget, QCheckBox)

THEMES = {
    '浅雾': ('#f4f5f9', '#e9ecf3', '#ffffff', '#1b2436', '#68758c', '#0068d9', '#d8e1f0'),
    '深墨': ('#10141e', '#151c29', '#1c2636', '#edf3ff', '#91a1bb', '#6cbaff', '#33435b'),
    '暖沙': ('#f7f3ec', '#ede6da', '#fffdf9', '#302a23', '#756b5e', '#9a5b2e', '#ddd0bf'),
    '蓝灰': ('#edf3f7', '#dfe9ef', '#fafdff', '#1e2b35', '#637683', '#147b9c', '#c7d7df'),
    '金砂': ('#171513', '#211d19', '#2b251e', '#fff3dc', '#bca989', '#d5a64c', '#51422b'),
}


def theme_style(name):
    bg, side, panel, text, muted, accent, border = THEMES[name]
    return f'''
    QMainWindow,QWidget {{background:{bg};color:{text};font-family:"Microsoft YaHei UI";font-size:13px;}}
    QLabel {{background:transparent;}} #sidebar {{background:{side};border-right:1px solid {border};}}
    #cameraSurface {{background:{panel};color:{muted};border:1px solid {border};border-radius:16px;font-size:18px;}}
    #brand {{font-size:22px;font-weight:700;}} #heading {{font-size:27px;font-weight:650;}}
    #muted {{color:{muted};}} QListWidget {{background:transparent;border:0;outline:0;}}
    QListWidget::item {{padding:13px 10px;margin:3px 0;border-radius:10px;}}
    QListWidget::item:selected {{background:{panel};color:{accent};border:1px solid {border};}}
    QGroupBox {{background:{panel};border:1px solid {border};border-radius:16px;margin-top:18px;padding:18px 14px 12px;}}
    QGroupBox::title {{subcontrol-origin:margin;left:16px;padding:0 6px;color:{muted};}}
    QPushButton {{background:{panel};border:1px solid {border};border-radius:11px;padding:10px 16px;}}
    QPushButton:hover {{border-color:{accent};}} QPushButton:pressed {{background:{side};}}
    QPushButton:disabled {{color:{muted};}} #primary {{background:{accent};color:{bg};font-weight:650;}}
    #stop {{color:#ef7777;border-color:#8c4048;}}
    QLineEdit,QComboBox,QSpinBox {{background:{panel};color:{text};border:1px solid {border};border-radius:9px;padding:9px;min-height:22px;selection-background-color:{accent};}}
    QComboBox {{padding-right:32px;}} QComboBox::drop-down {{width:26px;border:0;border-left:1px solid {border};}}
    QComboBox QAbstractItemView {{background:{panel};color:{text};selection-background-color:{side};padding:6px;border:1px solid {border};}}
    QCheckBox {{spacing:9px;padding:5px 0;background:transparent;}}
    QCheckBox::indicator {{width:19px;height:19px;border-radius:6px;border:1px solid {border};background:{panel};}}
    QCheckBox::indicator:checked {{background:{accent};border:4px solid {panel};}}
    QPlainTextEdit {{background:{side};color:{text};border:1px solid {border};border-radius:12px;font-family:Consolas;font-size:12px;}}
    QScrollBar:vertical {{width:7px;background:transparent;}} QScrollBar::handle:vertical {{background:{border};border-radius:3px;min-height:24px;}}
    QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {{height:0;}}
    '''


class GlassKey(QPushButton):
    def __init__(self, key, caption, parent=None):
        super().__init__(parent)
        self.key, self.caption = key, caption
        self.material = '浅雾'
        self.setMinimumSize(85, 65)
        self.setFocusPolicy(Qt.NoFocus)
        self.setToolTip('按住 '+key+' · '+caption+'；松开停止')

    def paintEvent(self, event):
        p = QPainter(self);p.setRenderHint(QPainter.Antialiasing)
        bg, side, panel, text, muted, accent, border = THEMES[self.material]
        area = QRectF(2, 2, self.width()-4, self.height()-6)
        p.setPen(Qt.NoPen);p.setBrush(QColor(0, 0, 0, 35));p.drawRoundedRect(area.translated(0, 3), 13, 13)
        gradient = QLinearGradient(area.topLeft(), area.bottomRight())
        gradient.setColorAt(0, QColor(panel).lighter(115))
        gradient.setColorAt(1, QColor(accent if self.isDown() else side))
        p.setBrush(gradient);p.setPen(QPen(QColor(accent if self.isDown() else border), 1))
        p.drawRoundedRect(area, 13, 13)
        p.setPen(QPen(QColor(255, 255, 255, 65), 1));p.drawLine(area.topLeft()+QPointF(12, 1), area.topRight()-QPointF(12, -1))
        p.setPen(QColor(text));p.setFont(QFont('Segoe UI', 19, QFont.DemiBold))
        p.drawText(QRectF(0, 8, self.width(), 28), Qt.AlignCenter, self.key)
        p.setPen(QColor(muted));p.setFont(QFont('Microsoft YaHei UI', 9))
        p.drawText(QRectF(0, 39, self.width(), 20), Qt.AlignCenter, self.caption)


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


class RobotView(QWidget):
    selected = Signal(int)
    def __init__(self):
        super().__init__();self.setMinimumSize(460, 350)
        self.yaw = -.65;self.pitch = -.30;self.zoom = 1.0
        self.exploded = False;self.animate = True;self.auto_rotate = False
        self.part = 0;self.material = '深墨';self.hit_faces = [];self.drag_start = None
        self.last = time.monotonic();self.phase = 0
        self.timer = QTimer(self);self.timer.setInterval(25);self.timer.timeout.connect(self.tick);self.timer.start()

    def tick(self):
        now = time.monotonic();dt = min(.1, now-self.last);self.last = now
        if not self.isVisible():return
        if self.animate:self.phase += dt
        if self.auto_rotate:self.yaw += dt*.18
        self.update()

    def box(self, meshes, center, size, color, part, rotate=0):
        vertices=[];c,s=math.cos(rotate),math.sin(rotate)
        for x,y,z in [(-1,-1,-1),(1,-1,-1),(1,1,-1),(-1,1,-1),(-1,-1,1),(1,-1,1),(1,1,1),(-1,1,1)]:
            x,y,z=x*size[0]/2,y*size[1]/2,z*size[2]/2
            vertices.append((center[0]+x*c+z*s,center[1]+y,center[2]-x*s+z*c))
        for face in [(0,1,2,3),(4,5,6,7),(0,1,5,4),(1,2,6,5),(2,3,7,6),(3,0,4,7)]:
            meshes.append(([vertices[i] for i in face], color, part))

    def scene(self):
        m=[];explode=30 if self.exploded else 0
        self.box(m,(0,0,20),(175,118,9),'#242d3b',1)
        self.box(m,(0,0,49+explode),(175,118,7),'#354054',0)
        self.box(m,(0,0,33),(85,60,20),'#161c29',2)
        self.box(m,(-35,-18,59+explode),(48,35,7),'#3b756d',0)
        self.box(m,(-35,-18,66+explode),(23,22,6),'#a2acb9',0)
        self.box(m,(48,24,58+explode),(35,34,6),'#b13947',1)
        self.box(m,(48,24,63+explode),(14,16,5),'#151b26',1)
        self.box(m,(-45,33,58+explode),(43,20,7),'#356899',2)
        self.box(m,(-45,33,65+explode),(12,14,8),'#d4a547',2)
        self.box(m,(43,-28,58+explode),(28,23,6),'#759198',6)
        self.box(m,(-70,-45,85+explode),(3,3,63),'#d8b56c',7)
        self.box(m,(-77,0,66+explode),(15,25,16),'#101923',7)
        for x in (-57,57):
            for y in (-74,74):
                # A cylindrical tire with independently oriented roller blocks.
                n=12;verts=[]
                for side in (-1,1):
                    for i in range(n):
                        a=i*math.tau/n;verts.append((x+25*math.cos(a),y+side*12,25+25*math.sin(a)))
                for i in range(n):m.append(([verts[i],verts[(i+1)%n],verts[(i+1)%n+n],verts[i+n]],'#171e29',1))
                for side in (0,1):m.append(([verts[side*n+i] for i in range(n)],'#92d93b',1))
                for i in range(8):
                    a=i*math.tau/8
                    self.box(m,(x+23*math.cos(a),y,25+23*math.sin(a)),(8,25,8),'#e7eedf' if i%2 else '#212936',1,-a)
        base=(27,0,63+explode)
        self.box(m,base,(44,48,14),'#202a3c',3)
        a=(math.sin(self.phase*.7)*.15+.20) if self.animate else .20
        b=-.40+(math.sin(self.phase*.7+.8)*.10 if self.animate else 0)
        p1=(base[0]+math.sin(a)*92,0,base[2]+math.cos(a)*92+16)
        self.box(m,((base[0]+p1[0])/2,0,(base[2]+p1[2])/2),(18,25,98),'#344257',3,a)
        self.box(m,p1,(30,33,22),'#1c2636',4)
        p2=(p1[0]+math.sin(a+b)*72,0,p1[2]+math.cos(a+b)*72)
        self.box(m,((p1[0]+p2[0])/2,0,(p1[2]+p2[2])/2),(16,24,72),'#3c4960',4,a+b)
        opening=12+(math.sin(self.phase)*5 if self.animate else 0)
        self.box(m,p2,(24,35,15),'#192638',5)
        for sign in (-1,1):
            self.box(m,(p2[0],sign*opening,p2[2]+21),(10,7,39),'#576883',5,sign*.12)
        return m

    def project(self,v):
        x,y,z=v;z-=115
        c,s=math.cos(self.yaw),math.sin(self.yaw)
        x,y=x*c-y*s,x*s+y*c
        c,s=math.cos(self.pitch),math.sin(self.pitch)
        y,z=y*c-z*s,y*s+z*c
        factor=min(self.width()/400,self.height()/330)*self.zoom*600/(600+y)
        return QPointF(self.width()/2+x*factor,self.height()*.53-z*factor),y

    def paintEvent(self,event):
        p=QPainter(self);p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(),QColor('#0d1423'))
        p.setPen(QPen(QColor('#24304a'),1))
        for x in range(-220,221,25):
            p.drawLine(self.project((x,-220,0))[0],self.project((x,220,0))[0])
            p.drawLine(self.project((-220,x,0))[0],self.project((220,x,0))[0])
        faces=[]
        for vertices,color,part in self.scene():
            projected=[self.project(v) for v in vertices]
            faces.append((sum(d for _,d in projected)/len(projected),QPolygonF([v for v,_ in projected]),color,part))
        faces.sort(key=lambda f:f[0],reverse=True);self.hit_faces=[]
        for depth,poly,color,part in faces:
            shade=QColor(color).lighter(110 if part==self.part else 92)
            p.setBrush(shade);p.setPen(QPen(QColor('#7cceff') if part==self.part else QColor('#4d6177'),.7))
            p.drawPolygon(poly);self.hit_faces.append((poly,part))
        p.setPen(QColor('#91adc7'));p.setFont(QFont('Microsoft YaHei UI',9))
        p.drawText(18,27,'AKA—00  /  MODULE EXPLORER')
        p.drawText(18,self.height()-16,'拖动旋转 · 滚轮缩放 · 点击部件查看功能  /  结构示意，非尺寸复刻或实车遥测')

    def mousePressEvent(self,event):self.drag_start=event.position();self.previous=event.position()
    def mouseMoveEvent(self,event):
        if self.drag_start is None:return
        delta=event.position()-self.previous;self.previous=event.position()
        self.yaw+=delta.x()*.009;self.pitch=max(-1.1,min(.9,self.pitch+delta.y()*.009));self.update()
    def mouseReleaseEvent(self,event):
        if self.drag_start is not None and (event.position()-self.drag_start).manhattanLength()<5:
            for poly,part in reversed(self.hit_faces):
                if poly.containsPoint(event.position(),Qt.OddEvenFill):self.part=part;self.selected.emit(part);break
        self.drag_start=None;self.update()
    def wheelEvent(self,event):self.zoom=max(.5,min(2.5,self.zoom*(1.1 if event.angleDelta().y()>0 else .9)));self.update()


class RobotExplorer(QWidget):
    def __init__(self):
        super().__init__();self.asset_dir=Path(__file__).parent/'assets'/'robot';row=QHBoxLayout(self);self.view=RobotView();row.addWidget(self.view,1)
        panel=QVBoxLayout();panel.setSpacing(16);row.addLayout(panel)
        title=QLabel('认识你的机器人');title.setStyleSheet('font-size:20px;font-weight:650;');panel.addWidget(title)
        self.modules=QListWidget();self.modules.setFixedWidth(230);self.modules.addItems([part[0] for part in PARTS]);panel.addWidget(self.modules,1)
        self.detail_title=QLabel('部件详情');self.detail_title.setStyleSheet('font-size:16px;font-weight:650;');panel.addWidget(self.detail_title)
        self.description=QLabel();self.description.setWordWrap(True);self.description.setMaximumWidth(230);self.description.setMinimumHeight(100);panel.addWidget(self.description)
        self.reference=QLabel('暂无实拍参考');self.reference.setWordWrap(True);self.reference.setMaximumWidth(230);self.reference.setMinimumHeight(130);panel.addWidget(self.reference)
        for caption,attribute in [('关节演示动画','animate'),('自动环绕','auto_rotate'),('展开结构层','exploded')]:
            check=QCheckBox(caption);check.setChecked(getattr(self.view,attribute))
            check.toggled.connect(lambda value,attr=attribute:setattr(self.view,attr,value));panel.addWidget(check)
        reset=QPushButton('恢复视角');reset.clicked.connect(self.reset);panel.addWidget(reset)
        self.modules.currentRowChanged.connect(self.choose);self.view.selected.connect(self.modules.setCurrentRow);self.modules.setCurrentRow(0)

    def choose(self,index):
        if index<0:return
        self.view.part=index;self.detail_title.setText(PARTS[index][0]);self.description.setText(PARTS[index][1]);self.reference.setText('实拍参考：'+PARTS[index][2]);self.reference.setPixmap(QPixmap(str(self.asset_dir / PARTS[index][2])).scaled(230,130,Qt.KeepAspectRatio,Qt.SmoothTransformation));self.view.update()

    def reset(self):self.view.yaw=-.65;self.view.pitch=-.30;self.view.zoom=1;self.view.update()
