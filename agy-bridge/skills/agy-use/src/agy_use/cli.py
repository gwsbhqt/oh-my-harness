"""agy-use 命令行，所有动作均调用同名的公开 Python 函数。"""
from __future__ import annotations

import argparse
import asyncio
import inspect
import json
import sys
from typing import Any

from . import (
    archive,
    capabilities,
    delete,
    doctor,
    get,
    health,
    hosts,
    last,
    monitor_config,
    monitor_control,
    monitor_kill,
    monitor_list,
    monitor_output,
    monitor_pause,
    monitor_resume,
    monitor_start,
    new,
    notify_status,
    pin,
    read,
    rename,
    restart,
    restart_status,
    send,
    sessions,
    update,
    use,
    wait,
)



async def _invoke(function: Any, args: dict[str, Any]) -> dict[str, Any]:
    try:
        return await function(**args)
    except asyncio.CancelledError as cancelled:
        receipt = getattr(cancelled, "receipt", None)
        if receipt is not None:
            print(json.dumps(receipt, ensure_ascii=False))
        raise


def _add_json_flag(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="以 JSON 格式输出结果（默认即 JSON）")


def _add_app_common(parser: argparse.ArgumentParser, *, unbounded_timeout: bool = False) -> None:
    parser.add_argument("--socket", dest="socket_path", help="指定 Sidecar Unix 套接字路径")
    timeout_help = "等待秒数；0 表示一直等到本轮完成" if unbounded_timeout else "等待秒数，须大于 0"
    parser.add_argument("--timeout", type=float, default=argparse.SUPPRESS, metavar="SECONDS", help=timeout_help)
    _add_json_flag(parser)


def _add_monitor_common(parser: argparse.ArgumentParser) -> None:
    _add_app_common(parser)
    parser.add_argument("-H", "--host", dest="host", default=argparse.SUPPRESS, help="指定远端 SSH 主机别名")


async def _cli_monitor_config(
    action: str = "get",
    *,
    json_patch: str | None = None,
    socket_path: str | None = None,
    timeout: float = 15.0,
    host: str | None = None,
    local: bool = False,
) -> dict[str, Any]:
    settings: dict[str, Any] | None = None
    if json_patch is not None:
        try:
            parsed = json.loads(json_patch)
        except ValueError as exc:
            raise ValueError(f"--json-patch 不是合法 JSON: {exc}") from exc
        if not isinstance(parsed, dict):
            raise ValueError("--json-patch 必须是 JSON 对象")
        settings = parsed
    return await monitor_config(
        action=action,
        settings=settings,
        socket_path=socket_path,
        timeout=timeout,
        host=host,
        local=local,
    )


