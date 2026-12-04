# steamos-wled

[English](README.md) | 简体中文

本项目改编自 Valve Steam Machine 的 LED 灯带内核驱动
（`evlaV/linux-integration` 中的 `drivers/leds/rgb/leds-valve.c`），
用于通过 WLED 驱动任意长度的 DIY 灯带。本项目属于衍生作品，并非独立重写；
请先阅读下文的“许可证与致谢”。

```
steamos-wled/
├── install.sh                  # 一键安装
├── uninstall.sh                # 卸载并恢复安装前备份
├── load-module.sh              # 服务启动时按需构建并 insmod
├── steamos-wled.service
├── kernel/                      # 内核模块、Kbuild 和 udev 规则
├── manager/                     # 中英文桌面设置与卸载界面
├── lib/                         # 发行版检测和桌面快捷方式辅助逻辑
├── tests/                       # 安装器平台测试
├── bridge/                      # LED 数据桥接与 WLED/USB 输出
├── spoof/                       # 仅对 Steam 呈现 SteamOS 身份
└── tools/led_watch.py           # 原始 LED 帧流诊断工具
```

## 许可证与致谢

`kernel/steamos_wled.c` 与其改编来源一样采用 GPL-2.0+。
`led-class-multicolor` 注册逻辑以及自定义 sysfs 属性组的结构
（`effect`、`delay`、`breath_*`、`patrol_num`、`color_shift`、
`brightness_scale`、`enabled`）直接改编自：

> `drivers/leds/rgb/leds-valve.c`，“Valve LEDs driver”  
> Copyright (C) 2025 Valve Corporation  
> 作者：Robert Beckett \<bob.beckett@collabora.com\>  
> https://github.com/evlaV/linux-integration（GPL-2.0+）

本项目原创部分主要是由用户空间提供支持的帧缓冲区、misc 字符设备、
通信格式以及 `steamos_wled_bridge.py`。这些部分在真实硬件驱动中没有
对应实现，因为 Valve 的驱动是通过 I/O 端口与 EC 通信。

## 工作原理

```
 sysfs（led-class-multicolor）       /dev/steamos_wled          WLED 设备
 /sys/class/leds/valve-leds[0..N]    （misc 字符设备）          （ESP32，DNRGB
        ↑ effect、delay、patrol_num        ↓ 阻塞 read()          UDP :21324）
        breath_*、color_shift         steamos_wled_bridge.py  ────────────────→
        brightness_scale、enabled     （本仓库的用户空间程序）
               ↑
       本项目内核模块
       steamos_wled.c
```

这里有两个不同的设备名称：LED classdev 命名为 `valve-leds[N]`，
与 Valve 的 `leds-valve.c` 一致。真实驱动只会绑定到符合 DMI 条件的
Valve 硬件，因此在其他设备上不会发生冲突；保持名称一致也让使用固定
路径的 SteamOS 组件有机会找到该设备。misc 桥接设备名为
`steamos_wled`，因为真实硬件没有可匹配的对应设备。

**Steam 自带的 LED 设置界面要求 Steam 认为当前系统是 SteamOS。**
已确认 Steam 客户端会通过 `Plat_IsSteamOS()` 限制一部分 SteamOS 专属
功能；该判断检查 `/etc/os-release` 中的 `ID=`，而不是 DMI 或硬件型号。
在 Bazzite 测试时，即使 sysfs 设备名称和权限正确，Steam 的灯光设置也
不会写入 `valve-leds[N]`；通过兼容启动器向 Steam 呈现 SteamOS 身份后，
灯效选择和逐灯颜色控制才会工作。只匹配 classdev 名称本身并不足以启用
Steam 设置界面。

内核模块只负责提供与 `leds-valve.c` 形状一致的接口，并将状态变化交给
用户空间；它不处理网络或动画。网络输出与动画由 `steamos_wled_bridge.py`
负责。这样内核部分更小、更容易审查，也可以保持加载状态。

### 数据格式

