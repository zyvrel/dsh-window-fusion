# dsh-window-fusion

一个用于 **DeepSeek Harness** 的桌面窗口整理插件：把多个独立的 AI 桌面客户端收进同一个窗口。鼠标移到窗口内容区左边缘，**图标式窗口切换浮窗**会自动弹出，点击应用图标即可切换，免去在任务栏与多个窗口之间反复跳转。

![界面预览](docs/screenshot.png)

> 展示截图仅保留插件 UI，背景已替换为纯色，不含桌面、工作区、聊天内容或用户名。

**English** · A desktop window organizer plugin for **DeepSeek Harness** on Windows. It collects standalone AI desktop clients — ChatGPT, Gemini, Doubao, WorkBuddy and others — into a single window, switched from an auto-hiding icon dock that pops out of the window's left edge. The slim dock is icon-only: app icons, an add-client tile, and a gear for shortcut settings. It eases out from the edge, magnifies the hovered icon like a dock, and grows back when the mouse moves away. The plugin enumerates clients at the process level, strips each client's title bar and border so the content fills the area without black edges, and keeps window size and position in sync with the host window. Written in Python with `ctypes` and Pillow; no `SetParent`, no `WS_CHILD` — every client stays a real top-level window, which is why clicking and typing keep working correctly.

*Known limitation: Doubao (豆包) locks its own window size, so it will not fill the content area.*

---

## 项目背景

随着各类 Agent 桌面客户端逐渐增多，日常使用起来颇为不便。以笔者自身为例，通常需要同时打开 ChatGPT、Gemini、豆包、WorkBuddy 等多个应用，并在它们之间频繁切换。窗口层层叠放，既占用桌面空间，也影响操作效率。

为此开发了这款**桌面整理插件**，将上述场景整合为单一窗口：所有客户端共享同一块显示区域，鼠标靠到左边缘自动弹出图标切换窗，一键切换。

---

## 功能特性

- **左缘图标浮窗**：鼠标移到窗口内容区左边缘（约 10px 热区），自动弹出图标式窗口切换浮窗；鼠标移开后约 0.35 秒收起。DSH 在前台或切到客户端时都可用，只要 DSH 窗口可见、未最小化。
- **应用图标**：浮窗里只显示应用图标，不含标题或应用名称；当前项带蓝色圆角高亮。图标取不到时用名称首字做占位。
- **统一网格与动态反馈**：整列图标收窄到 92px 宽（含阴影），应用图标、＋和齿轮入口统一为 40×40 的居中网格单元；相邻间距与四周留白统一为 16px（8 的倍数）。当前项改用与容器同圆角的 1.5px 细蓝环 + 浅蓝底；悬停缩放固定 240ms、ease-out cubic 逐帧过渡到 1.2×，仅放大当前悬停的图标，移开后缩回；浮窗本身滑入淡入、移开淡出。底部设置入口从文字改成一枚齿轮图标。
- **高清图标与流畅帧**：不再把窗口返回的 20–40px HICON 拉伸到 128px，而是向 exe 图标资源请求 128×128 的高分辨率帧，用 LANCZOS 下采样到显示尺寸（默认 32px、悬停时 38.4px）；悬停帧缓存静态卡片，只重绘悬浮的那一格。
- **DPI 自适应缩放**：用 `GetDpiForWindow` 取 DSH 所在显示器的 DPI，以当前 125% 屏幕（120 DPI）为 1.0 设计基准按比例缩放。100% → 0.8×，150% → 1.2×，200% → 1.6×，250% 及以上封顶 2.0×；浮窗/窗口列表的尺寸、间距、字号、圆角、边缘热区和动画位移一起缩放，Per-Monitor V2 下跨到不同 DPI 的显示器会重建当前悬停的浮窗。
- **添加与移除客户端**：浮窗里的「＋」打开**窗口列表**：每项带图标、友好名称、状态和右侧按钮（「添加」/「启动」/「移除」）。已加入的窗口点「移除」即可从浮窗移出并还原为独立窗口，不关闭应用；点击行仍可切换。候选为空时显示空状态，Esc 或焦点离开会关闭列表。
- **快捷键设置**：浮窗底部有一枚齿轮图标，点击即可打开设置弹层。可以直接在弹层里按下新的组合键，保存后立即生效并持久保存。
- **全局快捷键**：默认 `Ctrl+Alt+X`，无论当前焦点在哪，按一下就在 DSH 与已收编客户端之间循环切换。
- **界面无痕**：自动移除客户端窗口的标题栏与边框，并关闭 DWM 非客户区渲染，内容区完整铺满，不产生黑边。
- **尺寸跟随**：客户端尺寸始终与主窗口内容区同步；拖动、缩放主窗口时客户端实时跟随。
- **统一最小化**：在任意客户端上执行最小化，整组窗口一并收至任务栏。

