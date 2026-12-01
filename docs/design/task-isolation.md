中文 | [English](task-isolation.en.md)

# 任务隔离是在共享现场划出边界，而不是再造一台电脑

长工 A 正在浏览器里排查 `https://example.com`，长工 B 在同一个浏览器里改另一个后台页，同时还有人在这台 Mac 上办公、另一个长工正通过 SSH 往远端传配置。

给每个长工分配独立的 DSH 会话和 Git worktree 是必要的，但远远不够：**会话边界止步于模型上下文，浏览器 Cookie、桌面焦点、本机账号和远端文件系统依然是所有人共享的可变状态**。一次没标明目标的点击、一个丢了回执后的重发、或两个同账号长工同时覆盖同一份远程配置，都会立刻跨任务撞车。

[`browser-use`](../../skills/browser-use/README.md)、[`computer-use`](../../skills/computer-use/README.md) 与 [`remote-host`](../../skills/remote-host/README.md) 通过三条明确的边界防止静默串台：

| 操作平面 | 隔离与识别机制 | 仍然共享的状态（硬边界） |
| --- | --- | --- |
| **浏览器 (`browser-use`)** | 连接内精确 `tabId`，只关闭本任务打开的标签 | 同一浏览器资料下的登录 Cookie 与站点存储 |
| **原生桌面 (`computer-use`)** | 进程代次 + 窗口句柄；非浏览器按任务授租约，共享浏览器按窗口加短锁；全局输入抢占输入锁并复查焦点 | 唯一真实系统前台与人类随时切窗的权限 |
| **远程主机 (`remote-host`)** | 共享目标解析与 SSH 传输；显式目标优先，条件替换校验预期 SHA-256 | 已认证账号的真实远端读写与执行权限 |

## 1. 浏览器：标签可按 `tabId` 分开，账号仍随资料共享

两个任务打开同一个 URL，也可以各自保存 `tab_open` 返回的 `tabId`，通过各自连接隔离快照、点击和 DevTools 网络排查；查看已有标签用 `tabs_list()`，借来查看的标签不关闭，只用 `tab_close(tabId=...)` 清理自己创建的页面。[双标签实拍与步骤](../../skills/browser-use/README.md#two-tabs)

但 **`tabId` 不隔离登录态**：Cra 走官方 MCP，Chrome 走开启调试的指定实例。同一资料里的标签共享登录会话和站点设置，在一页退出登录会让另一页同时掉线；需要账号隔离时，必须在连接前准备独立资料目录的浏览器实例。

## 2. 原生桌面：用租约、窗口句柄与输入锁收窄竞态

桌面端面对的问题更硬：真实前台只有一个，辅助功能权限和屏幕录制权限也授给了运行中的宿主进程。[`computer-use.swift`](../../skills/computer-use/bin/computer-use.swift) 按应用类型采用不同的并发策略：

- **非浏览器应用**：按任务登记归属并颁发可轮换租约凭证，任务交接或释放后旧凭证立即失效（由 [`test_contract.py`](../../skills/computer-use/tests/test_contract.py) 验证跨任务、跨窗口与过期租约拦截）。
- **共享浏览器窗口**：改用任务绑定窗口句柄 + 短操作锁，让不同任务的窗口可以协作而不独占整个浏览器进程。
- **键鼠与剪贴板事件**：全部经过共享桌面输入锁；长文本输入过程中逐段复查前台应用与焦点窗口，一旦被用户或同账号程序切走立即停止，区分未发出（`not_sent`）与部分发出（`unknown`）。

## 3. 远程主机：SSH 不是沙箱，传输成功不代表结果正确

`computer-use`、`remote-host` 与 `dsh-use` 共用 [`target.py`](../../skills/_shared/agentkit/remote/target.py) 与 [`ssh.py`](../../skills/_shared/agentkit/remote/ssh.py)：显式指定目标优先级最高，已绑定的桌面对象锁定原机器，未知别名或缺失工具直接报错，`remote-host` 强制要求明确远端目标。

但 **SSH 只提供加密传输和身份认证，不提供沙箱**：同账号的两个长工仍可修改远端同一份文件。因此 [`copy-verify.md`](../../skills/remote-host/references/copy-verify.md) 约定先暂存、再核对内容，并在条件替换时比对预期 SHA-256 以揪出并发覆盖。

## 不确定操作之后：先观测原目标，再决定重试

超时或网络抖动不会自动撤回点击、按键或远程写入。任何不确定结果的收尾动作，都必须先回到原目标检查实际状态：

- **浏览器**：对原 `tabId` 重读 `page_snapshot`，确认行是否已经加上；
- **桌面**：重读绑定窗口正文，确认已经发出多少字符；
- **远程主机**：核对目标文件字节/SHA-256 与服务健康检查，而不是只看 SSH 子进程是否退出 0。

## 参考实现与边界测试

- 组件与规则：[browser-use 说明](../../skills/browser-use/README.md) · [computer-use 说明](../../skills/computer-use/README.md) · [桌面规则](../../skills/computer-use/references/common.md) · [remote-host 说明](../../skills/remote-host/README.md) · [传输规则](../../skills/remote-host/references/transport.md)
- 共享底座与实现：[目标解析 `target.py`](../../skills/_shared/agentkit/remote/target.py) · [SSH 传输 `ssh.py`](../../skills/_shared/agentkit/remote/ssh.py) · [浏览器入口 `browser.py`](../../skills/browser-use/src/browser_use/browser.py) · [Swift 桌面执行器](../../skills/computer-use/bin/computer-use.swift)
- 契约与归档：[句柄契约测试](../../skills/computer-use/tests/test_contract.py) · [归档浏览器实验](https://github.com/gwsbhqt/oh-my-harness/blob/archive/browser-use-before-mcp/docs/design/task-isolation.md) · [浏览器控制设计](browser-control.md) · [桌面控制设计](desktop-control.md)