`kernel/steamos_wled.h` 定义了完整结构。每次从 `/dev/steamos_wled`
读取时会得到一帧：8 字节头部（`enabled`、`effect_index`、`delay`、
`breath_offset`、`breath_level`、`patrol_num`、`color_shift`、
`brightness_scale`），再跟随 2 字节小端序的 `num_leds`，以及
`num_leds * 3` 字节的 RGB 数据。RGB 表示每颗 LED 当前的颜色，
只有在 `manual` 模式下才有意义。

灯珠数也可以从 `/sys/module/steamos_wled/parameters/num_leds` 单独读取。
桥接程序会在打开字符设备之前读取它，以正确设置帧缓冲区大小。

### 哪些效果是原生的，哪些是近似实现

`effect_index` 和 `delay`、`patrol_num`、`breath_offset`、
`breath_level`、`color_shift` 等参数的名称和结构与真实驱动一致；
但 `patrol`、`breath`、`rainbow`、`demo` 的具体曲线很可能是在 Valve EC
固件的机器码中实现的。

- **`manual`** 是精确透传：写入单颗 LED 的 `brightness` 或
  `multi_intensity` 的值会原样从另一端输出。
- **`patrol`、`breath`、`rainbow`** 是本项目在
  `steamos_wled_bridge.py` 中重新实现的效果，参考 Valve 宣传图片并依据
  参数名称调整，目标是视觉效果接近，不保证与原固件逐字节一致。它们会
  使用 Steam 写入的各灯颜色；只有尚未设置颜色时才使用预设颜色。
- **`factory`、`demo`** 尚未实现。桥接程序会记录警告并关闭输出；目前
  没有足够参考来确定这些效果的具体表现。

`delay` 的方向和范围已通过 Steam 速度滑块、`dmesg` 以及
`leds-valve.c` 交叉确认：

- 原生范围是 **0 到 20**。Steam UI 中看到的 1–100 数值应是客户端侧的
  “Speed” 百分比，写 sysfs 前会缩放到原生范围。
- `patrol` 和 `rainbow` 的 `delay` 越大，速度越慢。真实硬件上的
  `breath` 则相反；本项目为了不同效果操作一致，统一采用前一种方向。
- 桥接程序用 0–20 范围内的线性插值映射速度/周期
  （`linear_from_delay()`），而不是 `speed = k / delay`，避免滑块变化
  集中在某一端。

### Steam 设置界面提供哪些灯效

内核 `effect` 属性接受下列名称，但 Steam 的“设置 > 自定义”面板只提供
四种效果和关闭选项：

| Steam 界面名称 | 写入的 `effect` 值 |
| --- | --- |
| 纯色 | `normal` |
| 呼吸 | `breath` |
| 彩虹 | `rainbow` |
| 巡逻 | `patrol` |
| 关闭/取消 | `off` |

该列表是 Steam 客户端中的固定列表，不是根据 `effect_index` 自动生成的。
`factory` 和 `demo` 是内部/OEM 状态；`manual` 是客户端逐灯写颜色时使用
的模式，不会作为用户可选效果出现。Steam UI 以外的额外效果需要由桥接程序
提供。

### 下载进度灯效

下载进度条不是一个 `effect` 值，接口中也没有单独的进度数字。Steam 会切换
自己的 LED 管理模式（`SetManagerMode` 的 `2` 表示空闲、`3` 表示下载、
`4` 表示自定义），然后在下载期间以 `manual` 模式逐颗写入 LED 颜色，
让亮起的灯珠沿灯带移动。

- 内核模块和桥接程序不需要单独处理下载进度；逐灯写入会变成普通的
  `manual` 帧，并照常发送到 WLED/USB。
- 是否触发下载灯效由 Steam 客户端决定。如果客户端没有进入下载模式，
  它就不会写入，桥接程序也没有帧可转发。目前已知只有 SteamOS 身份检查
  会启用 Steam 的自定义灯效面板；下载模式在真实 Steam Machine 上观察到，
  尚未在所有硬件验证，也不能由桥接程序主动触发。

