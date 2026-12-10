# 上游与第三方组件

本项目是 AKA-00 的独立桌面交互工具，不是 TGOSKits、StarryOS 或相关上游的官方发行版。

| 项目 | 用途 | 本仓库的边界 |
| --- | --- | --- |
| [rcore-os/tgoskits](https://github.com/rcore-os/tgoskits) | StarryOS、板卡驱动及部署参考 | 不包含内核或 SD 镜像 |
| [drivercraft/ostool](https://github.com/drivercraft/ostool) | 构建、部署与调试参考 | 不打包 ostool；桌面启动监听使用自有串口实现 |
| [BattiestStone4/akars](https://github.com/BattiestStone4/akars) | 相机、模型及 CVI TPU 推理接口 | 板端需要单独部署；worker 使用其库 |
| [milkv-duo/tpu-sdk-sg200x](https://github.com/milkv-duo/tpu-sdk-sg200x) | CVI 运行库、头文件和链接依赖 | 不包含 SDK 动态库或模型 |
| [chenlongos/esp32_base_control](https://github.com/chenlongos/esp32_base_control) | 底盘协议来源 | 不包含 ESP32 固件；更换固件需重新核对协议 |
| [PySide6](https://pypi.org/project/PySide6/) | Qt 桌面界面 | Python 依赖；分发时保留其上游声明 |
| [pyserial](https://pypi.org/project/pyserial/) | Windows 调试串口 | Python 依赖 |
| [OpenCV](https://github.com/opencv/opencv) | 可选二维码识别 | 可选依赖 |
| [FFmpeg](https://ffmpeg.org/) | 厂商 Linux V4L2 MJPEG 采集 | 使用板端已安装程序，不在 EXE 中打包 |
| [OpenSSH](https://www.openssh.com/) | SSH/SFTP | 调用 Windows 系统客户端及板端服务 |

## 常驻推理组件来源

- 上游 `akars` 提交：`fc15c583849a84126a24660e97e983fbf327ff69`。
- 本项目 worker 源文件：`worker/aka-infer-worker.rs`。
- 本仓库附带的 `aka-infer-worker` 是 RISC-V Linux/StarryOS 板端程序，不是 Windows 可执行文件。
- 当前二进制 SHA-256：`7c042c0dfbef98cd78df645a868af793c2cbac4a4ed27dd8014caa0c7a85a75c`。
- 构建依赖 CVI 动态库，二进制没有将本项目文件变成 CVI SDK 的替代品。
- 生成该组件的上游工作树另有底盘串口适配改动；worker 不调用底盘控制路径。构建步骤固定上游提交并仅增加 worker 文件，编译器及依赖变化可能改变产物摘要。

上游项目的代码、商标、模型及第三方库保留各自权利与许可。本仓库没有将上游作品重新声明为自有许可；需要再分发时请核对对应项目和依赖包中的许可文件。当前仓库未为整体另行指定开源许可证。