def _exit_code(receipt: dict[str, Any]) -> int:
    if receipt.get("timed_out"):
        return 124
    if receipt.get("ok"):
        return 0
    err = receipt.get("error_code")
    if err in ("sidecar-unavailable", "ls-unreachable"):
        return 69
    if err in (
        "invalid-argument",
        "invalid-pin",
        "target-not-found",
        "ambiguous-target",
        "incomplete-prefix-scan",
        "conversation-archived",
        "session-archived",
    ):
        return 2
    return 1


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agy-use", allow_abbrev=False)
    commands = parser.add_subparsers(dest="_top_command", required=True)

    p = commands.add_parser("health", help=health.__doc__, description=health.__doc__, allow_abbrev=False)
    p.set_defaults(function=health)
    _add_app_common(p)

    p = commands.add_parser("sessions", help=sessions.__doc__, description=sessions.__doc__, allow_abbrev=False)
    p.set_defaults(function=sessions)
    p.add_argument("--query", help="按编号、标题或摘要关键词过滤")
    p.add_argument("--project-id", help="只列出指定项目的会话")
    p.add_argument("--tag", dest="tags", action="append", help="按标签筛选（可重复）")
    p.add_argument("--include-archived", action="store_true", help="包含已归档会话")
    p.add_argument("--limit", type=int, default=argparse.SUPPRESS, help="最多返回条数，0 返回全部")
    _add_app_common(p)

    p = commands.add_parser("get", help=get.__doc__, description=get.__doc__, allow_abbrev=False)
    p.set_defaults(function=get)
    p.add_argument("conversation_id", help="桌面会话完整编号或唯一前缀（至少 4 位）")
    p.add_argument("--active-only", dest="include_archived", action="store_false", help="仅在未归档会话中匹配简写")
    p.add_argument("--no-metadata", dest="include_metadata", action="store_false", help="跳过 agentapi 元数据查询")
    _add_app_common(p)

    p = commands.add_parser("new", help=new.__doc__, description=new.__doc__, allow_abbrev=False)
    p.set_defaults(function=new)
    p.add_argument("prompt", nargs="?", default="", help="可选首条提示")
    p.add_argument("--project-id", help="目标项目编号")
    p.add_argument("--environment-id", help="项目内执行环境编号")
    p.add_argument("--title", help="自定义标题")
    p.add_argument("--model", help="模型或档位（flash_lite / flash / pro / 模型 ID）")
    p.add_argument("--tag", dest="tags", action="append", help="会话标签（可重复）")
    p.add_argument("--wait", action="store_true", help="等待首轮完成并返回回复")
    p.add_argument("--notify", help="异步完成回调目标（self / agy:<UUID>）")
    p.add_argument("--notify-timeout", type=float, default=argparse.SUPPRESS, metavar="SECONDS", help="异步回调最大等待秒数")
    p.add_argument("--poll-interval", type=float, default=argparse.SUPPRESS, help="轮询间隔秒数")
    _add_app_common(p, unbounded_timeout=True)

    p = commands.add_parser("send", help=send.__doc__, description=send.__doc__, allow_abbrev=False)
    p.set_defaults(function=send)
    p.add_argument("conversation_id", help="桌面会话完整编号或唯一前缀")
    p.add_argument("prompt", help="发送给指定会话的内容")
    p.add_argument("--title", help="消息标题")
    p.add_argument("--wait", action="store_true", help="发送后等待本轮完成并返回回复")
    p.add_argument("--wait-receipt", action="store_true", help="发送后只核对桌面会话收件步骤，不等待回复完成")
    p.add_argument("--notify", help="异步完成回调目标（self / agy:<UUID>）")
    p.add_argument("--notify-timeout", type=float, default=argparse.SUPPRESS, metavar="SECONDS", help="异步回调最大等待秒数")
    p.add_argument("--poll-interval", type=float, default=argparse.SUPPRESS, help="轮询间隔秒数")
    _add_app_common(p, unbounded_timeout=True)

    p = commands.add_parser("wait", help=wait.__doc__, description=wait.__doc__, allow_abbrev=False)
    p.set_defaults(function=wait)
    p.add_argument("conversation_id", help="桌面会话完整编号或唯一前缀")
    p.add_argument("--since-step", type=int, default=argparse.SUPPRESS, help="基准 step_index（来自 send 回执）")
    p.add_argument("--since-time", help="基准更新时间 ISO 字符串")
    p.add_argument("--expected-prompt", help="要求在基线后匹配到该正文的 App 收件步骤才确认完成")
    p.add_argument("--allow-user-input", action="store_true", help="核对 new 回执时允许匹配首条用户输入")
    p.add_argument("--receipt-only", action="store_true", help="只核对 expected-prompt 对应的唯一收件步骤，收到即返回")
    p.add_argument("--poll-interval", type=float, default=argparse.SUPPRESS, help="轮询间隔秒数")
    _add_app_common(p, unbounded_timeout=True)

    p = commands.add_parser("read", help=read.__doc__, description=read.__doc__, allow_abbrev=False)
    p.set_defaults(function=read)
    p.add_argument("conversation_id", help="桌面会话完整编号或唯一前缀")
    p.add_argument("--from-step", type=int, default=argparse.SUPPRESS, help="起始 step_index")
    p.add_argument("--limit", type=int, default=argparse.SUPPRESS, help="最多返回步数，0 返回全部")
    p.add_argument("--full", action="store_true", help="读取 transcript_full.jsonl")
    _add_app_common(p)

    p = commands.add_parser("last", help=last.__doc__, description=last.__doc__, allow_abbrev=False)
    p.set_defaults(function=last)
    p.add_argument("conversation_id", help="桌面会话完整编号或唯一前缀")
    p.add_argument("--chars", type=int, default=argparse.SUPPRESS, help="回复文本最大字符数，0 不截断")
    _add_app_common(p)

    p = commands.add_parser("rename", help=rename.__doc__, description=rename.__doc__, allow_abbrev=False)
    p.set_defaults(function=rename)
    p.add_argument("conversation_id", help="桌面会话完整编号或唯一前缀")
    p.add_argument("title", help="新标题")
    _add_app_common(p)

    p = commands.add_parser("archive", help=archive.__doc__, description=archive.__doc__, allow_abbrev=False)
    p.set_defaults(function=archive)
    p.add_argument("conversation_id", help="桌面会话完整编号或唯一前缀")
    p.add_argument("--unarchive", dest="archived", action="store_false", help="取消归档")
    _add_app_common(p)

    p = commands.add_parser("update", help=update.__doc__, description=update.__doc__, allow_abbrev=False)
    p.set_defaults(function=update)
    p.add_argument("conversation_id", help="桌面会话完整编号或唯一前缀")
    p.add_argument("--title", help="标题")
    p.add_argument("--archived", action="store_true", default=argparse.SUPPRESS, help="归档")
    p.add_argument("--unarchived", dest="archived", action="store_false", default=argparse.SUPPRESS, help="取消归档")
    p.add_argument("--pinned", action="store_true", default=argparse.SUPPRESS, help="置顶")
    p.add_argument("--unpinned", dest="pinned", action="store_false", default=argparse.SUPPRESS, help="取消置顶")
    p.add_argument("--starred", action="store_true", default=argparse.SUPPRESS, help="加星")
    p.add_argument("--unstarred", dest="starred", action="store_false", default=argparse.SUPPRESS, help="取消加星")
    p.add_argument("--tag", dest="tags", action="append", help="替换标签（可重复）")
    p.add_argument("--group-id", help="分组编号（空串清除分组）")
    _add_app_common(p)

    p = commands.add_parser("delete", help=delete.__doc__, description=delete.__doc__, allow_abbrev=False)
    p.set_defaults(function=delete)
    p.add_argument("conversation_id", help="桌面会话完整编号或唯一前缀")
    _add_app_common(p)

    p = commands.add_parser("doctor", help=doctor.__doc__, description=doctor.__doc__, allow_abbrev=False)
    p.set_defaults(function=doctor)
    p.add_argument("--offline", action="store_true", help="仅做离线配置、插件、钩子与技能链接检查，不连接运行中的 Sidecar")
    p.add_argument("--home", help="覆盖主目录（测试用）")
    _add_app_common(p)

    p = commands.add_parser("restart", help=restart.__doc__, description=restart.__doc__, allow_abbrev=False)
    p.set_defaults(function=restart)
    p.add_argument("--app", dest="app_path", help="指定 Antigravity.app 路径")
    p.add_argument("--before", help="App 完全退出后、重新拉起前执行的 shell 命令")
    p.add_argument("--detach", action="store_true", help="脱离当前进程组在后台执行重启并立即返回 request_id")
    p.add_argument("--quit-timeout", type=float, default=argparse.SUPPRESS, metavar="SECONDS", help="等待 App 退出的超时秒数")
    p.add_argument("--skip-doctor", action="store_true", help="跳过重启前的离线 doctor 检查")
    p.add_argument("--home", help="覆盖主目录（测试用）")
    p.add_argument("--state-dir", help="覆盖重启状态记录目录")
    _add_app_common(p)

    p = commands.add_parser("restart-status", help=restart_status.__doc__, description=restart_status.__doc__, allow_abbrev=False)
    p.set_defaults(function=restart_status)
    p.add_argument("--request-id", help="核对指定 request_id 的重启状态")
    p.add_argument("--state-dir", help="覆盖重启状态记录目录")
    _add_json_flag(p)

    p = commands.add_parser("notify-status", help=notify_status.__doc__, description=notify_status.__doc__, allow_abbrev=False)
    p.set_defaults(function=notify_status)
    p.add_argument("watch_id", nargs="?", help="回调 watch_id（省略则查最近一条）")
    p.add_argument("--state-dir", help="覆盖状态记录目录")
    _add_json_flag(p)

    p = commands.add_parser("hosts", help=hosts.__doc__, description=hosts.__doc__, allow_abbrev=False)
    p.set_defaults(function=hosts)
    _add_json_flag(p)

    for cmd_name, cmd_fn in (("use", use), ("pin", pin)):
        p = commands.add_parser(cmd_name, help=cmd_fn.__doc__, description=cmd_fn.__doc__, allow_abbrev=False)
        p.set_defaults(function=cmd_fn)
        p.add_argument("name", nargs="?", help="目标主机别名或 local")
        p.add_argument("--clear", action="store_true", help="清除默认机器设置，恢复本机")
        _add_json_flag(p)

    p = commands.add_parser("capabilities", help=capabilities.__doc__, description=capabilities.__doc__, allow_abbrev=False)
    p.set_defaults(function=capabilities)
    _add_json_flag(p)

    mp = commands.add_parser("monitor", help="管理 Antigravity 后台命令监听（monitor）", description="管理 Antigravity 后台命令监听（monitor）", allow_abbrev=False)
    m_cmds = mp.add_subparsers(dest="_monitor_subcommand", required=True)

    ms = m_cmds.add_parser("start", help=monitor_start.__doc__, description=monitor_start.__doc__, allow_abbrev=False)
    ms.set_defaults(function=monitor_start)
    ms.add_argument("conversation_id", help="桌面会话完整编号或唯一前缀")
    ms.add_argument("--command", required=True, help="要持续监听的 shell 命令")
    ms.add_argument("--workdir", default=argparse.SUPPRESS, help="绝对工作目录")
    ms.add_argument("--label", default=argparse.SUPPRESS, help="可读名称标签")
    ms.add_argument("--no-persistent", dest="persistent", action="store_false", default=argparse.SUPPRESS, help="回合空闲即终止（仅限 delivery='inject' 的单轮内监听，等唤醒任务严禁使用）")
    ms.add_argument("--timeout-ms", type=int, default=argparse.SUPPRESS, help="超时毫秒数（0 表示不超时）")
    ms.add_argument("--restart", choices=("never", "on-failure", "always"), default=argparse.SUPPRESS, help="重启策略")
    ms.add_argument("--delivery", choices=("steer", "inject", "followup"), default=argparse.SUPPRESS, help="通知投递模式")
    ms.add_argument("--ignore-line", dest="ignore_stdout_lines", action="append", default=argparse.SUPPRESS, help="精确忽略的 stdout 行（可重复）")
    ms.add_argument("--ignore-pattern", dest="ignore_stdout_patterns", action="append", default=argparse.SUPPRESS, help="忽略的 stdout 正则（可重复）")
    ms.add_argument("--match-pattern", dest="match_stdout_patterns", action="append", default=argparse.SUPPRESS, help="只保留匹配的 stdout 正则（可重复）")
    ms.add_argument("--coalesce-ms", type=int, default=argparse.SUPPRESS, help="行合并窗口毫秒数")
    ms.add_argument("--notify-on-exit", choices=("always", "abnormal", "never"), default=argparse.SUPPRESS, help="退出通知策略")
    ms.add_argument("--quiet", action="store_true", default=argparse.SUPPRESS, help="静默模式（仅记录历史，不主动投递输出）")
    ms.add_argument("--exec-host", default=argparse.SUPPRESS, help="SSH 远端执行主机（在远端跑命令）")
    ms.add_argument("--allow-duplicate", action="store_true", default=argparse.SUPPRESS, help="允许同会话同命令重复启动")
    _add_monitor_common(ms)

    ml = m_cmds.add_parser("list", help=monitor_list.__doc__, description=monitor_list.__doc__, allow_abbrev=False)
    ml.set_defaults(function=monitor_list)
    ml.add_argument("conversation_id", nargs="?", default=argparse.SUPPRESS, help="可选：只查看指定会话的 monitor")
    ml.add_argument("--active-only", dest="include_finished", action="store_false", default=argparse.SUPPRESS, help="只列出运行中的 monitor")
    _add_monitor_common(ml)

    mo = m_cmds.add_parser("output", help=monitor_output.__doc__, description=monitor_output.__doc__, allow_abbrev=False)
    mo.set_defaults(function=monitor_output)
    mo.add_argument("monitor_id", help="monitor 编号")
    mo.add_argument("--tail", type=int, default=argparse.SUPPRESS, help="返回最近 N 行 stdout")
    mo.add_argument("--since-seq", type=int, default=argparse.SUPPRESS, help="只返回 seq 大于该值的行")
    mo.add_argument("--stderr", dest="include_stderr", action="store_true", default=argparse.SUPPRESS, help="同时返回 stderr 尾部")
    mo.add_argument("--stderr-tail", type=int, default=argparse.SUPPRESS, help="stderr 返回尾部行数")
    mo.add_argument("--filter", dest="filter_pattern", default=argparse.SUPPRESS, help="按正则过滤输出行")
    _add_monitor_common(mo)

    mk = m_cmds.add_parser("kill", help=monitor_kill.__doc__, description=monitor_kill.__doc__, allow_abbrev=False)
    mk.set_defaults(function=monitor_kill)
    mk.add_argument("monitor_id", help="monitor 编号")
    mk.add_argument("--reason", default=argparse.SUPPRESS, help="终止原因说明")
    _add_monitor_common(mk)

    mpause = m_cmds.add_parser("pause", help=monitor_pause.__doc__, description=monitor_pause.__doc__, allow_abbrev=False)
    mpause.set_defaults(function=monitor_pause)
    mpause.add_argument("monitor_id", help="monitor 编号")
    _add_monitor_common(mpause)

    mres = m_cmds.add_parser("resume", help=monitor_resume.__doc__, description=monitor_resume.__doc__, allow_abbrev=False)
    mres.set_defaults(function=monitor_resume)
    mres.add_argument("monitor_id", help="monitor 编号")
    _add_monitor_common(mres)

    mctrl = m_cmds.add_parser("control", help=monitor_control.__doc__, description=monitor_control.__doc__, allow_abbrev=False)
    mctrl.set_defaults(function=monitor_control)
    mctrl.add_argument("monitor_id", help="monitor 编号")
    mctrl.add_argument("--action", required=True, choices=("pause", "resume", "update", "restart_now"), help="控制动作")
    mctrl.add_argument("--delivery", choices=("steer", "inject", "followup"), default=argparse.SUPPRESS, help="通知投递模式")
    mctrl.add_argument("--quiet", dest="quiet", action="store_true", default=argparse.SUPPRESS, help="开启静默模式")
    mctrl.add_argument("--no-quiet", dest="quiet", action="store_false", default=argparse.SUPPRESS, help="关闭静默模式")
    mctrl.add_argument("--restart", choices=("never", "on-failure", "always"), default=argparse.SUPPRESS, help="重启策略")
    mctrl.add_argument("--ignore-line", dest="ignore_stdout_lines", action="append", default=argparse.SUPPRESS, help="精确忽略的 stdout 行（可重复）")
    mctrl.add_argument("--ignore-pattern", dest="ignore_stdout_patterns", action="append", default=argparse.SUPPRESS, help="忽略的 stdout 正则（可重复）")
    mctrl.add_argument("--match-pattern", dest="match_stdout_patterns", action="append", default=argparse.SUPPRESS, help="只保留匹配的 stdout 正则（可重复）")
    mctrl.add_argument("--coalesce-ms", type=int, default=argparse.SUPPRESS, help="行合并窗口毫秒数")
    _add_monitor_common(mctrl)

    mcfg = m_cmds.add_parser("config", help=monitor_config.__doc__, description=monitor_config.__doc__, allow_abbrev=False)
    mcfg.set_defaults(function=_cli_monitor_config)
    mcfg.add_argument("action", nargs="?", default="get", choices=("get", "set", "reset"), help="配置操作（get/set/reset）")
    mcfg.add_argument("--json-patch", dest="json_patch", default=argparse.SUPPRESS, help="JSON 对象格式的局部配置更新")
    _add_monitor_common(mcfg)

    return parser


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    if raw[:1] == ["--local"]:
        raw = raw[1:]
    parser = _build_parser()
    args = vars(parser.parse_args(raw))
    function = args.pop("function")
    args.pop("_top_command", None)
    args.pop("_monitor_subcommand", None)
    args.pop("json", None)
    if "local" in inspect.signature(function).parameters and "host" not in args:
        args["local"] = True
    try:
        receipt = asyncio.run(_invoke(function, args))
    except (ValueError, OSError) as error:
        print(str(error), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    print(json.dumps(receipt, ensure_ascii=False))
    return _exit_code(receipt)