如果下载时灯带没有进度显示，关键是确认 Steam 有没有写入帧。可以看桥接
程序日志，或使用下文的 `tools/led_watch.py`。

## 一键安装

在 SteamOS 3.x、Bazzite（或其他 rpm-ostree Fedora 系统）、Nobara、
CachyOS 上以 root 运行安装器：

```sh
sudo ./install.sh --wled 192.168.1.50 --num-leds 8
```

安装器会检测发行版，并在询问配置前准备内核构建环境：

| 发行版 | 安装器行为 |
| --- | --- |
| **SteamOS** | 临时关闭 `steamos-readonly`，安装 `base-devel`、匹配的 `linux-neptune-*-headers`、Tkinter 和 polkit，然后在退出时恢复只读状态。SteamOS 已有 `ID=steamos`，所以跳过兼容启动器。 |
| **Bazzite / rpm-ostree** | 只通过 `rpm-ostree` 分层安装缺少的 `kernel-devel`、`gcc`、`make`、Python/Tkinter 和 polkit。若有软件包需要分层，会提示重启；重启后再次运行相同命令。 |
| **CachyOS / Arch** | 找出当前内核所属的软件包（例如 `linux-cachyos`、`linux-cachyos-lts`），安装匹配的 `*-headers`、`base-devel`、Tkinter 和 polkit。若内核由 Clang 构建，则根据内核配置检测并安装/使用 Clang 和 LLVM。 |
| **Nobara / Fedora** | 安装 `kernel-devel-uname-r == $(uname -r)`；若不可用则使用默认 `kernel-devel`，并安装 `gcc`、`make`、Python/Tkinter 和 polkit。 |

### 自动兼容性检查

[兼容性工作流](.github/workflows/compatibility.yml) 会运行 Python 测试和
Shell 检查，覆盖 SteamOS、Bazzite、Nobara、CachyOS 的发行版检测分支，
并通过模拟 `pacman` 测试 SteamOS/CachyOS 的内核头文件选择。它还会在
临时内核构建环境中验证产物被放入 `kernel/.build/`，并可由
`make clean` 清除。工作流还会在
Fedora 和 Arch 容器中安装管理器依赖，以验证软件包名称、Tkinter 和
polkit 是否可用，无需在本机安装这些系统。

这些测试不会加载内核模块，也无法完全模拟实际运行内核、Secure Boot、
systemd 或 Steam 会话。此类情况仍需在匹配的机器或一次性虚拟机中验证。
CI 能尽早发现常见安装器和软件包问题，但不代表所有硬件都完全兼容。

内核模块始终在 `/opt/steamos-wled/kernel` 中构建并通过 `insmod` 加载，
不会写入 `/lib/modules`。这使其可以安装在不可变系统上。内核升级后，
若 `.ko` 与运行内核不匹配且对应头文件已安装，桥接服务会在启动时自动
重新构建模块。如果缺少匹配的头文件，服务日志会说明缺少什么；安装头文件
后重启 `steamos-wled.service` 或重新运行安装器。

启用 Secure Boot 时，模块必须由固件信任的密钥签名。若存在 Fedora
`akmods` 密钥（Nobara 和部分 Bazzite 配置），安装器会尝试使用它；否则
请使用已注册的密钥签名，或关闭 Secure Boot。

兼容启动器需要原生 Steam（`/usr/bin/steam`）。Flatpak 版 Steam 在沙箱中
无法访问本项目的内核设备。

不带命令行选项时，安装器会交互式显示默认配置：

- 输出方式：`wled`、`usb` 或 `both`
- WLED IP 地址和 UDP 端口
- USB 串口设备、波特率和协议
- 实际输出 LED 数量

按 Enter 使用显示的默认值。命令行参数会覆盖对应的提示。使用
`--no-prompt` 可进行无人值守/脚本安装，例如：

