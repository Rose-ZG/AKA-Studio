<div align="center">

<img src="logo.svg" width="112" alt="AKA Studio Logo" />

# AKA Studio

**看见机器人，连接每一步。**

面向 AKA-00 的 Windows 桌面交互平台 · 实时画面 · 键盘驾驶 · 三关节控制 · 双系统启动

[![TGOSKits](https://img.shields.io/badge/TGOSKits-OS%20Ecosystem-2563eb?style=flat-square)](https://github.com/rcore-os/tgoskits)
[![StarryOS](https://img.shields.io/badge/StarryOS-SG2002-6366f1?style=flat-square)](https://github.com/rcore-os/tgoskits/tree/dev/os/StarryOS)
[![akars](https://img.shields.io/badge/akars-Camera%20%2B%20TPU-16a34a?style=flat-square)](https://github.com/BattiestStone4/akars)
[![ostool](https://img.shields.io/badge/ostool-Deployment-0891b2?style=flat-square)](https://github.com/drivercraft/ostool)
[![Python](https://img.shields.io/badge/Python-3.11-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![Qt](https://img.shields.io/badge/Qt-PySide6-41CD52?style=flat-square&logo=qt&logoColor=white)](https://doc.qt.io/qtforpython-6/)
[![Platform](https://img.shields.io/badge/Platform-Windows%20x64-111827?style=flat-square)](#快速开始)

[快速开始](#快速开始) · [硬件与板端准备](docs/DEPLOYMENT.md) · [操作方式](#操作方式) · [实测性能](#实测性能) · [常见问题](docs/TROUBLESHOOTING.md)

</div>

---

AKA Studio 将原本分散在串口窗口、SSH 终端和控制脚本里的操作，整理为一个轻量桌面工作空间。你可以一边查看相机和网球识别结果，一边按住 WASD 驾驶，或用独立键位控制三个机械臂关节。

程序名称与 EXE 文件名均不附带版本号。这里发布的是**交互平台**；板端操作系统、`akars`、模型、SDK 和下位机固件需按部署文档独立准备。本项目是个人实机联调工具，和 TGOSKits 等上游相互独立。

## 工作空间

<img src="assets/console.png" alt="AKA Studio：实时画面与键盘控制同页" width="1100" />

| 能力 | 你可以做什么 |
| --- | --- |
| **画面与控制同页** | 查看 640×480 MJPEG，选择目标帧率，直接启用 WASD 和机械臂键盘 |
| **异步 TPU 识别** | 常驻进程复用模型，独立更新检测框、推理耗时与结果年龄 |
| **差速底盘** | W/S 前后、A/D 转向、组合联动；松键停车，取消勾选停用 |
| **三关节长按联动** | U/J 控制 ID 0，I/K 控制 ID 1，O/L 控制夹爪 ID 2；多键同时操作 |
| **主题与 3D 模块介绍** | 浅雾、深墨、暖沙、蓝灰、金砂；可拖动、缩放、选择部件，并查看对应实拍参考 |
| **通用网络配置** | 在“网络”页手动保存 SSID 和密码，生成 `wpa_supplicant.conf`，连接 SSH 后下发到板端受限目录 |
| **多种连接入口** | SSH、公钥身份校验、调试串口、JSON 配置和二维码导入 |
| **启动选择** | 通过串口等待人工电源循环，选择厂商 Linux 或已核验的 StarryOS |
| **系统终端** | 当前系统 SSH 文本 Shell，以及串口登录和启动输出 |

## 快速开始

### 路径 A · 下载即用

1. 从 [Releases](https://github.com/Rose-ZG/AKA-Studio/releases/latest) 下载 **`AKAStudio.exe`** 和 **`SHA256SUMS.txt`**。
2. 在 Windows 10/11 x64 上运行；首次解包可能需要数秒。不需要安装 Python。
3. 电脑与小车连接同一网络，在“设备”中填写主机、端口、用户名、私钥和 `known_hosts`。
4. 点击“连接 SSH”，等待左下角显示**实际板端系统**。
5. 在“控制台”点击“开启画面”，确认图像更新，再按需启用底盘或机械臂按键。

校验下载内容：

```powershell
Get-FileHash .\AKAStudio.exe -Algorithm SHA256
```

把结果与同次发布的 `SHA256SUMS.txt` 比较。下载包不包含你的私钥、热点密码、SD 镜像或模型文件。

> 首次使用前请完成 [板端准备](docs/DEPLOYMENT.md)。EXE 可以免安装运行，但不会自动给空白 SD 卡刷系统，也不会自动烧录 ESP32。

### 路径 B · 从源码运行

建议使用 Windows x64 + Python 3.11。PowerShell 中执行：

```powershell
git clone https://github.com/Rose-ZG/AKA-Studio.git
cd AKA-Studio
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

需要二维码图片或电脑摄像头扫码时再安装可选依赖：

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-qr.txt
```

直接运行源码无需先打包。`Launch.cmd` 使用 PATH 中的 `pythonw`，已有多个 Python 环境时优先用上面的显式解释器命令。

## 连接小车

AKA Studio 面向已经完成板端部署的 AKA-00。建议先阅读 TGOSKits 的 [Proj4 网球机器人上手指南](https://github.com/rcore-os/tgoskits/blob/dev/docs/docs/runtime/proj4/getting-started.md)，按主控平台完成 SD 卡、StarryOS、网络、SSH、模型和运行库准备，再使用本软件进行联调。SG2002 用户可直接参考上手指南的第 6.5 节，了解桌面端连接、画面预览、人工控制和系统选择的操作顺序。

它的主要好处是把原本分散在串口终端、SSH 命令和控制脚本中的常用操作集中到一个 Windows 工作区。用户可以在同一页面查看相机画面和识别结果，同时进行底盘键盘控制或机械臂分段测试。软件还能保存连接参数、导入 JSON 或二维码配置，并提供厂商 Linux 与 StarryOS 的人工电源循环选择入口。

软件不会自动刷写 SD 卡、烧录 ESP32 或修复机械结构。连接状态、检测框和动作回执需要结合板端日志与现场实际动作判断。

### 软件内配置网络

在“网络”页填写配置名称、SSID 和 WPA2-Personal 密码，点击“保存网络”。软件会把配置保存在 `%USERPROFILE%\\.aka-studio\\networks.json`，密码不写入运行日志。需要交给板端时，先连接 SSH，再点击“下发到小车”。配置会以 `0600` 权限写入 `/etc/aka-studio/wpa_supplicant.conf`。

当前版本支持 WPA2-Personal 的 8–63 字符密码。首次使用或板端尚未连接时，可点击“生成配置文件”，通过串口或既有部署流程放入板端。StarryOS 的 `starry_wifi.py` 会优先读取 `/etc/aka-studio/wpa_supplicant.conf`，但开机自动调用脚本仍取决于镜像中的启动脚本。没有小车时请先完成本地保存和配置文件校验，接车后再验证开机配网。

### 板端目录约定

将**与你的系统、运行库匹配**的应用准备在一个目录，例如：

```text
/mnt/data/aka-studio/
├── akars
├── model/
│   └── yolov8n_tennis_v2.cvimodel
└── lib/
    ├── libcviruntime.so
    ├── libcvikernel.so
    └── 其他由你的 SDK 要求的依赖
```

界面“板端应用目录”填写该路径。可使用其他路径；软件不会强制重命名你已有的部署目录。Linux 原图预览使用板端 FFmpeg，StarryOS 使用 `/dev/cvi-usb-camera0` 原生接口。

### SSH 参数

| 字段 | 示例 / 说明 |
| --- | --- |
| 主机地址 | 以小车实际 DHCP 地址为准；示例 `172.20.10.2` |
| SSH 端口 | 厂商 Linux 通常为 `22`；本项目 StarryOS 临时服务为 `2222` |
| 用户名 | 当前实机使用 `root`，须由板端允许公钥认证 |
| 私钥路径 | 你的机器人专用客户端私钥；不使用仓库内置凭据 |
| known_hosts | 已通过可信串口比对主机指纹的记录文件 |
| 主机密钥别名 | 一般留空；只有已有可信记录使用别名时才填写 |
| 板端应用目录 | 如 `/mnt/data/aka-studio` |

默认本地配置目录是 `%USERPROFILE%\.aka-studio`，可通过环境变量 `AKA_STUDIO_HOME` 改变。软件不会为你创建认证密钥。完整的密钥准备、主机指纹核对与 SSH 验收见 [部署文档](docs/DEPLOYMENT.md#2-windows-ssh-准备)。

首次连接会把推理组件上传到板端带摘要的 `/tmp/aka-infer-worker-*` 路径，再部署临时 Python 代理；已有同摘要组件则复用。组件随重启消失。SSH 使用系统 `ssh.exe` / `scp.exe`，必须能从 PATH 调用，并采用严格主机密钥校验。

### JSON / 二维码

导入 [Linux 示例](examples/linux.json) 或 [StarryOS 示例](examples/starryos.json)，修改地址与目录即可。二维码可使用以下 URI：

```text
aka00://172.20.10.2:2222?user=root
```

导入只填写连接参数，不自动执行二维码携带的命令，也不包含密码。

## 操作方式

### 边看画面，边驾驶

在“控制台”勾选**启用底盘 · WASD**。底盘和机械臂控制在同一页面，避免在视频页与单独控制页之间切换。

| 键位 | 动作 |
| --- | --- |
| W / S | 前进 / 后退 |
| A / D | 左转 / 右转 |
| W+A、W+D | 前进时转向 |
| S+A、S+D | 后退时转向 |
| 松开方向键 | 停车，保留启用状态 |
| 取消勾选 / 顶部停止按钮 | 停用底盘 |

速度范围为 **15–60%**，默认 **25%**。这是控制百分比，不是米/秒或已标定轮速。页面失焦、进入连接/终端页或断线会清理按键并进入停车路径。输入框里打字不会触发机器人控制。

### 三段机械臂按键

在“控制台”勾选**启用机械臂按键**：

| 关节 | 正向操作 | 反向操作 |
| --- | --- | --- |
| 0 · 底部大臂 | U 抬升 | J 下降 |
| 1 · 中段臂 | I 抬升 | K 下降 |
| 2 · 夹爪 | O 张开 | L 夹合 |

按住持续运行，松开更新停止目标；三段可同时操作，也可与 WASD 联动。机械臂速度为 **10–550 脉宽单位/秒**，默认 120，不是角度、扭矩或 PWM 电压。2 号夹爪统一使用 `1315` 脉宽张开、`870` 脉宽夹合，O 增大脉宽，L 减小脉宽。1 号和 0 号继续使用各自的脉宽范围。

控制器只保留最新意图，键盘心跳不重复排队写电机速度；底盘与机械臂分别运行工作线程。速度不变时仍发送独立状态心跳，兼容下位机静默看门狗。视频通过独立 SSH 管道传输，不与控制消息混合输出。机械臂使用约 100 ms 的短段目标，并读取真实位置，连续无进展则停用该次长按。松键仍受网络、当前串口事务和机械惯性影响；界面“控制确认往返”不等于实际运动延迟。任何读回失败需停止操作，查看日志；异常恢复后先松开全部按键再重试。勾选手动底盘或机械臂控制时暂停 TPU 识别、保留原图预览，等待“手动控制就绪”再按键；取消两项手动控制后恢复识别。当前在途推理结束前不接受运动意图。

当前实车 0 号臂前伸后无法自行抬升，尚未定位供电、扭矩或机械阻力原因。提高速度不会修复这一问题，完整自主捡球仍待实机验收。界面和 3D 动画不提供“抓取成功”的判定。

### 主题与机器人 3D

在左下角选择“浅雾”“深墨”“暖沙”“蓝灰”或“金砂”，选择会保存。进入“结构”，拖动旋转、滚轮缩放、点击部件或右侧模块列表查看名称、功能和实拍参考，可切换关节演示、自动环绕和展开结构层。

模型根据实车照片以程序几何绘制，离线运行，不下载外部模型。它是结构介绍，不是精确尺寸复刻、实车姿态遥测或数字孪生。动画只发生在软件中，不发送机器人动作。

### 选择下次启动系统

1. 接入主控调试 UART 的 USB 转串口，选择实际 COM 端口，关闭其他串口工具。
2. 左下角下拉框选择**厂商 Linux**或**StarryOS**。
3. 看到“等待手动断电再上电”后，由你断开小车主电源，再重新上电。
4. 等待启动结果；软件自动填入对应 SSH 端口并尝试连接。需要重新选择时可取消监听。

**重要前提：** 当前 StarryOS 自动启动配置固定对应本项目实测 SD 基线，包含文件位置、大小、FIT 内核摘要和只读诊断参数。它不是任意 StarryOS 镜像通用启动器。首次复现请先阅读 [启动基线说明](docs/DEPLOYMENT.md#4-starryos-启动基线)，用串口逐项验收后再修改 `boot_control.py`。厂商 Linux 分支沿用默认启动流程，不执行 `saveenv`。

## 实测性能

以下为 **SG2002 + 同一台 AKA-00 + 640×480 MJPEG** 的短时实测，采集链路与窗口绘制分别统计：

| 系统 / 模式 | 样本 | 接收 FPS | 推理耗时中位数 |
| --- | --- | ---: | ---: |
| StarryOS · 纯预览 | 120 帧 / 11.984 s | **9.93** | — |
| StarryOS · 异步识别 | 74 帧 / 12.141 s | **6.01** | 535.5 ms |
| 厂商 Linux · 异步识别 | 155 帧 / 12.032 s | **12.80** | 198 ms |

StarryOS 下实际 Qt 窗口连续绘制 50 帧，滚动指标约 3.4–5.8 FPS。界面目标选项 20 FPS 不是达到 20 FPS 的保证。默认识别约每秒采样一次；预览、推理和绘框独立进行，超过 2 秒的识别框不再显示。短时样本不等于长时稳定性验收。

### 数据如何流动

```mermaid
flowchart LR
    Camera[USB 摄像头] --> Capture[持续 MJPEG 采集]
    Capture --> Preview[二进制 JPEG 预览]
    Capture --> Latest[只保留最新推理帧]
    Latest --> TPU[常驻模型 / SG2002 TPU]
    TPU --> Boxes[帧号、检测框、耗时]
    Preview --> SSH[SSH 通道]
    Boxes --> SSH
    SSH --> UI[Windows Qt 显示与绘框]
    UI --> UART[底盘 / 舵机 UART]
```

## 开发与打包

```powershell
# 在已创建的虚拟环境中
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv\Scripts\python.exe -m unittest discover -s . -p "test_*.py" -v
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm --distpath release --workpath build AKAStudio.spec
```

输出为 `release/AKAStudio.exe`。或者激活虚拟环境后运行 `scripts/build.ps1`，同时生成 SHA-256 文件。新构建不会覆盖你电脑中正在运行的旧进程。

常驻推理工作进程的源码、固定上游提交和构建入口见 [worker 构建说明](docs/WORKER.md)。不具备交叉编译环境时，可先使用附带组件；没有该组件时，源码运行仍可连接和预览，识别退回逐帧 `akars detect`，效率较低。

## 仓库结构

```text
AKA-Studio/
├── app.py                  # Windows UI、键盘控制、SSH 与视频解析
├── agent.py                # 板端临时代理：采集、推理调度、UART
├── boot_control.py         # 人工电源循环后的系统启动选择
├── starry_wifi.py          # 从板端已有配置恢复 WPA2
├── aka-infer-worker        # 已编译的 RISC-V 常驻推理组件
├── worker/                 # worker 源码
├── examples/               # 不含凭据的连接配置
├── scripts/                # Windows 打包 / Linux 交叉构建
├── docs/                   # 部署、排障、构建说明
├── assets/                 # 界面配图
└── test_*.py               # 离线回归测试
```

## 验证边界

- 已验证：双系统 SSH、原图与识别、启动选择后的电源循环、底盘短时动作反馈、键盘组合与停止路径、EXE 启动及资源一致性。
- 本次键盘改版完成 **16 项离线回归测试**；没有把离线模拟等同实车机械臂成功。
- 待完成：ID 0/1 机械臂不动作定位、完整抓取与投放、60% 高速实车验收、StarryOS 整车持续追球和长时异常恢复。
- 系统终端为文本命令通道，不提供完整 PTY；不适合 `vim`、`top` 等全屏交互。
- 软件停车与链路看门狗不是物理断电的替代品。更换底盘固件、舵机或引脚后，请先核对协议与真实运动范围。

## 上游与致谢

本项目依托 [TGOSKits / StarryOS](https://github.com/rcore-os/tgoskits) 的操作系统与驱动生态，参考 [Proj4 上手指南](https://github.com/rcore-os/tgoskits/blob/dev/docs/docs/runtime/proj4/getting-started.md)，使用 [akars](https://github.com/BattiestStone4/akars) 的板端应用接口和 [CVI TPU SDK](https://github.com/milkv-duo/tpu-sdk-sg200x)，并参考 [ostool](https://github.com/drivercraft/ostool) 与 [ESP32 底盘工程](https://github.com/chenlongos/esp32_base_control)。上方标签均可点击进入对应项目。

第三方组成、常驻组件来源和许可边界见 [THIRD_PARTY.md](THIRD_PARTY.md)。本项目不宣称为上述上游的官方产品，也没有将其许可重新声明为本项目许可。

---

<div align="center">
<sub>AKA Studio · 从看见，到控制，再到可复现。</sub>
</div>
