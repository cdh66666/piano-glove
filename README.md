# 钢琴手套 · Piano Glove

<p align="center">
  <img src="docs/img/hero.jpg" width="860" alt="钢琴手套实物">
</p>

## 五指指套版 · 2026-12-26

手指从拇指到小指对应 ID 1–5，拇指只有按键轴。台式 USB 使用 [五指轻弹](host/mini-five.html)。启动串口桥后在本机访问 [调试台](http://127.0.0.1:8123/mini-five.html)。页面不会在打开时自动试动。

- **固件**　r35 可逐指记录抬起、按下。r36 增加单指抬起归位和轻微偏离时的回位检查。r36 仍待实机验证。
- **机构**　四指输出轴前移，五前环和一体假手进入 D 版。已完成数字装配与双喷头复切，实物复测待做。
- [查看安装、校准、测试进度与已知限制](docs/five-cuffs.md)

## 历史六轴版本

下方照片、旧版下载和参数供六轴版本参考。五指版不要沿用旧版轴号、校准或固件镜像。

戴在手上的钢琴练习手套：6 个小舵机通过连杆带着手指按下、抬起，照着曲谱一个音一个音地走。
结构、主控固件、电脑软件、手机网页都是自己做的；不看谱的人也能跟着弹。

**下载**：[最新版 Releases](https://github.com/cdh66666/piano-glove/releases/latest)（Windows 单文件程序，双击运行，软件里能一键更新手套固件）

| | |
|---|---|
| 舵机 | 6 个飞特 STS3032（拇指 2 个，其余四指各 1 个），单总线 1 Mbps |
| 主控 | 微雪 Servo Driver with ESP32，自研固件 `2.2.5-r33.0`（界面显示 v3.4） |
| 控制 | 电脑 USB，或手机连手套自己的 Wi-Fi 打开网页，不装 App |
| 曲谱 | 手套里最多存 100 首，脱离电脑也能放；PDF 五线谱可转成曲谱 |
| 结构 | 全部 3D 打印：49 件、4 盘，PLA 约 246 g，约 11.4 小时 |
| 保护 | 行程限制在校准范围内，掉线自停，过温 / 电压异常自停，随时可按停止 |

---

## 戴上的样子

<table>
<tr>
<td width="33%"><img src="docs/img/wear_back.jpg" alt="手背面"></td>
<td width="33%"><img src="docs/img/wear_palm.jpg" alt="手心面"></td>
<td width="34%"><img src="docs/img/wear_move.gif" alt="戴上后手指活动"></td>
</tr>
<tr>
<td align="center">手背：四指连杆 + 拇指双舵机，主控盒绑在小臂</td>
<td align="center">手心：指尖、手掌、手腕绑带</td>
<td align="center">戴上后手指活动（早期黑色版）</td>
</tr>
</table>

---

## 结构

<p align="center">
  <img src="docs/img/exploded.png" width="820" alt="整机爆炸图">
</p>
<p align="center">整机爆炸图：指托 → 指骨连杆 → 轴承座 → 舵机与加长臂 → 手背主座 → 主控盒</p>

<table>
<tr>
<td width="50%"><img src="docs/img/fingers.jpg" alt="四指实物"></td>
<td width="50%"><img src="docs/img/thumb.jpg" alt="拇指实物"></td>
</tr>
<tr>
<td align="center">四指：舵机臂 → 加长臂 → 球头连杆 → 指骨</td>
<td align="center">拇指：两个舵机，一个按压、一个侧摆</td>
</tr>
<tr>
<td><img src="docs/img/render_fingers.jpg" alt="四指传动"></td>
<td><img src="docs/img/render_thumb.jpg" alt="拇指传动"></td>
</tr>
<tr>
<td align="center">四指传动（CAD）</td>
<td align="center">拇指传动（CAD）</td>
</tr>
<tr>
<td><img src="docs/img/render_front.jpg" alt="整机"></td>
<td><img src="docs/img/render_box.jpg" alt="主控盒"></td>
</tr>
<tr>
<td align="center">整机（CAD）</td>
<td align="center">主控盒：主控板、电池、充电板、开关</td>
</tr>
</table>

<p align="center"><img src="docs/img/assembly.gif" width="640" alt="装配顺序演示"></p>
<p align="center">装配顺序演示（4 倍速，早期配色和主控盒）</p>

**整机 CAD**：[piano-glove_assembly_20261111.step.zip](https://github.com/cdh66666/piano-glove/releases/download/v2.6/piano-glove_assembly_20261111.step.zip)（30 MB，解压后 STEP 121 MB，Fusion 可直接打开；静态摆放，没做全行程碰撞检查）

硬件规格、接线、舵机说明见 [hardware/README.md](hardware/README.md)。

---

## 电脑软件

插上 USB 自动连接。下面的界面用模拟手套截图，真手套上是同一套界面。

<table>
<tr>
<td width="50%"><img src="docs/img/ui_training.gif" alt="手指训练"></td>
<td width="50%"><img src="docs/img/ui_play.gif" alt="播放曲谱"></td>
</tr>
<tr>
<td align="center">手指训练：逐指 / 组合 / 交替，实时显示每根手指位置</td>
<td align="center">跟弹：音符从右往左走，手套带着手指按，同时出声</td>
</tr>
<tr>
<td><img src="docs/img/ui_library.png" alt="曲库"></td>
<td><img src="docs/img/ui_review.png" alt="PDF 识谱与校对"></td>
</tr>
<tr>
<td align="center">曲库：播放、送进手套、改指法</td>
<td align="center">PDF 识谱：音高、时值、指法自动识别，可对照原谱修改</td>
</tr>
<tr>
<td><img src="docs/img/ui_guide.png" alt="读谱小课"></td>
<td><img src="docs/img/ui_calibrate.png" alt="调手套"></td>
</tr>
<tr>
<td align="center">读谱小课：不会看谱从琴键讲起</td>
<td align="center">调手套：按自己的手校准，约 1 分钟</td>
</tr>
</table>

- 自动识谱可能漏音或出错，校对页会标出拿不准的地方；没印指法的音用软件估计的练习指法，可以改。
- 完整琴声跟着曲子一起存进手套，换一台电脑播放也有琴声。

---

## 手机

不装 App：手机连手套的 Wi-Fi，浏览器打开 `192.168.4.1`。

<table>
<tr>
<td width="25%"><img src="docs/img/m_training.png" alt="手机手指训练"></td>
<td width="25%"><img src="docs/img/m_library.png" alt="手机曲库"></td>
<td width="25%"><img src="docs/img/m_play.gif" alt="手机播放"></td>
</tr>
<tr>
<td align="center">点手指</td>
<td align="center">手套里的曲子</td>
<td align="center">播放（50% 速度）</td>
</tr>
</table>

<p align="center"><img src="docs/img/ui_phone_connect.png" width="640" alt="手机连接说明"></p>
<p align="center">电脑软件里的“手机连接”：两个码扫完就能用</p>

### 连接稳不稳，量出来看（固件 r33.0）

<p align="center"><img src="docs/img/latency.png" width="720" alt="改前改后最慢响应"></p>

之前一台手机信号差，会把别的手机和电脑一起拖住。r33.0 改成：

- 热点用 20 MHz，开机先扫描、挑最空的信道
- 网页服务 8 个连接同时不阻塞 + 长连接，慢手机只慢它自己
- 两台手机先后连，不再互相踢掉
- 打开电脑程序时手套不重启

安卓（荣耀）真机确认不卡；苹果还没有真机验证。

---

## 系统组成

```mermaid
flowchart LR
  PDF[PDF 五线谱] --> SW[电脑软件<br/>识谱 / 校对 / 训练]
  SW -- USB 115200 --> MCU[ESP32 主控<br/>曲库 / 播放时钟 / 保护]
  PHONE[手机浏览器] -- 手套 Wi-Fi --> MCU
  MCU -- 总线 1 Mbps --> S[6 个舵机]
  S --> LINK[球头连杆] --> HAND[手指按键]
  S -- 位置 / 电压 / 温度 --> MCU
```

| 目录 | 内容 |
|---|---|
| `firmware/` | ESP32 主控固件（PlatformIO）：舵机总线、校准、曲库、播放、热点网页 |
| `firmware/phone-ui/` | 手机网页，编译时压缩进固件 |
| `host/` | 电脑软件：界面、PDF 识谱与校对、设备通信 |
| `tools/` | 打包、模拟手套、虚拟手机、测试工具 |
| `hardware/` | 硬件规格与接线说明 |
| `docs/` | 设计、测试记录与图片 |

## 没有手套也能跑

```powershell
python tools/dev/dev_preview.py
```

浏览器打开 http://127.0.0.1:8130/ ，连的是模拟手套。手机页：

```powershell
python tools/phone_sim/virtual_phone.py
```

## 构建

固件：

```powershell
pio run -d firmware
```

电脑软件（先装 `tools/requirements-runtime-build.txt` 里的依赖）：

```powershell
python tools/build_customer_runtime.py --single-exe --lightweight --work <构建目录> --output <输出文件.exe>
```

- 仓库不含软件自带的 100 首曲谱资源（`host/assets/score-library/`）和校对记录；只克隆仓库不能重新打出含曲谱的完整程序。
- 测试在 `host/tests/` 和 `firmware/tests/`，部分历史用例依赖旧界面或特定编译环境。
- 刷固件前先备份；舵机会主动带动手指，第一次用先做“调手套”。