```sh
sudo ./install.sh --no-prompt \
  --output-mode usb \
  --usb-device /dev/ttyACM0 \
  --usb-protocol adalight \
  --usb-baud 115200 \
  --num-leds 64
```

安装器会立即启用并启动 LED 桥接服务。在 Bazzite、Nobara 和 CachyOS 上，
安装器会创建 `/usr/local/bin/steam-steamos-wled` 和
`/usr/local/bin/steam` 符号链接，使桌面模式以及通过 `PATH` 解析
`CLIENTCMD="steam ..."` 的游戏模式会话都通过兼容启动器启动 Steam。
若原先存在 `/usr/local/bin/steam`，安装器会备份它，卸载时恢复。

如果系统 Steam 快捷方式直接运行 `/usr/bin/steam`，安装器也会为检测到的
桌面用户在 `~/.local/share/applications` 创建快捷方式覆盖项，使其改用
兼容启动器；不会修改系统软件包的快捷方式文件，卸载时会恢复或移除此覆盖项。

安装器默认会询问是否在桌面登录时自动启动 Steam（默认启用）；可用
`--no-steam-autostart` 禁用，或用 `--steam-autostart` 无提示启用。
自动启动会打开 Steam 主窗口，而不是静默启动到托盘。原生 Steam 不存在时
会跳过兼容启动器。SteamOS 跳过桌面启动器和自动启动设置。

在桌面模式下，可以从应用程序菜单打开 **SteamOS WLED Settings** 配置输出。
点击 **Save and Apply** 会验证参数、写入配置并重启服务。在非 SteamOS
系统上，管理器还允许切换 Steam 桌面登录自动启动。SteamOS 保存配置时会
临时解除只读状态，并在完成后恢复原状态。管理器会根据桌面语言默认选择
中文或英文，也可手动切换；选择会保存给当前桌面用户。

使用 `--output-mode usb` 或 `--output-mode both` 可启用 USB 串口输出。
所有选项见 `sudo ./install.sh --help`。

当使用 `--output-mode both` 时，WLED 和 USB 输出互相独立：任一设备无法
连接时，只有该路停止输出，另一条仍继续工作，服务不会退出。USB 设备会
按需打开，并每 5 秒重试；重新插入后可自动恢复。可在日志中查找
`USB serial device ... unavailable` 或 `Disabling ... LED output`。
不同输出由独立线程发送，某一路阻塞不会拖慢另一路。

### 卸载

```sh
sudo ./uninstall.sh
```

卸载器会停止桥接服务和冲突的旧服务，卸载虚拟 LED 模块，并依据安装前清单
恢复或删除项目文件。它还会恢复此前记录的旧服务启用/运行状态以及被替换的
`/usr/local/bin/steam`。在 SteamOS 上，它会临时关闭 `steamos-readonly`，
完成后恢复原状态。新版本安装会依据清单恢复安装前的配置和项目文件；
没有清单的旧版本默认保留 `/etc/steamos-wled.conf`，可传入
`--remove-config` 删除。

卸载不会自动移除系统构建工具、Python/Tkinter、polkit 或内核头文件。

SteamOS 兼容功能使用 `LD_PRELOAD` shim；**不会改写系统的
`/etc/os-release`**。shim 只向 Steam 呈现 SteamOS 身份，文件位于
`/opt/steamos-wled/spoof`。

## 手动构建内核模块

标准的外部 kbuild 模块构建方式：

```sh
cd kernel
make                                    # 针对当前运行内核构建 .build/steamos_wled.ko
sudo modprobe led-class-multicolor      # 依赖模块，系统不一定自动加载
sudo insmod .build/steamos_wled.ko num_leds=17
```

Kbuild 产物统一放在 `kernel/.build/`，不会与源文件混在一起。
运行 `make clean` 可清除此构建目录。

`led-class-multicolor` 提供本模块需要的
`led_mc_calc_color_components` 和
`devm_led_classdev_multicolor_register_ext`。若依赖尚未加载，
`insmod` 会报 `Unknown symbol`；可在 `dmesg` 查看详情。

