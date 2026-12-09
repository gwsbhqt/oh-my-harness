中文 | [English](README.en.md)

# monitor-core

[← 返回首页](../README.md)

面向多宿主的纯标准库后台进程监听核心运行时：进程组生命周期管理、增量 UTF-8 行流读取与防截断、正交行过滤与防洪节流、文件锁 JSONL 收件箱与消息渲染。

## 职责边界

- **100% 宿主无关**：仅依赖 Python 标准库，不包含任何宿主路径或客户端逻辑，通过 `deliver_fn` 与 `check_owner_fn` 回调接入任意宿主（如 [`agy-bridge`](../agy-bridge/README.md)）。
- **核心模块**：`models`、`config`、`stream`、`formatting`、`inbox`、`manager`。

## 运行测试

```sh
uv run --python 3.14 python -m unittest discover -s tests -v
```
