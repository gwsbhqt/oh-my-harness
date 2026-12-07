"""Contracts shared by the Cra and Chrome backends."""
from __future__ import annotations

import copyreg
import json
import math
from importlib.resources import files


CONTROL_SCHEMAS = json.loads(files(__package__).joinpath("control_tools.json").read_text(encoding="utf-8"))


TOOL_DESCRIPTIONS = {
    'tabs_list': '列出浏览器中的标签及其编号。',
    'tabs_search': '按关键词、空间、分组或文件夹搜索已打开的标签。',
    'tab_open': '打开一个网页，返回本次任务可使用的 tabId。默认后台打开。',
    'tab_show': '在浏览器窗口中显示标签。',
    'tab_close': '关闭指定的标签。',
    'tab_move': '在侧栏中移动标签。',
    'tab_update': '更新标签的标题、静音或休眠状态。',
    'folder_create': '在浏览器空间中建立文件夹。',
    'history_search': '按文字搜索浏览历史。',
    'site_notes': '读取或更新站点笔记。',
    'page_snapshot': '读取页面控件及其引用 ref，可按名称查询。',
    'page_read': '分段读取可见正文与链接，或传 ref 读取本次触碰输入框后的新增文字。',
    'page_click': '在指定标签内点击一个控件或截图位置。',
    'page_fill': '替换输入框中的内容。',
    'page_type': '向指定控件或当前焦点输入文字。',
    'page_press': '向页面发送按键或组合键。',
    'page_hover': '把指针移到指定控件或截图位置。',
    'page_scroll': '以像素为单位向页面发送滚轮输入。',
    'page_select': '按值或可见名称选择选项。',
    'page_drag': '把源控件拖到指定的目标控件，或沿截图坐标路径拖动。',
    'page_wait': '等待网页就绪，并满足指定的网址、文字与元素条件。',
    'page_navigate': '在指定标签内打开网址。',
    'page_history': '后退、前进或刷新指定标签。',
    'page_dialog': '答复当前网页对话框。',
    'page_screenshot': '获取当前视口、整页或单个元素的内联截图（≤1280px，支持 jpeg/png）。',
    'page_pdf': '把页面导出为 PDF。',
    'page_network': '查看该标签发出的网络请求列表，传 id 查看脱敏头、重定向与耗时，配 body=true 查看正文。',
    'page_console': '读取该标签的控制台记录与对象预览，传 id 可展开单条完整堆栈和嵌套对象。',
    'page_styles': '只读检查元素（ref 或 selector）的计算样式与匹配的 CSS 级联规则。',
    'page_evaluate': '在此页面计算 JavaScript 表达式。',
    'page_upload': '将选择的本机文件附加到网页文件控件。',
    'page_download': '在无窗口标签内下载指定网址。',
    'download_status': '查看此前启动的下载进度。',
    'download_cancel': '取消指定的下载任务。',
    'page_batch': '在同一标签顺序执行一组网页操作。',
    'debug_full_page_screenshot': '将所选网页的完整 PNG 保存到新的本机文件，保留设备像素。',
    'compare_screenshots': '在本机比较两张 PNG 的像素，可将变化区域标红并保存。',
    'debug_viewport': '设置新开测试标签的视口，省略尺寸时恢复默认。',
    'debug_mock_json': '为本次新开的回环开发页的指定 GET/HEAD 接口提供 JSON 或错误状态。',
    'debug_mock_status': '读取该测试响应的命中、错误和实际送达次数。',
    'debug_mock_clear': '撤销本会话在这个开发标签设置的测试响应。',
    'debug_trace_start': '从这张页面开始记录性能。',
    'debug_trace_stop': '停止性能记录并返回结果。',
    'debug_heap_snapshot': '采集这张页面的内存快照到文件。',
}


class BrowserError(Exception):
    """A rejected call or an operation whose result could not be confirmed."""

    __snapshot_exception_fields__ = {"code": str, "outcome": str, "data": object}

    def __init__(self, code: str, message: str, *, outcome: str = "not_sent", data=None):
        super().__init__(message)
        self.code = code
        self.outcome = outcome
        self.data = data

    def __reduce__(self):
        # Use __new__ because args may hold only the display message.
        return copyreg.__newobj__, (type(self), *self.args), self.__getstate__()

    def __setstate__(self, state):
        if isinstance(state, tuple):
            # object.__getstate__ keeps slot values separate for subclasses that define slots.
            attrs, slots = state
            self.__dict__.update(attrs or {})
            super().__setstate__(slots)
        else:
            super().__setstate__(state)

    def as_dict(self):
        result = {"code": self.code, "message": str(self), "outcome": self.outcome}
        if self.data is not None:
            result["data"] = self.data
        return result