也可以使用 Makefile 提供的快捷目标，它会自动加载依赖：

```sh
make load NUM_LEDS=17     # 构建并 insmod
make reload               # rmmod、重新构建并 insmod
make unload
```

### 默认权限

`/dev/steamos_wled` 和 LED classdev 的 sysfs 属性（`effect`、
`multi_intensity`、`brightness` 等）默认归 root 所有。这适合通过 sudo
手动测试，但会阻止普通用户运行的程序（包括 Steam 客户端和
`steamos_wled_bridge.py`）访问设备。

模块会将 misc 设备节点设为 `0444`（只读即可，因为
`sw_dev_fops` 不实现 `write`）。classdev sysfs 属性有些由本模块创建，
有些由 `led-class-multicolor` 核心创建，因此通过 udev 规则统一处理：

```sh
cd kernel
make udev-install
```

此设置只需执行一次，会在重启和模块重新加载后继续生效。

### SteamOS 特有注意事项

`KDIR` 必须指向与当前运行内核**完全匹配**的头文件：Valve 使用
`neptune` 分支，通用 Arch `linux-headers` 并不匹配。Valve 以版本化软件包
发布对应头文件（例如 `linux-neptune-61-headers`、
`linux-neptune-72-headers`），`install.sh` 会检测当前内核并选择对应软件包。

还需注意：

- 安装头文件或重建模块时必须解除根文件系统只读状态。安装器会自动处理，
  并在退出时恢复原状态。
- SteamOS 系统更新会替换根文件系统。系统更新后请重新运行
  `sudo ./install.sh`，使头文件和 `/opt/steamos-wled` 与新内核匹配。

模块在 `/opt/steamos-wled/kernel` 中构建，并由 `steamos-wled.service`
通过 `insmod` 加载，因此不会修改 `/usr/lib` 下的文件。加载器位于
`/usr/local/bin/steamos-wled-load-module`；若内核已更新且匹配的头文件
已安装，它会在服务启动时重新构建模块。这解决了 SteamOS 每次内核更新
都需要重建模块的问题，无需引入 DKMS。

桥接服务以 root 运行，因为 `ExecStartPre` 需要 root 权限来加载模块。
Steam 本身仍以桌面用户运行，并通过 udev 修改权限后的 sysfs 属性访问 LED。

## 运行桥接程序

```sh
python3 bridge/steamos_wled_bridge.py --wled 192.168.1.50
```

除 Python 3 标准库外不需要额外依赖。使用 `--debug` 输出详细日志；
使用 `--device` 或 `--port` 可指定非默认路径/端口。按 Ctrl+C 可正常退出，
退出前会关闭灯带。

### 单元测试

```sh
cd bridge && python3 -m unittest -v
```

测试纯逻辑，包括 `linear_from_delay()`、`apply_gamma()`、
`dial_response()`、`remap_rgb()` 和 `FrameStats` 的速率/灯条/边缘计算，
不涉及线程、套接字或内核模块。

### 尚无真实 LED 时的测试

模块加载后，可以手动控制 `manual` 模式，在连接 WLED 前检查整个链路：

```sh
echo manual | sudo tee /sys/class/leds/valve-leds\[0\]/effect
echo "255 0 0" | sudo tee /sys/class/leds/valve-leds\[0\]/multi_intensity
echo 255 | sudo tee /sys/class/leds/valve-leds\[0\]/brightness
```

若桥接服务运行并连接到真实 WLED 设备，LED 0 应显示为纯红色。
`effect` 在所有 LED class device 之间共享（与真实驱动相同），所以只需设置一次。

## 故障排查

桥接程序和内核模块是两层独立链路；一层看到了写入，不代表另一层也收到，
因此故障时应分别检查。

**桥接程序（Python 用户空间）：** 使用 `--debug` 开启详细日志：

```sh
python3 bridge/steamos_wled_bridge.py --debug --wled 192.168.1.50
```