---

## 支持的 AI 客户端

插件通过进程名匹配识别客户端，目前覆盖以下产品：

| 类别 | 客户端 |
| --- | --- |
| 对话助手 | ChatGPT、Claude、Gemini、Grok、Copilot、Perplexity、Poe、Character.AI、You.com |
| 国产大模型 | 豆包、DeepSeek、Kimi、通义千问、Qwen |
| 桌面客户端 | WorkBuddy、ZCode、Cherry Studio、Chatbox、ChatWise、LM Studio |
| 编程工具 | Cursor、Windsurf、Antigravity |
| 其他 | Monica、Sider、Notion |

已在 **WorkBuddy**、**Gemini**、**ChatGPT**、**豆包**、**ZCode** 上完成实际验证。

若需增加新的客户端，可在 `dsh_host.py` 的 `_AI_HINTS` 中追加对应的进程名关键字。

---

## 已知问题

### 豆包（Doubao）会触发小窗显示

豆包客户端的窗口尺寸由其自身布局逻辑锁定，外部无法通过 `SetWindowPos` 调整。因此收编后它仍会以原始尺寸（约 520×720）显示在内容区左上角，不会铺满整个内容区，右侧会露出主窗口背景。

这是应用自身的行为限制，无法通过窗口句柄层面的操作绕过。如需完整铺满，建议改用自适应布局的客户端（如 WorkBuddy、Gemini、ChatGPT）。

### 其他说明

- 部分经过高度定制的客户端会拒绝外部调整尺寸，其表现与豆包类似。
- 从系统托盘恢复的客户端，其内置浏览器视图可能不会立即重绘，需在应用内切换一次页面才会恢复内容。

---

## 安装

### 前置条件

- Windows 10 / 11
- Python 3.11 及以上（界面绘制使用 DSH 自带运行时里的 Pillow；独立 Python 环境请安装 Pillow）
- DeepSeek Harness 桌面版

### 部署步骤

1. 将 `plugin-dsh-window-fusion` 目录复制到 DSH 的插件目录；
2. 在 DSH 配置中启用插件（`dsh.profile.bundles` 中加入 `dsh-window-fusion`）；
3. 重启 DeepSeek Harness，插件会自动拉起伴生进程。

---

## 使用说明

| 操作 | 说明 |
| --- | --- |
| 鼠标移到窗口内容区左边缘 | 自动弹出图标式窗口切换浮窗（约 10px 热区） |
| 点击浮窗里的应用图标 | 切换到对应客户端 |
| 点击浮窗里的「＋」 | 打开窗口列表：添加/启动候选，或对已加入客户端点「移除」 |
| 点击浮窗底部的齿轮图标 | 打开快捷键设置弹层，录制并保存新快捷键 |
| 按 `Ctrl+Alt+X` | 全局切到下一项：DSH → 各客户端 → DSH |
| 鼠标移开浮窗 | 约 0.35 秒后自动收起 |
| 拖动主窗口 | 所有客户端同步移动 |
| 缩放主窗口 | 所有客户端同步缩放至内容区尺寸 |

### 左缘图标浮窗

旧版左侧栏里的「窗口切换」列表已经移除，窗口切换现在只通过**左缘自动弹出的图标浮窗**完成。

