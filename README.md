<div align="center">

<img src="docs/readme_assets/banner.png" alt="剑行助手 · 问剑长生日常自动化" width="100%" />

# ⚔️ 剑行助手 · Ask Sword Automation

**一键御剑云游，把修仙日常交给助手。** 《问剑长生》Windows 桌面端日常自动化与宏编排工具。

![版本](https://img.shields.io/badge/Version-v1.0-f5b942?style=for-the-badge&logo=rocket&logoColor=white)
![平台](https://img.shields.io/badge/Platform-Windows%2010%2F11-2b6de8?style=for-the-badge&logo=windows&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.10%2B-3776ab?style=for-the-badge&logo=python&logoColor=white)
![PySide6](https://img.shields.io/badge/GUI-PySide6-41cd52?style=for-the-badge&logo=qt&logoColor=white)
[![Release](https://img.shields.io/github/v/release/leaf2haven/Ask_Sword_Automation?include_prereleases&label=Release&color=22c55e&style=for-the-badge)](https://github.com/leaf2haven/Ask_Sword_Automation/releases/latest)

[✨ 功能一览](#-功能一览) · [📦 开箱即用](#-方式一打包版双击运行普通用户推荐) · [🛠️ 源码运行](#-方式二源码命令行运行开发者--二次修改) · [🖼️ 界面与游戏展示](#️-界面预览) · [⚠️ 免责声明](#️-免责声明)

</div>

---

## 🌙 为什么用剑行助手？

每天上线清日常太重复？剑行助手通过**屏幕画面识别 + OCR 文字识别 + 模拟鼠标键盘**（纯外部操作，不读改游戏内存）帮你自动完成重复任务，内置详细运行日志、一键急停与可视化宏编辑器，上手零门槛。

## ✨ 功能一览

| 模块 | 亮点与覆盖内容 |
| :--- | :--- |
| 🗡️ **任务 · 一键日常** | **灭星舟**（公告处理、红袋三处领取、探索等级收益与快速探索、魔窟觅宝）、**洞府每日必做**（云尾炼丹/炼器/坊市/商人、洞天收获与宝典、阴神玉页、魂幡炼魂塔与闭关凝神露、修为灵气球滑动收集、每日历练修葺/心法/论剑/任务领奖开宝箱）、**宗门**（修葺、任务紫及以上筛选刷新接取）、**每日签到和领取**（长生阁、御魔之境含问剑盟兜底入口、紫薇宝库免费项与双卡领取） |
| 📚 **高级自定义** | 左栏折叠展开三件套：**批量执行**（分组队列、循环与间隔、拖拽排序、右缘参数抽屉）、**IF / ELSE 条件**（OCR 文字/图像模板条件分支、自动点击、嵌套 IF、试运行预演）、**宏录制**（画面十字打点、全局录制 F10 结束、步骤参数可视化编辑） |
| 🛡️ **稳得安心** | 启动登录就绪门（自动点启动器/踏入仙途、识别进入游戏后才开始计时）、全局公告与奖励弹窗自动防护、最小化自动拉回前台、内置 F9 一键停止与 F12 暂停/继续 |
| 🎨 **颜值与体验** | 仿 Windows 设置的圆角卡片 UI、**炫黑 / 透白**双主题一键滑切、游戏小表情贴纸点缀、日志可停靠可弹出独立置顶半透明小窗（带停止按钮）、内置图文使用教程与在线版本检查 |

## 🚀 快速开始

### 📦 方式一：打包版双击运行（普通用户推荐）

**无需安装 Python，解压即用：**

1. 前往 **[Releases 最新发布页](https://github.com/leaf2haven/Ask_Sword_Automation/releases/latest)** 下载 Windows 压缩包 `JianXingHelper_v1.0_Windows_x64.zip`（或点右侧 Assets 列表）。
2. 解压到一个英文或中文普通文件夹（建议避开系统盘根目录/需要管理员权限的目录）。
3. 解压后第一眼就能看到提醒文件 **`双击剑行助手.exe运行程序.txt`** —— 直接双击旁边的 **`剑行助手.exe`** 即可打开！
4. 打开游戏并登录进入场景，在助手左下角点 **「绑定游戏」**，再到「任务」勾选想做的大任务，点绿色 **「一键执行」**。

> 💡 小贴士：
> - 首次运行若弹出 Windows SmartScreen 蓝色提示，属于个人开源软件未做代码签名的常见现象，点击 **「更多信息」→「仍要运行」** 即可。
> - 请保留解压出来的整个文件夹一起使用（`templates/`、`docs/`、`_internal/` 需与 exe 放在一起），配置和宏会自动保存在 exe 同级目录。
> - 软件内置「设置与须知 → 使用教程」，也可以点击右上角蓝色「使用教程」按钮随时查看。

### 🛠️ 方式二：源码命令行运行（开发者 / 二次修改）

1. 克隆仓库（或下载 Source Code 源码包）：
   ```bash
   git clone https://github.com/leaf2haven/Ask_Sword_Automation.git
   cd Ask_Sword_Automation
   ```
2. 准备 Python 3.10+ 环境并安装依赖：
   ```bash
   python -m venv .venv
   .venv\Scripts\activate
   pip install -r requirements.txt
   ```
3. 启动程序：
   ```bash
   python run_app.py
   ```
   或在 Windows 资源管理器中双击 `start_app.bat`。

## 🖼️ 界面预览

| 任务一键执行（透白主题） | 高级自定义 · 批量执行（炫黑主题） |
| :---: | :---: |
| <img src="docs/readme_assets/app_tasks_light.png" width="520" alt="任务页透白主题" /> | <img src="docs/readme_assets/app_batch_dark.png" width="520" alt="批量执行炫黑主题" /> |

<div align="center">
<img src="docs/readme_assets/app_settings_tutorial.png" width="780" alt="设置与须知与内置使用教程" />
<br/><sub>⚙️ 设置与须知：窗口分辨率调整、日志自动弹出开关、软件版本与检查更新、内置可编辑使用教程与免责声明</sub>
</div>

## 🌄 游戏场景掠影

> 以下游戏画面已对聊天区玩家信息等敏感内容做脱敏处理，仅作功能场景展示。

| 秘境大世界 · 全景御剑 | 大千古界 · 水墨探索 |
| :---: | :---: |
| <img src="docs/readme_assets/game_world_map.jpg" width="520" alt="秘境大世界" /> | <img src="docs/readme_assets/game_daqian_explore.jpg" width="520" alt="大千古界" /> |

## 🧭 常用热键与使用建议

- **F9**：紧急停止全部任务并清空队列（日志小窗顶部也有红色停止按钮，随时点停）。
- **F12**：暂停 / 继续当前执行。
- **F10**：结束全局宏录制。
- **先试运行**：新写的宏或 IF 规则建议先点「试运行（不动鼠标）」确认逻辑顺序，再正式运行。
- **手动整理**：exe 同级 `docs/使用教程.md` 可随时手写补充你的笔记，软件里点「重新读取教程」即刻生效。

## ⚠️ 免责声明

本项目仅用于 Python / PySide6 界面与 Windows 自动化技术的学习交流，按「现状」免费开源提供。软件通过模拟鼠标键盘与图像识别运行，请使用者自行遵守游戏用户协议与相关法律法规；因使用自动化工具导致的账号处罚、数据异常或其他损失由使用者自行承担，作者不承担相关责任。游戏名称及相关美术素材版权归原游戏厂商所有。

---

<div align="center">

如果这个项目对你有帮助，欢迎给我一个 ⭐ Star 支持一下开源作者：**[点个 Star 好吗 (๑˘ ³˘)♡](https://github.com/leaf2haven/Ask_Sword_Automation)**<br/>
GitHub 仓库：[github.com/leaf2haven/Ask_Sword_Automation](https://github.com/leaf2haven/Ask_Sword_Automation)

</div>