默认 info 级别下，有帧到达时每秒只记录一条汇总，而不是每帧都记录：

```
218 frames/s effect=manual lit=7/17 - Steam is driving the strip
```

帧速率和灯条进度是接口中观察下载进度的方式。`lit` 表示显示有效亮度的
LED 数；如果帧速率保持数百帧/秒且亮灯数量逐渐增加，说明 Steam 正在绘制
进度条。动画速度期间以及从动画到静止的转换会以 info 记录；较慢的变化
只记入 debug，因此一次性设置灯效不会产生大量日志。开启 `--debug` 后，
还会输出每帧的完整头部和每颗 LED 的紧凑十六进制 RGB 值
（每颗 LED 为 `rrggbb`）。

Python 程序不会热更新。更新桥接程序代码后，需要真正重启正在运行的进程；
否则旧进程会继续执行旧代码，而且不会提示版本过期。

**原始帧流：** 若要确认 Steam 有没有写入数据，可绕过桥接程序直接读取设备。
misc 设备只允许一个读取者，因此先停止服务：

```sh
sudo systemctl stop steamos-wled
python3 tools/led_watch.py            # 可加 --raw 输出每帧，--duration 30 限制时长
sudo systemctl start steamos-wled
```

它会输出帧速率、灯条状态，并在效果或参数改变时记录一行，便于区分
“Steam 没有写入”和“桥接程序没有转发”。

**内核模块：** `enabled`、`effect`、通用字节字段和逐灯
`brightness_set` 等写入路径都有 `dev_dbg()` 跟踪。跟踪默认关闭；
启用后可以确认写入是否到达驱动：

```sh
echo 'module steamos_wled +p' | sudo tee /sys/kernel/debug/dynamic_debug/control
sudo dmesg -wH
```

这是判断写入有没有到达驱动的可靠方式，可区分“属性没有被写入”和
“写入了但桥接程序、WLED 或权限处理失败”。它也用于确认：Steam 真实的
自定义界面只有在 `Plat_IsSteamOS()` 判断通过后才会写入 `valve-leds[N]`；
`-testled` 创建的测试条目并不会访问真实设备。

### 服务不断重启时

先确认 systemd 实际运行的内容：

```sh
systemctl cat steamos-wled
journalctl -u steamos-wled -n 40 --no-pager
```

旧版安装器生成的 unit 可能会给 `--wled` 传入空占位符
（例如 `... --wled --port 21324 ...`），导致 argparse 报
`argument --wled: expected one argument` 并以退出码 2 退出，systemd 随后
不断重启。重新运行 `sudo ./install.sh` 以更新 unit，并优先将连接信息保存在
`/etc/steamos-wled.conf`，不要在 unit 中覆盖它。`--wled ""` 会回退到配置
文件；但完全缺少参数值时无法恢复。

## Steam 客户端验证记录

本节记录对 Steam 客户端行为的实际测试和逆向观察。Steam 的 LED 控制不是
由 `steamos-manager` 的 D-Bus 接口提供，而是在客户端 `steamui.so` 中实现：
包括 `CLEDController`、`CLEDDeviceSysfs`，以及供客户端 WebUI 使用的
`LEDManager` RPC（`GetState`、`SetEnabled`、`SetColor`、`SetSpeed`、
`SetEffect`、`SetBrightness`、`NotifyStateChanged`）。

客户端使用的主要 sysfs 路径包括：

```
#LED_JoystickRing   /sys/class/leds/go_s:rgb:joystick_rings
#LED_FrontBar       /sys/class/leds/valve-leds
```

客户端也支持通过 `/sys/class/leds/*` 枚举设备的隐藏启动参数
`-led-enumerate-sysfs-all`。`valve-leds` 前缀和 `%s[%d]` 格式与
`steamos_wled.c` 注册的名称一致。字符串中没有发现附近有
`sys_vendor`、`product_name`、`Fremont`、`F7F` 或 DMI 条件；这支持客户端
按设备路径识别的判断，但单独来看并不能完全证明这一点。