- 不论当前前台是 DSH 还是某个客户端，只要 DSH 窗口可见且没有最小化，把鼠标移到窗口内容区左边缘约 **10px** 范围内，浮窗就会弹出。
- 浮窗只显示**应用图标**（不显示文字标题和应用名称），当前项用 1.5px 细蓝环与浅蓝底标示；鼠标移开约 **0.35 秒**后自动收起。
- 所有图标块统一为 40×40、水平居中对齐；相邻块间距与四周留白统一为 **16px**（8 的倍数）。
- 浮窗从左侧滑入并淡入，收起时反向淡出；鼠标经过某个图标时以 **240ms ease-out cubic** 平滑放大，仅该图标缩放，不移位也不挤压邻近图标；移开后缩回，移动经过相邻项时从当前缩放值连续插值，不会跳变。
- 浮窗最后一块「＋」打开**窗口列表**：已有窗口的候选点一下即收编；仍在后台运行的进程会先启动，等窗口出现后再打开列表点一次即可收编。
- 浮窗底部的齿轮图标是快捷键设置入口：点击后会切回 DSH 并打开快捷键设置弹层。
- 图标从窗口或 exe 提取；取不到时用名称首字占位。

### DPI 自适应缩放

默认 `sidebar` 布局的左缘浮窗和窗口列表不再使用固定物理像素，而是跟随 DSH 窗口所在显示器的 DPI：

- DPI 通过 `GetDpiForWindow` 读取；伴生进程为 Per-Monitor V2，不会因系统缩放而被位图拉伸。
- 当前 125% 屏幕（120 DPI）是 1.0 设计基准，因此在它上面外观与调校时一致；100% 屏幕取 0.8×，150% 取 1.2×，200% 取 1.6×，250% 及以上取上限 2.0×。
- 缩放同时作用于：浮窗宽度/高度、图标槽尺寸与间距、圆角/描边、齿轮字号、左缘热区宽度、滑入/淡出的位移量、窗口列表宽度/行高/字号/按钮热区，以及高清图标的请求尺寸。
- DSH 被拖到另一块 DPI 不同的显示器后，浮窗在可见状态下每拍比较 DPI，变化时用新比例重建；窗口列表在下次打开时使用新比例。

### 窗口列表（＋）

点击「＋」后，浮窗会隐藏，并在其下方（下方空间不够时在上方）弹出「窗口列表」面板。它是与浮窗同一套配色的 Pillow 抗锯齿圆角卡片：

![窗口列表预览](docs/picker.png)

- 每行显示应用图标、友好名称和状态，右侧是操作按钮：已加入浮窗的显示「移除」，可添加的窗口显示「添加」，尚未启动的后台进程显示「启动」。
- 点击行内任意位置（按钮以外）：已加入的切换到它；未加入的收编并切换。点击「移除」：把窗口从浮窗移出并**还原成独立窗口**，应用继续运行、不会被关闭；之后可在同一列表里再次「添加」。
- 按 `Esc` 或点击其他窗口（窗口列表失去前台焦点）会自动关闭；没有候选时显示「没有发现可添加的客户端」空状态。

### 快捷键设置

点击左缘浮窗底部的齿轮图标，会切回 DSH 并打开设置弹层：

1. 点击输入框，按下新的组合键（例如 `Ctrl+Alt+K`），输入框会显示录制到的组合；
2. 点击「保存」，新快捷键立即生效，不需要重启；
3. 「恢复默认」会把输入框填回默认键；「关闭快捷键」把输入框清空，再点保存即可停用全局快捷键；
4. 按 `Esc`、点「取消」或点弹层外的遮罩可以关闭弹层。

如果组合键无效或已被其他程序占用，弹层会提示并保留旧快捷键。支持 `Ctrl` / `Alt` / `Shift` / `Win` 搭配字母、数字、F1–F24 或常见命名键（`Tab`、`Space`、方向键等），至少需要一个修饰键。

