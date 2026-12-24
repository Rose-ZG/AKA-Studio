"""Single-cycle AKA-00 routines. The agent supplies exclusive access to the UARTs."""
import os
import struct
import threading
import time


GRIPPER_OPEN_PULSE = 1484
GRIPPER_CLOSE_PULSE = 1051
EMPTY_MARGIN = 30
DEFAULT_GRAB_POSE = (2201, 1014)


def grip_state(position):
    if GRIPPER_CLOSE_PULSE-18 <= position <= GRIPPER_CLOSE_PULSE+EMPTY_MARGIN:
        return 'empty'
    if 1250 <= position <= 1370:
        return 'contact'
    return 'uncertain'


# Joint, target, duration. Replay only measured, incremental moves.
APPROACH = ((0,1590,1250),(0,1660,1250),(1,1460,1100),(0,1740,1300),(1,1360,1350),(0,1830,1450))


# Same route in both directions. Check shoulder breakaway near full extension.
PICK_ROUTE = APPROACH + (
    (1,1250,1300),(1,1140,1300),(1,1014,1450),
    (0,1910,1100),(0,1990,1100),(0,2065,1100),(0,2151,1200),(0,2201,1250),
)


class Mission:
    def __init__(self, board):
        self.b = board
        self.cancel = threading.Event()
        self.active = False
        self.latest = None
        self.moving = threading.Event()
        self.thread = None
        self.extension = ()
        self.taught = False
        self.contact_pose = None
        self.carry_pose = None
        self.verified_return = False
        self.return_blocked = False
        self.route_base = None
        self.mode = None
        self.manual_contact_pose = None

    def report(self, text, done=False):
        self.b.emit(type='mission', text=text, done=done)

    def start(self, mode, area, center):
        if self.active or mode not in ('cycle','trial','release','follow', 'grab', 'drop', 'fixed', 'lift', 'home', 'lower', 'teach', 'grip_here', 'raise_step', 'release_here'):
            raise ValueError('任务冲突或模式无效')
        if not 25 <= area <= 60 or not 180 <= center <= 340:
            raise ValueError('标定参数越界')
        self.mode, self.area, self.center = mode, area/100, center
        self.cancel.clear()
        self.latest = None
        self.beat = time.monotonic()
        self.deadline = self.beat + (155 if mode=='cycle' else 105)
        self.active = True
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def check(self):
        now = time.monotonic()
        if self.cancel.is_set() or now-self.beat > 1.2 or now > self.deadline:
            raise RuntimeError('已停止或控制心跳超时')

    def pulse(self, left, right, duration):
        self.moving.set()
        try:
            self.drive_step(left,right,duration)
        finally:
            self.moving.clear()

    def drive_step(self, left, right, duration):
        b = self.b
        with b.uart_lock:
            self.check()
            if b.motor is None:
                b.configure_pinmux((0x64, 0x68), 6)
                b.motor = b.uart('/dev/ttyS1')
            try:
                b.motor_cmd(1)
                b.motor_cmd(2, bytes.fromhex('12484e20'))
                for i, value in enumerate((left, right)):
                    self.check()
                    b.motor_cmd(16, struct.pack('>Bh', i, value))
                self.cancel.wait(duration)
            finally:
                b.stop()
            self.cancel.wait(.06)
            left_ticks, right_ticks = b.motor_cmd(0x22)
            self.report('停车确认 · 编码器 %d / %d' % (left_ticks,right_ticks))
            if min(abs(left_ticks),abs(right_ticks)) < 3:
                raise RuntimeError('车轮未正常起转，已停车 · %d / %d' % (left_ticks,right_ticks))

    def decision(self, boxes, w, h):
        valid = [x for x in boxes if x['score'] >= .7 and 0 < x['w'] <= w and
                 0 < x['h'] <= h and 0 <= x['cx'] <= w and 0 <= x['cy'] <= h]
        if not valid:
            return 'lost', 0, 0
        box = max(valid, key=lambda x: x['w']*x['h'])
        area = box['w']*box['h']/(w*h)
        x = round(box['cx']*640/w)
        if area >= min(.72, self.area+.14):
            return 'near', x, area
        if abs(x-self.center) > 32:
            return ('left' if x < self.center else 'right'), x, area
        return ('ready' if area >= self.area-.005 else 'forward'), x, area

    def approach_pulse(self, action, x, area, previous):
        if action == 'forward':
            gap = max(0, self.area-area)
            duration = min(.095, .030+gap*.34)
            return 30, 30, duration
        error = abs(x-self.center)
        duration = min(.065, .025+max(0,error-32)*.00042)
        if previous in ('left','right') and previous != action:
            duration = max(.022, duration*.65)
        speed = 30 if action == 'right' else -30
        return speed, -speed, duration

    def follow(self):
        since = time.monotonic()
        seen = since
        hits = moves = 0
        progress = []
        while True:
            self.check()
            now = time.monotonic()
            if now-seen > 5:
                raise RuntimeError('没有新鲜目标，已停车')
            item = self.latest
            if not item or item[0] <= since or now-item[0] > .95:
                self.cancel.wait(.03)
                continue
            since = item[0]
            action, x, area = self.decision(*item[1:])
            if action == 'lost':
                hits = 0
                continue
            if since-seen > 2.2:
                hits = 0
            seen = since
            self.report('%s · x=%d · 面积 %.1f%%' % (
                dict(left='左转', right='右转', forward='接近', ready='停车确认', near='距离过近')[action], x, area*100))
            if action == 'near':
                raise RuntimeError('球太近，已停车，请重新摆位')
            if action == 'ready':
                hits += 1
                if hits >= 2:
                    return
                continue
            hits = 0
            if progress and abs(progress[-1][1]-x)>145:
                raise RuntimeError('目标横移过大，停车重新瞄准')
            previous = progress[-1][0] if progress else None
            progress.append((action,x,area))
            if len(progress) >= 4:
                old = progress.pop(0)
                if old[0] == action and abs(old[1]-x)<8 and abs(old[2]-area)<.015:
                    raise RuntimeError('目标位置没有改善，已停车')
            if moves >= 16:
                raise RuntimeError('达到单轮步数上限，已停车')
            self.pulse(*self.approach_pulse(action,x,area,previous))
            moves += 1
            since = time.monotonic()

    def pose(self):
        return [self.b.LiveControl.position(self.fd, j) for j in range(3)]

    def shoulder_report(self, label):
        try:
            value=self.b.LiveControl.shoulder_status(self.fd)
        except (OSError,AttributeError):
            value='状态不可用'
        self.report(label+' · ID 0 状态 '+value)

    def check_route(self, pose):
        if self.route_base is None:return
        if any(abs(x-y)>limit for x,y,limit in zip(pose,self.route_base,(10,10,18))):
            raise RuntimeError('动作前姿态变化 '+str(pose))
        if grip_state(self.route_base[2])=='contact':
            if grip_state(pose[2])!='contact':raise RuntimeError('持球反馈丢失 '+str(pose))
        elif abs(pose[2]-GRIPPER_OPEN_PULSE)>30:
            raise RuntimeError('未确认夹爪张开 '+str(pose))

    def start_return(self, base, waypoint):
        # Limit the command itself, even if a sample or heartbeat is lost.
        if not self.near_contact(base, DEFAULT_GRAB_POSE) or waypoint!=2151:
            raise RuntimeError('回升起点异常 '+str(base))
        loaded=self.mode=='cycle'
        def validate(pose):
            if (abs(pose[1]-base[1])>12 or abs(pose[2]-base[2])>18 or
                    (grip_state(pose[2])!='contact' if loaded else abs(pose[2]-GRIPPER_OPEN_PULSE)>30)):
                raise RuntimeError('中臂或夹爪偏移 '+str(pose))
        validate(base)
        target=max(waypoint-15,base[0]-75)
        def send(p,ms):
            cmd=('#000P%04dT%04d!' % (p,ms)).encode()
            if os.write(self.fd,cmd)!=len(cmd):raise RuntimeError('回升指令写入不完整')
        self.report('大臂起升 · 起点 %d / 指令 %d / 停稳目标 %d' % (base[0],target,waypoint))
        self.check()
        self.return_blocked=True
        send(target,1800)
        last=base[0]
        start=time.monotonic()
        try:
            while True:
                self.cancel.wait(.045)
                self.check()
                pose=self.pose()
                last=pose[0]
                self.check()
                if not target-15<=last<=base[0]+8:
                    raise RuntimeError('大臂越界 '+str(pose))
                validate(pose)
                elapsed=time.monotonic()-start
                if last<=waypoint+12:break
                if elapsed>=1.8 and base[0]-last<8:
                    raise RuntimeError('大臂无进展，停止重试，检查供电和传动 '+str(pose))
                if elapsed>=2.25:raise RuntimeError('大臂起升未到位 '+str(pose))
        except Exception:
            # Refresh ID 0 alone if another joint or the heartbeat dropped.
            try:
                current=self.b.LiveControl.position(self.fd,0)
                if target-15<=current<=base[0]+8:last=current
            except (AttributeError,RuntimeError,OSError):
                pass
            send(max(target,min(base[0],last)),300)
            raise
        send(last,300)
        self.report('大臂保持点 %d，复查停稳位置' % last)
        self.cancel.wait(.3)
        samples=[]
        for _ in range(6):
            self.check()
            pose=self.pose()
            validate(pose)
            samples.append(pose[0])
            self.cancel.wait(.08)
        self.check()
        if max(samples)-min(samples)>5 or any(abs(p-waypoint)>15 for p in samples):
            raise RuntimeError('大臂未稳在回升点 '+str(samples))
        self.return_blocked=False
        self.report('大臂起升完成 '+str(pose))
        return pose

    def move(self, j, target, ms, label, contact=False, tolerance=30):
        self.check()
        base = self.pose()
        self.check()
        self.check_route(base)
        if (self.route_base and self.mode in ('trial','cycle') and j==0 and target==2151
                and self.near_contact(self.route_base,DEFAULT_GRAB_POSE)):
            return self.start_return(base,target)
        local_grip = self.mode in ('grip_here','release_here') or (
            self.mode=='lift' and self.manual_contact_pose is not None)
        if self.mode=='raise_step':
            self.check_carry(base)
            if j not in (0,1) or not 8 <= (target-base[j])*(1 if j else -1) <= 90:
                raise RuntimeError('抬升方向或步幅异常 '+str(base))
        if local_grip:
            self.check_contact_pose(base)
        if j != 2 and abs(base[j]-target)>145:
            raise RuntimeError('关节步幅过大，已停止 '+str(base))
        opening = j == 2 and target == GRIPPER_OPEN_PULSE
        if contact and (j != 2 or target != GRIPPER_CLOSE_PULSE or abs(base[2]-GRIPPER_OPEN_PULSE)>30):
            raise RuntimeError('未确认夹爪全开，停止夹合')
        if abs(base[j]-target)<=tolerance and not contact and not opening:
            self.report(label+' · 已在目标范围 '+str(base))
            return base
        cmd = ('#%03dP%04dT%d!' % (j, target, ms)).encode()
        self.report(label+' · '+cmd.decode())
        if os.write(self.fd, cmd) != len(cmd):
            raise RuntimeError('舵机指令写入不完整')
        start = time.monotonic()
        prev, steady = base[j], 0
        stable_since = None
        limit = ms/1000+1.8
        samples = 0
        while time.monotonic()-start < limit:
            self.cancel.wait(.12)
            self.check()
            pose = self.pose()
            self.check()
            if local_grip:
                self.check_contact_pose(pose)
            if self.mode=='raise_step' and (grip_state(pose[2])!='contact'
                    or abs(pose[1-j]-base[1-j])>10 or abs(pose[2]-base[2])>18):
                raise RuntimeError('持球反馈异常，停止后续动作 '+str(pose))
            samples += 1
            p = pose[j]
            if any(abs(pose[k]-base[k]) > 18 for k in range(3) if k != j):
                raise RuntimeError('其他关节偏移 '+str(pose))
            if not min(base[j],target)-18 <= p <= max(base[j],target)+18:
                raise RuntimeError('关节越界 '+str(pose))
            if j != 2 and 1250 <= base[2] <= 1370 and not 1250 <= pose[2] <= 1370:
                raise RuntimeError('抬升中夹持位置异常')
            if self.route_base and j!=2:
                if abs(pose[1-j]-base[1-j])>12:
                    raise RuntimeError('另一关节偏移 '+str(pose))
                if grip_state(base[2])!='contact' and abs(pose[2]-GRIPPER_OPEN_PULSE)>30:
                    raise RuntimeError('夹爪偏移 '+str(pose))
                if samples>=4 and time.monotonic()-start>=ms/1000 and abs(p-base[j])<8 and abs(p-target)>tolerance:
                    hold=('#%03dP%04dT0080!' % (j,p)).encode()
                    self.check()
                    if os.write(self.fd,hold)!=len(hold):raise RuntimeError('撤回目标写入失败')
                    if j==0:self.shoulder_report('无进展')
                    raise RuntimeError('ID %d 无进展，已发送当前位置保持指令，停止流程 · 起点 %d / 目标 %d / 实测 %d' % (j,base[j],target,p))
            ok = abs(p-target) <= tolerance or contact
            # Allow extra feedback samples only after the shoulder entered tolerance.
            if j == 0 and ok and abs(p-base[j]) >= 8:
                limit = ms/1000+4.0
            now = time.monotonic()
            stable = ok and abs(p-prev)<=5 and now-start>=ms/1000
            steady = steady+1 if stable else 0
            if j == 0:
                stable_since = (now if stable_since is None else stable_since) if stable else None
            settled = steady >= 3 and (j!=0 or now-stable_since>=.24)
            if settled and (opening or abs(p-base[j]) >= 8):
                if contact:
                    state = grip_state(p)
                    if state == 'empty':
                        raise RuntimeError('空夹 · 已到最小闭合位置 %d，禁止抬升' % p)
                    if state != 'contact':
                        raise RuntimeError('夹合受阻或状态不明 %d，禁止抬升' % p)
                self.report(label+' · 回读 '+str(pose))
                return pose
            prev = p
        reason = '位置几乎未变，请检查供电、力矩和负载' if abs(prev-base[j]) < 8 else (
            '已进入目标范围，稳定采样不足' if abs(prev-target)<=tolerance else '未到位')
        raise RuntimeError('%s · %s · 起点 %d / 目标 %d / 实测 %d · 采样 %d 次，连续稳定 %d 次 · %s' %
                           (label,reason,base[j],target,prev,samples,steady,pose))

    def ready_pose(self):
        a = self.pose()
        self.cancel.wait(.18)
        b = self.pose()
        self.check()
        # Only a stationary open-claw descent may resume at the first waypoint.
        resume = (self.mode == 'fixed' and abs(b[0]-APPROACH[0][1])<=30
                  and abs(b[2]-GRIPPER_OPEN_PULSE)<=30 and abs(a[0]-APPROACH[0][1])<=30)
        if any(abs(x-y)>5 for x,y in zip(a,b)) or (abs(b[0]-1517)>30 and not resume) or abs(b[1]-1502)>30:
            raise RuntimeError('请先将机械臂调至预备位 '+str(b))
        if self.mode == 'drop':
            if not 1250 <= b[2] <= 1370:
                raise RuntimeError('未检测到夹持，取消投桶')
        elif self.mode in ('grab','fixed') and grip_state(b[2])=='empty':
            return b
        elif abs(b[2]-1484)>30:
            raise RuntimeError('请先检查夹爪并手动张开')
        return b

    def prioritize_arm(self):
        with self.b.inference_gate:
            self.b.arm_priority.set()
        until = time.monotonic()+3
        while self.b.inference_busy.is_set():
            self.check()
            if time.monotonic() >= until:
                raise RuntimeError('等待识别暂停超时，取消机械臂动作')
            self.cancel.wait(.03)
        self.check()

    def stable_pose(self):
        a=self.pose()
        self.cancel.wait(.22)
        self.check()
        b=self.pose()
        if any(abs(x-y)>5 for x,y in zip(a,b)):
            raise RuntimeError('关节尚未稳定 '+str(b))
        return b

    def home(self):
        pose=self.stable_pose()
        if not (1487<=pose[0]<=2070 and 900<=pose[1]<=1550):
            raise RuntimeError('超出复位范围，请手动调整 '+str(pose))
        empty=grip_state(pose[2])=='empty'
        if not empty and abs(pose[2]-1484)>30:
            raise RuntimeError('夹爪可能持物，取消复位 '+str(pose))
        # Raise the shoulder first to clear the surface. Never lower to an
        # unvisited waypoint when recovering from an interrupted descent.
        for j,goal,sign in ((0,1517,-1),(1,1502,1)):
            for _ in range(9):
                delta=sign*(goal-pose[j])
                if abs(delta)<=30:break
                if delta<0:raise RuntimeError('复位方向异常 '+str(pose))
                previous=pose[j]
                target=previous+sign*min(95,delta)
                pose=self.move(j,target,1450,'大臂回升' if j==0 else '中臂回升')
                if sign*(pose[j]-previous)<8 or (grip_state(pose[2])!='empty' if empty else abs(pose[2]-1484)>30):
                    raise RuntimeError('复位反馈异常 '+str(pose))
            if abs(pose[j]-goal)>30:raise RuntimeError('复位未到位 '+str(pose))
        if abs(pose[0]-1517)>30:raise RuntimeError('大臂偏移，停止复位')
        if empty:pose=self.move(2,1484,1500,'空夹后张开')
        if any(abs(x-y)>30 for x,y in zip(pose,[1517,1502,1484])):
            raise RuntimeError('复位后位置异常 '+str(pose))
        return '复位完成 '+str(pose)

    def calibrate(self):
        pose=self.stable_pose()
        goal=self.down_pose()
        if self.mode=='teach':
            if abs(pose[2]-GRIPPER_OPEN_PULSE)>30:
                raise RuntimeError('请在夹爪全开时记录抓球位 '+str(pose))
            if self.extension and all(abs(x-y)<=30 for x,y in zip(pose,goal)):
                self.contact_pose=pose[:2]
                self.taught=True
                self.manual_contact_pose=None
                return '已记录下探路径及抓球位，本次连接有效 '+str(pose)
            # Operator-confirmed endpoint on this car. It is not an approach
            # waypoint and does not extend the automatic travel limits.
            if any(self.near_contact(pose, point) for point in (DEFAULT_GRAB_POSE, (2182,1019))):
                self.taught=False
                self.contact_pose=None
                self.manual_contact_pose=pose[:2]
                return '已记录手动抓球位 · 可原地夹球，保持大臂和中臂不动 '+str(pose)
            raise RuntimeError('请先逐步下探到球位，或在已确认的手动抓球位记录 '+str(pose))
        if any(abs(x-y)>30 for x,y in zip(pose,goal)):
            raise RuntimeError('请先原地下探，保持夹爪全开 '+str(pose))
        if self.taught:raise RuntimeError('已有抓球位，重新连接可清除标定')
        # One operator-requested increment only. Do not replay earlier overshoots.
        if goal[1]>970:
            j,target=1,max(970,min(goal[1]-(70 if goal[1]>1110 else 45),pose[1]-36))
            if target-970<32:target=970
        elif goal[0]<2050:
            j,target=0,min(2050,max(goal[0]+40,pose[0]+36))
            if 2050-target<32:target=2050
        else:raise RuntimeError('已到下探标定边界，停止并检查球位')
        if target==goal[j] or abs(target-pose[j])<=30:
            raise RuntimeError('步幅不足，请检查当前落点 '+str(pose))
        result=self.move(j,target,1200,'单步下探')
        if abs(result[2]-1484)>30 or abs(result[1-j]-goal[1-j])>30:
            raise RuntimeError('下探姿态异常 '+str(result))
        self.extension+=((j,target,1200),)
        return '已下探一步，检查指尖和球位 '+str(result)

    @staticmethod
    def near_contact(pose, point):
        return all(abs(pose[j]-point[j])<=15 for j in (0,1))

    def at_manual_contact(self, pose):
        return self.near_contact(pose, self.manual_contact_pose or DEFAULT_GRAB_POSE)

    def check_contact_pose(self, pose):
        if self.mode=='release_here' and self.carry_pose and self.near_contact(pose,self.carry_pose):
            return
        if not self.at_manual_contact(pose):
            raise RuntimeError('偏离手动抓球位 '+str(self.manual_contact_pose or DEFAULT_GRAB_POSE)+'，当前 '+str(pose))

    def check_carry(self, pose):
        if grip_state(pose[2])!='contact':
            raise RuntimeError('未确认夹持，禁止抬升 '+str(pose))
        if self.carry_pose is None:
            self.check_contact_pose(pose)
        elif any(abs(x-y)>limit for x,y,limit in zip(pose,self.carry_pose,(10,10,18))):
            raise RuntimeError('偏离上次持球位置 '+str(pose))

    def raise_step(self):
        pose=self.stable_pose()
        if self.at_manual_contact(pose):
            self.carry_pose=None
        self.check_carry(pose)
        if self.near_ready(pose):return '已持球回到预备位 '+str(pose)
        first=self.at_manual_contact(pose)
        # Clear the surface, then return through the approach corridor.
        for j,goal in ((0,1830),(1,1360),(0,1740),(1,1460),(0,1517),(1,1502)):
            sign=1 if j else -1
            delta=sign*(goal-pose[j])
            if delta<=20:
                continue
            target=pose[j]+sign*min(50 if first else 75,delta)
            self.carry_pose=list(pose)
            result=self.move(j,target,1250,'中臂持球回升' if j else '大臂持球回升',False,12)
            if (sign*(result[j]-pose[j])<8 or abs(result[j]-target)>12
                    or grip_state(result[2])!='contact' or abs(result[1-j]-pose[1-j])>10):
                raise RuntimeError('持球回升反馈异常 '+str(result))
            self.carry_pose=list(result)
            if not self.near_ready(result):
                return '已抬一步，确认球未滑落后再点持球抬一步 '+str(result)
            pose=result
            break
        if not self.near_ready(pose):
            raise RuntimeError('偏离预备位 '+str(pose))
        return '已持球回到预备位，请确认球仍在夹爪内 '+str(pose)

    @staticmethod
    def near_ready(pose):
        return abs(pose[0]-1517)<=30 and abs(pose[1]-1502)<=30

    def route_move(self, pose, *args):
        self.route_base=list(pose)
        try:
            return self.move(*args)
        finally:
            self.route_base=None

    def traverse(self, pose, up, loaded=False):
        expected=[1517,1502]
        steps=[]
        for j,goal,ms in PICK_ROUTE:
            before=expected.copy()
            expected[j]=goal
            steps.append((j,ms,before,expected.copy()))
        for j,ms,before,after in (reversed(steps) if up else steps):
            src,dst=(after,before) if up else (before,after)
            if any(abs(pose[k]-src[k])>30 for k in (0,1)):
                raise RuntimeError('偏离路径 '+str(pose))
            label=('大臂' if j==0 else '中臂')+('回升' if up else '下探')
            first=up and src==list(DEFAULT_GRAB_POSE)
            if first:self.shoulder_report('回升前')
            target=dst[j]
            try:
                pose=self.route_move(pose,j,target,ms,label,False,15 if j==1 or first or dst==list(DEFAULT_GRAB_POSE) else 24)
            finally:
                if first:self.shoulder_report('回升后')
            if loaded:
                if grip_state(pose[2])!='contact':raise RuntimeError('持球反馈丢失 '+str(pose))
                self.carry_pose=list(pose)
            elif abs(pose[2]-GRIPPER_OPEN_PULSE)>30:
                raise RuntimeError('夹爪未张开 '+str(pose))
        return pose

    def pickup(self):
        if self.return_blocked:
            self.shoulder_report('只读复查')
            raise RuntimeError('上次起升异常，已锁定自动动作。请断电排查后重新连接 '+str(self.pose()))
        trial=self.mode=='trial'
        if trial:self.verified_return=False
        if not trial and not self.verified_return:
            raise RuntimeError('请先移走球，完成一次空载自检，再启动全流程')
        pose=self.stable_pose()
        if abs(pose[2]-GRIPPER_OPEN_PULSE)>30:
            raise RuntimeError('请先支撑好球并松爪 '+str(pose))
        if self.near_ready(pose):
            if not trial:
                self.report('追球 · 等待网球')
                self.b.arm_priority.clear()
                self.follow()
                self.prioritize_arm()
                pose=self.ready_pose()
            self.verified_return=False
            self.report('空载下探' if trial else '停车完成，开始捡球')
            pose=self.traverse(pose,False)
        elif not trial or not self.near_contact(pose,DEFAULT_GRAB_POSE):
            raise RuntimeError('请从预备位启动，自检也可从抓球位启动 '+str(pose))
        pose=self.stable_pose()
        if not self.near_contact(pose,DEFAULT_GRAB_POSE) or abs(pose[2]-GRIPPER_OPEN_PULSE)>30:
            raise RuntimeError('偏离抓球位，取消后续动作 '+str(pose))
        if not trial:
            pose=self.route_move(pose,2,GRIPPER_CLOSE_PULSE,1500,'捡球夹合',True)
            if grip_state(pose[2])!='contact' or not self.near_contact(pose,DEFAULT_GRAB_POSE):
                raise RuntimeError('夹持或姿态异常，禁止抬升 '+str(pose))
            self.carry_pose=list(pose)
        pose=self.traverse(pose,True,not trial)
        final=self.stable_pose()
        if not self.near_ready(final) or (abs(final[2]-1484)>30 if trial else grip_state(final[2])!='contact'):
            raise RuntimeError('回升结束姿态异常 '+str(final))
        self.verified_return=True
        return ('空载自检通过，可启动追球捡球抬升 ' if trial else '已回升，确认持球后再对准桶口 ')+str(final)

    def execute(self):
        if self.mode in ('cycle','trial'):return self.pickup()
        if self.mode=='release':
            pose=self.stable_pose()
            if not self.near_ready(pose) and not self.at_manual_contact(pose) and not (
                    self.carry_pose and self.near_contact(pose,self.carry_pose)):
                raise RuntimeError('不在抓球位、持球停点或预备位，取消松爪 '+str(pose))
            self.move(2,GRIPPER_OPEN_PULSE,1500,'松爪')
            self.carry_pose=None
            return '已松爪，请确认球的位置'
        if self.mode=='raise_step':
            return self.raise_step()
        if self.mode=='release_here':
            pose=self.stable_pose()
            self.check_contact_pose(pose)
            self.move(2,GRIPPER_OPEN_PULSE,1500,'原地松爪')
            self.carry_pose=None
            return '已原地张开夹爪'
        if self.mode=='home':return self.home()
        if self.mode in ('lower','teach'):return self.calibrate()
        if self.mode in ('lift','grip_here'):
            manual = self.mode=='grip_here' or self.manual_contact_pose is not None
            pose = self.stable_pose() if manual else self.pose()
            if manual:
                self.check_contact_pose(pose)
                if grip_state(pose[2])=='empty':
                    self.move(2,GRIPPER_OPEN_PULSE,1500,'最大张开')
                elif abs(pose[2]-GRIPPER_OPEN_PULSE)>30:
                    raise RuntimeError('夹爪可能已有夹持，确认持球后请点持球抬一步 '+str(pose))
                self.carry_pose=None
                self.move(2,GRIPPER_CLOSE_PULSE,1500,'原地夹合至最小',True)
                return '夹持反馈在预期范围 · 确认夹住球后点持球抬一步，或原地松爪'
            if (any(abs(x-y)>30 for x,y in zip(pose[:2],self.down_pose()[:2]))
                    or (abs(pose[2]-GRIPPER_OPEN_PULSE)>30 and grip_state(pose[2])!='empty')):
                raise RuntimeError('请先固定下探并检查姿态 '+str(pose))
            if not self.taught:
                raise RuntimeError('请先继续下探并记录抓球位，夹爪保持张开')
            if any(abs(x-y)>15 for x,y in zip(pose,self.contact_pose)):
                raise RuntimeError('偏离记录的抓球位，保持张开 '+str(pose))
            if grip_state(pose[2])=='empty':
                self.move(2,GRIPPER_OPEN_PULSE,1500,'最大张开')
            return self.lift()
        if self.mode=='fixed':
            current=self.stable_pose()
            if grip_state(current[2])=='empty' and all(abs(x-y)<=30 for x,y in zip(current[:2],self.down_pose()[:2])):
                self.move(2,1484,1500,'空夹后张开')
                return '已恢复张开，可继续下探一步'
        self.ready_pose()
        if self.mode == 'drop':
            self.move(2,GRIPPER_OPEN_PULSE,1500,'桶上松爪')
            return '已张开夹爪，请确认球是否入桶'
        if self.mode=='grab' and self.manual_contact_pose is not None and not self.taught:
            raise RuntimeError('仅记录了手动抓球位，请使用原地夹球；自动抓取需要先标定下探路径')
        if self.mode == 'grab' and grip_state(self.pose()[2])=='empty':
            self.move(2,GRIPPER_OPEN_PULSE,1500,'最大张开')
        if self.mode != 'fixed':
            self.report('等待网球 · 请保持场地清空')
            if self.mode == 'grab':
                self.b.arm_priority.clear()
            self.follow()
            if self.mode == 'grab':
                self.prioritize_arm()
        if self.mode == 'follow':
            return '追球完成 · 已停车'
        self.ready_pose()
        if self.mode=='fixed' and grip_state(current[2])=='empty':
            self.move(2,GRIPPER_OPEN_PULSE,1500,'最大张开')
        for joint,target,ms in APPROACH+self.extension:
            pose = self.move(joint,target,ms,'大臂前伸' if joint==0 else '中臂下探')
            if abs(pose[2]-1484)>30:
                raise RuntimeError('夹爪异常，停止下探')
        if any(abs(x-y)>30 for x,y in zip(pose,self.down_pose())):
            raise RuntimeError('抓取姿态异常，取消闭爪')
        if self.mode=='grab' and not self.taught:
            return '尚未记录抓球位，保持张开 · 请继续下探一步并核对球位'
        if self.mode == 'fixed':
            if not self.taught:
                return '已到基础下探位 · 请继续下探一步，直到球心进入两指之间'
            return '已到标定点 · 核对夹爪与球位后再夹取'
        # Reproduce the recorded feedback after following the validated waypoints.
        if any(abs(x-y)>45 for x,y in zip(pose,self.contact_pose)):
            raise RuntimeError('偏离记录的抓球位，保持张开 '+str(pose))
        for joint, target in enumerate(self.contact_pose):
            if abs(pose[joint]-target)>15:
                pose=self.move(joint,target,800,'微调至记录抓球位',tolerance=15)
        if any(abs(x-y)>15 for x,y in zip(pose,self.contact_pose)) or abs(pose[2]-1484)>30:
            raise RuntimeError('抓球位置校验未通过，保持张开 '+str(pose))
        return self.lift()

    def down_pose(self):
        pose = [1517,1502,1484]
        for joint,target,_ in APPROACH+self.extension:
            pose[joint] = target
        return pose

    def lift(self):
        self.move(2,GRIPPER_CLOSE_PULSE,1500,'夹合至最小',True)
        targets = [1517,1502]
        reverse = []
        for j,p,ms in APPROACH+self.extension:
            reverse.append((j,targets[j],ms))
            targets[j] = p
        for j,p,ms in reversed(reverse):
            final = self.move(j,p,ms,'中臂回升' if j==1 else '大臂抬升')
            if not 1250<=final[2]<=1370:
                raise RuntimeError('抬升中夹持位置异常')
        if abs(final[0]-1517)>30 or abs(final[1]-1502)>30 or not 1250<=final[2]<=1370:
            raise RuntimeError('抬升后请检查姿态与夹持 '+str(final))
        return '夹持位置稳定 · 请确认持球，手动驶至桶口'

    def run(self):
        b = self.b
        self.fd = None
        try:
            self.report('板端已接收 · 正在检查关节…')
            with b.arm_lock:
                b.configure_pinmux((0x70, 0x74),2)
                self.fd = b.uart('/dev/ttyS2')
                try:
                    if self.mode != 'follow':
                        self.prioritize_arm()
                    result = self.execute()
                finally:
                    os.close(self.fd)
        except Exception as e:
            result = '中止 · '+str(e)
        finally:
            self.b.arm_priority.clear()
            self.active = False
        self.report(result, True)