Steam UI 中的灯效名称包括 `patrol`、`breathe`、`rainbow`、`solid`，
并不完全等同于内核枚举的 `patrol`、`breath`、`factory`、`normal`、
`off`、`rainbow`、`demo`、`manual`。可能的解释是 UI 只显示用户可选的
子集，并在写入 sysfs 前转换成内核使用的名称。

客户端字符串还包含两个隐藏启动参数：

```
-testled                   创建一个测试 LED 设备
-led-enumerate-sysfs-all   枚举所有 sysfs LED 设备
```

测试发现：

- `-testled` 会让 Big Picture 自定义菜单出现“Test LED”和
  “Test LED Multi”。没有它，即使设置了 `-led-enumerate-sysfs-all` 和
  `SteamDeck=1`，测试项目也不会出现；仅使用
  `-led-enumerate-sysfs-all` 也不会让真实 `valve-leds[N]` 出现在界面中。
- 点击“Test LED Multi”时，`valve-leds[0]` 的 sysfs 属性没有写入记录。
  通过内核 dynamic debug 确认，即使权限正确也没有写入。
- 因此这些测试条目是内存中的模拟设备，不是对 `/sys/class/leds/*` 的实际
  枚举；它们不会控制真实灯带。

进一步检查发现 Steam 的 `Plat_IsSteamOS()`（以及
`Plat_IsSteamOSGameMode`、`Plat_IsGamescope`、
`Plat_IsSteamOSManagementEnabled` 等相关函数）会限制多个 SteamOS 专属功能。
在测试的客户端版本中，Steam 自带灯效自定义功能受 SteamOS 身份影响。

**兼容启动器的测试结果：** 在 Bazzite 等非 SteamOS 系统上，项目使用
`LD_PRELOAD` shim 只对 Steam 进程呈现 SteamOS 身份，不修改系统的
`/etc/os-release`。通过该启动器启动 Steam 后，真实的效果选择和逐灯颜色
控制能够写入 `valve-leds[N]`，并可由桥接程序输出到真实 WLED 灯带。

历史上也曾通过临时 bind mount `/etc/os-release` 验证该身份判断；但此文件
会被 `rpm-ostree`、Flatpak、PackageKit 等多个系统组件读取，因此不建议把
这种方式作为日常配置。请使用项目兼容启动器，且不要长期将伪造的
`os-release` 挂载到系统路径。

## 曾考虑的替代方案：OpenRGB + 主板 ARGB 接口

在选用 ESP32 + WLED 之前，也评估过将灯带直接接到主板 5V ARGB 接口，
再由 OpenRGB 驱动。ARGB 通常采用 5V 单线 WS2812B/WS2811 系列协议，
标准 WS2812B 灯带可直接连接三针 5V ARGB 接口。OpenRGB SDK 使用有版本
定义的 TCP 二进制协议（默认端口 6742），也有成熟的 Python 客户端
`openrgb-python`。

主要问题在 Linux 主板硬件支持：根据 OpenRGB 文档，ASUS 和 ASRock 的
部分 RGB 控制器位于未被标准 Linux 内核开放的 SMBus 接口后面。
OpenRGB 需要额外的内核补丁来开放相关 SMBus 接口，该补丁并未进入主线
内核。采用此方案还可能需要在 Valve 的 `neptune` 内核上叠加第二个外部
补丁，并增加每次 SteamOS 内核更新后的维护负担；类似 AM5 主板也有
OpenRGB 与 amdgpu-DM I²C 兼容性问题的用户反馈。

因此目前仍以 **ESP32 + WLED** 为主要方案：只需本项目的一个内核模块，
无需额外补丁，也不依赖主板厂商特有的 SMBus 行为。OpenRGB 方案可作为
未来移除 ESP32 的扩展方向，但目前不是更可靠的替代方案。

## 许可证

本仓库采用的许可证及第三方代码归属请参阅仓库中的 [LICENSE](LICENSE)
文件和上方“许可证与致谢”一节。