设置保存在 `%LOCALAPPDATA%\AIWindowFusion\settings.json`，下次启动也会继续使用。插件的 `cordis.patch.yml` 里的 `hotkey` 是初始默认值；一旦在弹层里保存过，就以保存的设置为准。也可手动编辑 `hotkey` 配置（写 `hotkey: ''` 可关闭），再重启 DSH 或重载插件。

### 全局快捷键

伴生进程用 Windows 的 `RegisterHotKey` 注册全局热键，默认 **`Ctrl+Alt+X`**。它不依赖窗口焦点，按一下按标签顺序循环：

`DeepSeek Harness → 第 1 个客户端 → … → 最后一个客户端 → DeepSeek Harness`

注册时带了 `MOD_NOREPEAT`，按住不会连发。没有收编客户端时按它只会把 DSH 提到前台。

如果组合键已被其他程序占用，注册会失败但不影响其它功能；可在 `%LOCALAPPDATA%\AIWindowFusion\plugin.log` 里搜 `hotkey register failed` 查看。

想用回旧版顶部横向浮条，把 `plugin-dsh-window-fusion/cordis.patch.yml` 里的 `layout` 改成 `floating`，再重载插件或重启 DSH。默认 `sidebar` 表示使用左缘图标浮窗（不再显示侧栏列表）。

---

## 交给 AI 助手安装

本插件同样可以由 AI 助手（DeepSeek Harness、Claude Code、Cursor 等具备文件读写与命令执行能力的智能体）完成部署。将下面这段指令原样发送给助手即可：

```text
请帮我在本机安装 dsh-window-fusion 插件（GitHub: https://github.com/CLAREdevelop/dsh-window-fusion）。

要求：
1. 克隆仓库到本地任意目录；
2. 将 plugin-dsh-window-fusion 目录部署到 DSH 的插件目录，
   并在 DSH 配置的 dsh.profile.bundles 中加入 dsh-window-fusion；
3. 确认本机已安装 Python 3.11+，且 pythonw.exe 可用；
4. 安装完成后重启 DeepSeek Harness，并检查伴生进程是否正常拉起；
5. 若启动失败，请读取 %LOCALAPPDATA%\AIWindowFusion\plugin.log 定位原因并修复。

环境说明：Windows 10/11，DeepSeek Harness 桌面版。
请先说明你计划执行的每一步，等我确认后再动手。
```

### 让助手排查问题

若插件行为异常，可把以下信息一并提供给助手，便于快速定位：

```text
插件运行异常，请帮忙排查。

现象：（在这里描述，例如"鼠标靠左边缘不出浮窗"）
日志：%LOCALAPPDATA%\AIWindowFusion\plugin.log
状态：%LOCALAPPDATA%\AIWindowFusion\dsh_host.json
设置：%LOCALAPPDATA%\AIWindowFusion\settings.json

请先读取日志确认是否有异常，再检查伴生进程是否在运行，最后给出修复方案。
```

### 给助手的技术要点

如果助手需要修改代码，以下约定可以减少试错：

- 客户端一律保持顶层窗口，**不要**改用 `SetParent` + `WS_CHILD`，否则会出现「看得见、点不到」；
- 跨进程窗口定位优先使用异步（`SWP_ASYNCWINDOWPOS`），避免阻塞主窗口的拖动循环；
- 静止状态不应产生任何窗口操作，否则会出现频闪；
- 新增客户端支持时，在 `dsh_host.py` 的 `_AI_HINTS` 中追加进程名关键字即可。
- 全局快捷键由伴生进程注册，默认 `Ctrl+Alt+X`；UI 里的设置保存在 `%LOCALAPPDATA%\AIWindowFusion\settings.json`，由 `lib/bridge.js` 的 `savedHotkey()` 在下次插件激活时优先读取。
- 左缘浮窗由 Python 的 `_edge_tick()` 轮询 `GetCursorPos` 实现，外观在 `layered.py` 的 `paint_dock()`（Pillow 2× 超采样后降采样，圆角、阴影和图标缩放都有抗锯齿）。`paint_dock()` 缓存静态卡片与未悬停帧；悬停动画只复制静态帧、清掉当前槽位并用真实 scale 重画这一格，单帧重绘从约 9ms 降到约 3ms，配合 16ms 的 tick 在 60fps 预算内。高清图标由 `win32.py` 的 `PrivateExtractIconsW` 从 exe 图标组按 128px 提取，优先于小尺寸窗口 HICON。滑入/淡入与悬停放大在 `dsh_host.py` 的 `_edge_show()` / `_edge_tick()` 里驱动，悬停缓动只设当前槽位目标值，不修改相邻槽位。`lib/client.js` 现在只提供 `shell.overlay` 里的快捷键设置弹层（通过 `/state` 的 `settingsAt` 打开）。
- Host 路由在 `lib/bridge.js`，Python 控制口在 `dsh_host.py`。改完代码后同步 `runtime/` 副本。

