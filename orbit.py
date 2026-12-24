"""Round console. All commands are forwarded through the original controls."""
import math
from PySide6.QtCore import Qt, QEvent, QRectF, QPointF, QVariantAnimation, QEasingCurve
from PySide6.QtGui import QPainter, QPen, QColor, QRadialGradient
from PySide6.QtWidgets import QWidget, QLabel, QPushButton, QCheckBox
from studio_widgets import Monitor, THEMES, icon, ink


class Orbit(QWidget):
    def __init__(self,host):
        super().__init__()
        self.host=host
        self.theme_id=None
        self.sources={}
        self.manual=False
        self.progress=0.
        self.drag=None
        self.setObjectName('orbit')
        self.screen_view=Monitor()
        self.screen_view.setParent(self)
        self.screen_view.setMinimumSize(0,0)
        self.mark=QLabel(self)
        self.mark.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.title=QLabel('AKA Studio',self)
        self.title.setObjectName('brand')
        self.title.setAlignment(Qt.AlignCenter)
        self.title.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.status=QLabel(self)
        self.status.setAlignment(Qt.AlignCenter)
        self.status.setObjectName('muted')
        self.status.setWordWrap(True)

        def button(text,callback,style=''):
            b=QPushButton(text,self)
            b.clicked.connect(callback)
            b.setObjectName(style)
            return b
        def proxy(src,title):
            b=button(title,src.click,src.objectName())
            self.sources[src]=b
            src.installEventFilter(self)
            b.setEnabled(src.isEnabled())
            return b
        self.back=button('经典窗口',lambda:host.set_round(False))
        self.theme=button('黑 / 白',self.toggle_theme)
        self.minimize=button('−',host.showMinimized)
        self.close_btn=button('×',host.close)
        self.minimize.setToolTip('最小化')
        self.close_btn.setToolTip('关闭窗口')
        self.link=button('设备',self.device)
        self.video=proxy(host.play,'开启画面')
        self.pause=proxy(host.pause,'停止画面')
        self.toggle=button('手动操控',self.toggle_manual)
        self.cycle=proxy(host.cycle_button,'追球 → 捡球 → 抬升')
        self.test=proxy(host.trial_button,'空载自检')
        self.release=proxy(host.release_button,'松爪')
        self.halt=button('■   全部停止',host.stop_all,'stop')
        self.keys=[]
        self.options=[]
        for source in (host.preview_enable,host.arm_keys):
            opt=QCheckBox(source.text(),self)
            opt.setChecked(source.isChecked())
            opt.toggled.connect(source.setChecked)
            source.toggled.connect(opt.setChecked)
            source.installEventFilter(self)
            self.sources[source]=opt
            opt.setEnabled(source.isEnabled())
            self.options.append(opt)
        for k in 'WASDUIOJKL':
            cap=host.keycap(k,host.caps[k][0].caption)
            cap.setParent(self)
            cap.setMinimumSize(0,0)
            self.keys.append(cap)
        self.fx=QVariantAnimation(self,duration=330)
        self.fx.setEasingCurve(QEasingCurve.OutCubic)
        self.fx.setStartValue(0.)
        self.fx.setEndValue(1.)
        self.fx.valueChanged.connect(self.advance)
        self.set_mode(False)

    def eventFilter(self,obj,event):
        if event.type()==QEvent.EnabledChange and obj in self.sources:
            self.sources[obj].setEnabled(obj.isEnabled())
        return False

    def advance(self,value):
        self.progress=value
        self.update()

    def toggle_theme(self):
        selector=self.host.theme_selector
        selector.setCurrentIndex(1 if selector.currentIndex()==0 else 0)

    def device(self):
        self.host.set_round(False)
        self.host.nav.setCurrentRow(1)

    def toggle_manual(self):
        self.host.stop_drive()
        self.host.stop_arm()
        self.set_mode(not self.manual)

    def set_mode(self,manual):
        self.manual=manual
        for w in self.keys+self.options:w.setVisible(manual)
        for w in (self.test,self.cycle,self.release):w.setVisible(not manual)
        self.toggle.setText('自动任务' if manual else '手动操控')
        self.arrange()
        self.refresh()

    def position_mark(self):
        self.mark.setPixmap(icon(6,THEMES[self.host.theme_selector.currentText()][5]).pixmap(24,24))
        self.mark.setGeometry((self.width()-self.title.sizeHint().width())//2-31,self.title.geometry().center().y()-12,24,24)

    def refresh(self):
        h=self.host
        self.screen_view.material=h.theme_selector.currentText()
        if self.screen_view.frame is not h.pix:self.screen_view.setPixmap(h.pix)
        self.link.setText('已连接' if h.ready else '连接设备')
        msg=h.control_status.text() if self.manual else h.mission_status.text()
        if h.mission_mode:msg=h.mission_status.text()
        elif not h.ready:msg='尚未连接 · 请先连接设备'
        elif h.frame_status.text().startswith('画面已过期'):msg=h.frame_status.text()
        self.status.setToolTip(msg)
        self.status.setText(msg[:64])
        if self.theme_id!=self.screen_view.material:
            self.theme_id=self.screen_view.material
            self.position_mark()
            self.screen_view.update()
            self.update()

    def showEvent(self,event):
        self.refresh()
        self.fx.start()

    def mousePressEvent(self,e):
        if e.button()==Qt.LeftButton:
            if not self.window().windowHandle().startSystemMove():
                self.drag=e.globalPosition().toPoint()-self.window().pos()
    def mouseMoveEvent(self,e):
        if self.drag is not None:self.window().move(e.globalPosition().toPoint()-self.drag)
    def mouseReleaseEvent(self,e):self.drag=None

    def resizeEvent(self,e):self.arrange()
    def arrange(self):
        d=self.width()
        def box(w,x,y,b,h):
            w.setGeometry(round(x*d),round(y*d),round(b*d),round(h*d))
        def row(y,items,widths):
            x=(1-sum(widths)-.012*(len(items)-1))/2
            for w,b in zip(items,widths):
                box(w,x,y,b,.056)
                x+=b+.012
        box(self.title,.30,.058,.40,.054)
        self.position_mark()
        row(.122,[self.back,self.theme,self.minimize,self.close_btn],[.176,.124,.066,.066])
        box(self.screen_view,.203,.197,.594,.26 if self.manual else .36)
        row(.47 if self.manual else .572,[self.link,self.video,self.pause,self.toggle],[.15,.15,.15,.16])
        if self.manual:
            for col,opt in enumerate(self.options):box(opt,.265+col*.322,.531,.18,.05)
            for key,(x,y) in zip(self.keys,[(1,0),(0,1),(1,1),(2,1),(3,0),(4,0),(5,0),(3,1),(4,1),(5,1)]):
                box(key,.139+x*.118+(.02 if x>=3 else 0),.59+y*.076,.112,.072)
        else:
            row(.66,[self.test,self.cycle,self.release],[.168,.305,.12])
        box(self.status,.23,.741,.54,.072)
        box(self.halt,.38,.828,.24,.064)

    def paintEvent(self,event):
        bg,side,panel,text,muted,accent,line=THEMES[self.host.theme_selector.currentText()]
        d=self.width()
        p=QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.translate(d/2,d/2)
        p.scale(d/800,d/800)
        grad=QRadialGradient(QPointF(0,0),400)
        grad.setColorAt(0,QColor(panel))
        grad.setColorAt(1,QColor(bg))
        p.fillRect(QRectF(-400,-400,800,800),grad)
        for radius in (397,369,356):
            p.setPen(QPen(QColor(line),2))
            p.drawEllipse(QPointF(),radius,radius)
        for i in range(120):
            p.setPen(QPen(QColor(accent if i%10==0 else muted),2 if i%5==0 else 1))
            p.drawLine(0,-387,0,-375 if i%5==0 else -382)
            p.rotate(3)
        p.setPen(QPen(QColor(accent),4,Qt.SolidLine,Qt.RoundCap))
        for start in (157,-23):
            p.drawArc(QRectF(-369,-369,738,738),start*16,int(46*16*self.progress))
        ink(p,accent,13,True,'Consolas')
        p.drawText(QRectF(-90,321,180,22),Qt.AlignCenter,'AKA–00   /   SG2002')
        p.end()
