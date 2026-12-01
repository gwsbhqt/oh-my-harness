中文 | [English](desktop-control.en.md)

# 共用一台 Mac 时，如何避免点到用户正在敲的窗口？

桌面上同时开了两个都叫“草稿”的窗口：人正在左边窗口打字，助手要去右边窗口按“预览”。哪怕助手把右边窗口截对了图、算对了坐标，只要在点击前用户切了一下焦点，或者另一个窗口刚好盖在上方，这一记全局鼠标就会直接落到错误的草稿里；打字打到一半丢焦点，更会让半句话漏进用户的文档。

[`computer-use`](../../skills/computer-use/README.md) 的解法是：**先按进程代次与系统窗口号锁定唯一窗口，优先通过 macOS 辅助功能控件直接触发动作；非要用真实键鼠时，在投递前后逐字符复查焦点与遮挡，并在失焦时明确区分 `not_sent` 与 `unknown`**。

![同一个文本编辑窗口里，三行清单的前两行依次被标为完成](../assets/computer-use.gif)

*真实「文本编辑」窗口演示：读取三项虚构清单、把前两行的 `[ ]` 改为 `[x]` 并读回验证（画面保留工具早期名称）。*

## 同样叫 Computer Use，桌面来自哪里？

| 项目 | 运行环境与定位 | 适用场景 |
| --- | --- | --- |
| **Anthropic Computer Use Demo** | 可重置的 Linux X11 容器 + VNC | 在专用隔离桌面上研究视觉选点与可复现实验 |
| **Peekaboo** | macOS 原生命令行 / MCP / 菜单栏应用 | 需要独立 CLI、权限向导或标准化 MCP 桌面工具 |
| **本项目 `computer-use`** | 面向**人机共用本机 Mac** 的 Swift + Python 绑定 | 长任务需持有窗口句柄、在共享桌面上防误触与安全中断 |

## 三层身份绑定，替代“截图猜坐标”

参考 OpenAI Codex Computer Use“先观察、再按引用操作”的思路，[`computer-use`](../../skills/computer-use/bin/computer-use.swift) 默认返回辅助功能控件树（按需附带窗口截图），并把窗口、控件与屏幕点拆成三层检查：

1. **窗口身份 = `(windowId, bundleId, pid, processStartTime)`**：绑定时把辅助功能窗口映射为系统窗口号并记录进程启动时间。应用重启、原窗口关闭或同名窗口出现歧义时句柄立刻失效，绝不用标题相似的窗口静默顶替。
2. **控件身份 = `(role, identifier)`**：控件编号只在当次完整快照内有效。如果按钮位置变了，工具只在窗口内按相同角色和精确 `identifier` 复找，不会仅凭都叫“预览”就随便点下去。支持 `AXPress` 的按钮直接由辅助功能触发，根本不移动鼠标指针；右键优先调用控件自带菜单动作（实测「文本编辑」会忽略后台右键事件，找不到菜单动作就直接报错）。
3. **屏幕坐标与遮挡检查**：按窗口号截图可以直接穿透遮挡层拍到目标窗口（绑定截图失败直接报错，不偷偷退回全局截屏）。只有显式进入全局鼠标模式才移动真实指针，并在点击前核对坐标点下方命中的应用、绑定窗口以及最顶层窗口归属——被其他应用遮挡的点击一律拒绝。

## 失焦与竞态：`not_sent` 还是 `unknown`？

在共享桌面上，人在两次检查之间随时可能切窗。向绑定窗口输入文字时，Swift 发送器会复查前台应用、当前焦点窗口及接收输入的控件是否仍属于目标窗口：

```text
首字符发出前已失焦  ──▶  返回 not_sent （零按键发出，可安全等待重试）
发出部分按键后失焦  ──▶  立即中止，返回 unknown （必须重读窗口正文，严禁盲目重打）
```

在准备好的 macOS 测试环境下，可以用真实 Swift 文字发送函数配合按键记录替身复核这组边界（输入 `A中😀`）：

```sh
uv run --no-sync --project skills/computer-use python -B -m unittest discover \
  -s skills/computer-use/tests -p test_native.py -k text_focus_change
```

测试分别验证了“输入前失焦记录为空”以及“首字符后失焦只留下一次按下与抬起”。

## 边界与依赖风险

- **部分定向操作依赖私有 SkyLight 接口**：靶向点击与模拟焦点逻辑改写自 `iFurySt/open-codex-computer-use` 的两份 Swift 源码（上游致谢 Cua Driver 与 yabai），依赖 macOS 私有 `SkyLightSPI`。系统大版本更新可能使部分后台定向路径失效。
- **自绘画布控件限制**：只在 Canvas/自绘视图上画出的按钮如果未暴露辅助功能节点，助手即使在截图里看得到，也无法在后台触发点击。
- **同一窗口内双输入框**：焦点检查确认输入控件仍在绑定的窗口内，无法替代业务层区分同一个窗口里的两个相邻输入框。

## 参考实现与上游来源

- 组件说明与架构：[computer-use 说明](../../skills/computer-use/README.md) · [设计来源](../../skills/computer-use/references/maintenance.md#设计来源) · [改写清单](../../skills/computer-use/VENDORED.md) · [第三方声明](../../skills/computer-use/THIRD_PARTY_NOTICES.md)
- 源码与测试：[Swift 执行器](../../skills/computer-use/bin/computer-use.swift) · [Python 元素对象](../../skills/computer-use/src/computer_use/elements.py) · [原生边界测试](../../skills/computer-use/tests/test_native.py) · [接口契约测试](../../skills/computer-use/tests/test_contract.py) · [任务隔离设计](task-isolation.md)
- 上游参考：[Peekaboo](https://github.com/openclaw/Peekaboo/blob/v4.9.9/README.md) · [Anthropic Computer Use](https://platform.claude.com/docs/en/agents-and-tools/tool-use/computer-use-tool) · [SkyLightSPI.swift](https://github.com/iFurySt/open-codex-computer-use/blob/93b817501e0b9fa04fba155face2630bfcd0322e/packages/OpenComputerUseKit/Sources/OpenComputerUseKit/SkyLightSPI.swift)