---

## 工作原理

### 采用「切换器」而非「窗口融合」

每个客户端**始终保持为独立的顶层窗口**。插件不执行 `SetParent`、不修改 `WS_CHILD` 风格，仅做三件事：

1. 将选中窗口的位置与尺寸设置为主窗口内容区；
2. 将其提升至主窗口上方并移交键盘焦点；
3. 其余成员以 `SW_HIDE` 隐藏。

同一时刻仅显示一个客户端。这样做的原因是：一旦将窗口真正嵌入（`SetParent`），画面由 Chromium 合成层统一绘制，客户端的点击、输入法与窗口按钮会逐层错位，且主窗口每次重绘都需要重新同步，极易出现「看得见、点不到」的问题。

### 视觉无痕的实现

收编时移除标题栏与边框，并关闭 DWM 为非客户区绘制的边框与阴影（`DWMNCRP_DISABLED`），因此内容恰好铺满内容区，无标题栏、无黑边。

### 避免闪烁与卡顿

- 位置变化只调用 `MoveWindow`，不触发旧版顶部浮条重绘（`layout: floating` 时）；
- 拖拽期间使用异步窗口定位（`SWP_ASYNCWINDOWPOS`），避免阻塞主窗口的拖动循环；
- 静止状态不产生任何窗口操作。

---

## 目录结构

```
dsh-window-fusion/
├── dsh_host.py                     插件主进程（窗口接管、边缘浮窗、控制口）
├── win32.py                        Win32 API 封装（枚举、样式、窗口区域、图标）
├── layered.py                      分层窗口绘制（paint_dock 图标浮窗、paint_picker 窗口列表、旧版顶栏）
├── w32ui.py                        轻量窗口类与消息循环
├── plugin-dsh-window-fusion/       DSH 插件包
│   ├── package.json
│   ├── cordis.patch.yml
│   ├── lib/plugin.js               插件 Host 入口，拉起伴生进程、注册桥接
│   ├── lib/bridge.js               Host 路由 <-> 伴生进程控制口、设置持久化
│   ├── lib/client.js               快捷键设置弹层（shell.overlay）
│   ├── runtime/                    运行时副本（Python 源码）
│   └── README.md
├── docs/
│   ├── screenshot.png
│   ├── edge-drawer.png             图标浮窗预览
│   ├── picker.png                  窗口列表（添加/移除）预览
│   └── hotkey-settings.png         快捷键设置弹层预览
└── LICENSE
```

---

## 技术限制

- 客户端窗口被定位为主窗口内容区的等大矩形，因此**主窗口无法向上缩放或最大化**（子窗口会被裁剪）。这是当前方案的固有限制。
- 客户端尺寸由主窗口决定，不支持在内容区内为各客户端单独设定不同尺寸。
- 窗口控制仅作用于窗口矩形，无法改变应用内部的布局逻辑，故部分锁定尺寸的客户端无法铺满。

---

## 许可

本项目基于 [MIT License](LICENSE) 开源，可自由使用、修改与分发，包括商业用途。

如果这个插件对你有帮助，欢迎点一个 Star，也欢迎提交 Issue 反馈问题或补充更多客户端的适配。

特别感谢 [zwh0714/dsh-window-fusion](https://github.com/zwh0714/dsh-window-fusion) 的早期原型与本项目采用的 MIT License。