def validate(value, schema, path):
    """Validate the schema features used by the published and live MCP tools."""
    if schema is False:
        raise BrowserError("invalid_arguments", f"{path} is not allowed")
    if not isinstance(schema, dict):
        return
    kind = schema.get("type")
    kinds = kind if isinstance(kind, list) else ([kind] if isinstance(kind, str) else [])
    valid = {
        "null": value is None,
        "object": isinstance(value, dict), "array": isinstance(value, list),
        "string": isinstance(value, str), "boolean": type(value) is bool,
        "integer": type(value) is int,
        "number": type(value) is int or (type(value) is float and math.isfinite(value)),
    }
    if kinds and all(item in valid for item in kinds) and not any(valid[item] for item in kinds):
        raise BrowserError("invalid_arguments", f"{path} expects {' or '.join(kinds)}")
    if "enum" in schema and value not in schema["enum"]:
        raise BrowserError("invalid_arguments", f"{path} must be one of {schema['enum']}")
    composite = any(keyword in schema for keyword in ("anyOf", "oneOf", "allOf", "patternProperties", "$ref"))
    if isinstance(value, dict) and ("object" in kinds or (not kinds and ("properties" in schema or "required" in schema))):
        if not any(keyword in schema for keyword in ("anyOf", "oneOf", "$ref")):
            missing = set(schema.get("required", ())) - value.keys()
            if missing:
                raise BrowserError("invalid_arguments", f"{path} requires {', '.join(sorted(missing))}")
        props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
        extra_schema = schema.get("additionalProperties")
        for key, item in value.items():
            if key in props:
                validate(item, props[key], f"{path}.{key}")
            elif extra_schema is False and not composite:
                raise BrowserError("invalid_arguments", f"Unknown option {path}.{key}")
            elif isinstance(extra_schema, dict) and not composite:
                validate(item, extra_schema, f"{path}.{key}")
    elif isinstance(value, list) and ("array" in kinds or (not kinds and "items" in schema)):
        if len(value) < schema.get("minItems", 0) or len(value) > schema.get("maxItems", math.inf):
            raise BrowserError("invalid_arguments", f"Invalid number of items in {path}")
        items_schema = schema.get("items")
        if isinstance(items_schema, dict):
            for idx, item in enumerate(value):
                validate(item, items_schema, f"{path}[{idx}]")
    elif isinstance(value, str) and ("string" in kinds or not kinds):
        if not schema.get("minLength", 0) <= len(value) <= schema.get("maxLength", math.inf):
            raise BrowserError("invalid_arguments", f"Invalid length for {path}")
    elif (type(value) is int or (type(value) is float and math.isfinite(value))) and (
        not kinds or "integer" in kinds or "number" in kinds
    ):
        if not schema.get("minimum", -math.inf) <= value <= schema.get("maximum", math.inf):
            raise BrowserError("invalid_arguments", f"{path} is outside the permitted range")


def mcp_result(value):
    if isinstance(value, dict) and isinstance(value.get("content"), list):
        return value
    return {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False, allow_nan=False)}]}


def checked_reply(name, reply):
    if not isinstance(reply, dict) or not isinstance(reply.get("content"), list):
        raise BrowserError("protocol_error", f"{name} returned an invalid MCP result", outcome="unknown")
    if reply.get("isError"):
        message = "\n".join(block.get("text", "") for block in reply["content"] if block.get("type") == "text")
        raise BrowserError("tool_error", message or f"{name} failed", outcome="unknown", data=reply)
    return reply


def native_value(name, reply):
    blocks = checked_reply(name, reply)["content"]
    if len(blocks) == 1 and blocks[0].get("type") == "text":
        text = blocks[0].get("text", "")
        try:
            return json.loads(text)
        except (ValueError, TypeError):
            return text
    return reply
