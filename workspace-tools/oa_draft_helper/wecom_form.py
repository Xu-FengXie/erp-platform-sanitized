import calendar
import re
from dataclasses import dataclass
from datetime import date
from time import monotonic, sleep
from typing import Any
from urllib.parse import parse_qs, urlsplit


TEMPLATE = "Inquiry & purchase request"
CHOICES = {"Purchase Type", "Project name", "Std./None Std.", "Basic Unit"}
REVIEW_FIELDS = {
    "Product Classification", "Product Name(CN)", "Type/Main Spec.", "Drawing No.",
    "Project name", "QTY", "Apply Reason", "Expect Date", "Remark",
}


class FormError(RuntimeError):
    pass


@dataclass
class FillResult:
    filled: list[str]
    manual: list[str]


def normalized_choice(value: str) -> str:
    return "".join(value.split()).casefold()


def approval_route(url: str) -> str | None:
    location = urlsplit(url)
    if (location.scheme, location.hostname, location.path.rstrip("/")) != (
        "https", "app.work.weixin.qq.com", "/wework_admin/approval_v3",
    ):
        return None
    route, _, query = location.fragment.partition("?")
    params = parse_qs(query)
    if route == "/detail" or params.get("sp_id"):
        return "detail"
    if route in ("", "/") and params.get("template_id"):
        return "draft"
    if route == "/home":
        return "home"
    if route.startswith("/home/"):
        return "history"
    return "loading"


def viewport_point(rect: tuple[int, int, int, int], view: tuple[int, int, int, int]) -> tuple[int, int] | None:
    left, top = max(rect[0], view[0]), max(rect[1], view[1])
    right, bottom = min(rect[2], view[2]), min(rect[3], view[3])
    return ((left + right) // 2, (top + bottom) // 2) if left < right and top < bottom else None


def bounds(rect) -> tuple[int, int, int, int]:
    return rect.left, rect.top, rect.right, rect.bottom


def current_month_slots(days: list[int], year: int, month: int) -> dict[int, int]:
    sequence = list(range(1, calendar.monthrange(year, month)[1] + 1))
    starts = [i for i in range(len(days) - len(sequence) + 1)
              if days[i:i + len(sequence)] == sequence]
    return {day: starts[0] + day - 1 for day in sequence} if len(starts) == 1 else {}


def poll(call, seconds: float = 2):
    end = monotonic() + seconds
    while True:
        result = call()
        if result or monotonic() >= end:
            return result
        sleep(0.08)


def native_window_handles(class_name: str, *, title: str | None = None, process_id: int | None = None) -> list[int]:
    import win32gui
    import win32process
    from pywintypes import error as WindowError

    handles: list[int] = []

    def collect(handle: int, _: Any) -> bool:
        try:
            if (win32gui.GetClassName(handle) == class_name
                    and (title is None or win32gui.GetWindowText(handle) == title)
                    and (process_id is None or (win32gui.IsWindowVisible(handle)
                         and win32process.GetWindowThreadProcessId(handle)[1] == process_id))):
                handles.append(handle)
        except WindowError:
            pass  # A window can close during enumeration.
        return True

    win32gui.EnumWindows(collect, None)
    return handles


class WeComForm:
    def __init__(self, *, open_template: bool = False):
        import win32gui
        from pywinauto import Desktop, keyboard, mouse

        self.gui, self.keyboard, self.mouse = win32gui, keyboard, mouse
        from pywintypes import error as WindowError
        self.window_error = WindowError
        # Only resolve UI Automation for known WeCom handles; desktop-wide UIA can block.
        roots = native_window_handles("WeWorkWindow", title="企业微信")
        if len(roots) != 1:
            raise FormError("请先登录企业微信，并打开采购申请表单。")
        self.handle = roots[0]
        self.desktop = Desktop(backend="uia")
        self.root = self.desktop.window(handle=self.handle).wrapper_object()
        self.cancel = lambda: False
        self.document = None if open_template else self.find_document()

    @staticmethod
    def name(control: Any) -> str:
        return control.element_info.name or ""

    @staticmethod
    def kind(control: Any) -> str:
        return control.element_info.control_type

    @staticmethod
    def value(control: Any) -> str:
        try:
            value = control.iface_value.CurrentValue
        except Exception:
            try:
                value = control.element_info.element.GetCurrentPropertyValue(30045)
            except Exception:
                return ""
        return value.strip() if isinstance(value, str) else ""

    def approval_page(self):
        for doc in self.root.descendants(control_type="Document"):
            area = doc.rectangle()
            hwnd = doc.element_info.handle
            if (area.width() <= 0 or area.height() <= 0
                    or (hwnd and not self.gui.IsWindowVisible(hwnd))):
                continue
            route = approval_route(self.value(doc))
            if route is not None:
                return route, doc
        return None, None

    def draft_candidates(self):
        route, doc = self.approval_page()
        if route == "draft":
            children = doc.children()
            if {TEMPLATE, "提交"} <= {self.name(c) for c in children}:
                yield doc, children

    def find_document(self, *, required=True):
        for doc, items in self.draft_candidates():
            try:
                self.field("Apply Reason", items)
                self.field("Product Classification", items)
            except FormError:
                continue
            else:
                return doc
        if required:
            raise FormError(f"请在企业微信打开「{TEMPLATE}」的新申请表单，再点击填入。")
        return None

    def parts(self) -> list:
        return self.document.children()

    def field(self, label: str, parts: list | None = None) -> tuple[int, Any]:
        items = self.parts() if parts is None else parts
        hits = []
        for i, item in enumerate(items[:-1]):
            if self.kind(item) != "Text" or self.name(item) != label:
                continue
            for j in range(i + 1, min(len(items), i + 4)):
                candidate = items[j]
                if self.kind(candidate) == "Edit":
                    hits.append(j)
                    break
                if self.kind(candidate) != "Text" or self.name(candidate).strip() not in ("", "*", "＊"):
                    break
        if len(hits) != 1:
            if len(hits) > 1:
                raise FormError("表单含多条物料明细，请打开新的单条申请表单。")
            raise FormError(f"未找到字段「{label}」。")
        return hits[0], items[hits[0]]

    def guard(self, window: int | None = None) -> None:
        if self.cancel():
            raise FormError("已停止自动填写。")
        target = self.handle if window is None else window
        active = self.gui.GetForegroundWindow()
        if not self.belongs_to(active, target):
            raise FormError("企业微信不在前台，已停止操作。")

    def belongs_to(self, hwnd: int, target: int) -> bool:
        if not hwnd or not self.gui.IsWindow(hwnd):
            return False
        try:
            return hwnd == target or self.gui.GetAncestor(hwnd, 2) == target
        except self.window_error:
            return False

    def activate(self) -> None:
        self.close_readonly_details()
        if self.gui.IsIconic(self.handle):
            self.gui.ShowWindow(self.handle, 9)
        if not self.belongs_to(self.gui.GetForegroundWindow(), self.handle):
            try:
                self.gui.SetForegroundWindow(self.handle)
            except self.window_error:
                # Windows can refuse focus transfer while a previous window is closing.
                try:
                    self.root.set_focus()
                except self.window_error:
                    pass
        if not poll(lambda: self.belongs_to(self.gui.GetForegroundWindow(), self.handle), 3):
            raise FormError("无法把企业微信切到前台。请关闭挡住企微的弹窗后重试。")
        self.guard()

    def click_point(self, point: tuple[int, int], handle: int | None = None) -> None:
        handle = self.handle if handle is None else handle
        self.guard(handle)
        if not self.belongs_to(self.gui.WindowFromPoint(point), handle):
            raise FormError("表单被其它窗口遮挡。")
        self.mouse.click(coords=point)

    def click_native_label(self, area: tuple[int, int, int, int], label: str) -> None:
        from native_labels import find_labels

        self.guard()
        points = find_labels(area, label)
        if not points:
            raise FormError(f"未识别到企微「{label}」入口。")
        self.click_point(min(points, key=lambda point: (point[1], point[0])))

    def template_choice(self):
        route, doc = self.approval_page()
        if route != "home":
            return None
        area = doc.rectangle()
        labels = [c for c in doc.children() if self.kind(c) == "Text" and self.name(c) == TEMPLATE]
        for control in labels:
            if self.center_in(control, area):
                return doc, control
        for control in labels:
            try:
                control.iface_scroll_item.ScrollIntoView()
                if self.center_in(control, area):
                    return doc, control
            except Exception:
                continue
        return None

    def workbench_visible(self) -> bool:
        return any(self.name(pane) == "企业微信-工作台" and self.center_in(pane, self.root.rectangle())
                   for pane in self.root.descendants(control_type="Pane"))

    def open_approval(self) -> None:
        import ctypes

        r = self.root.rectangle()
        scale = (ctypes.windll.user32.GetDpiForWindow(self.handle) or 96) / 96
        px = lambda offset: round(offset * scale)
        if not self.workbench_visible():
            self.click_native_label((r.left, r.top + px(260), r.left + px(150),
                                     min(r.top + px(465), r.bottom)), "工作台")
            if not poll(self.workbench_visible, 4):
                raise FormError("企业微信没有打开工作台。")
        if self.approval_page()[0] in ("draft", "detail", "home", "history"):
            return
        self.click_native_label((r.left + px(155), r.top + px(90), r.right,
                                 min(r.top + px(295), r.bottom)), "审批")

    def leave_detail(self, doc: Any) -> None:
        items = doc.children()
        area = doc.rectangle()
        if not items or not {"审批编号", "提交时间"} <= {self.name(c) for c in items}:
            raise FormError("当前审批详情未加载完成，未执行返回。")
        back = items[0]
        point = back.rectangle().mid_point()
        if (self.kind(back) != "Button" or self.name(back) not in ("", "返回")
                or not self.center_in(back, area)
                or point.x > area.left + 100 or point.y > area.top + 72):
            raise FormError("未识别到审批详情的返回按钮。")
        self.click_point((point.x, point.y))

    def close_readonly_details(self) -> None:
        for handle in native_window_handles("ApprovalCefBrowserWindow", process_id=self.root.process_id()):
            window = self.desktop.window(handle=handle).wrapper_object()
            if not any(approval_route(self.value(doc)) == "detail"
                       and {"审批编号", "提交时间"} <= {self.name(c) for c in doc.children()}
                       for doc in window.descendants(control_type="Document")):
                continue
            if self.cancel():
                raise FormError("已停止自动填写。")
            self.gui.PostMessage(handle, 0x0010, 0, 0)  # WM_CLOSE, no approval action.
            if not poll(lambda: not self.gui.IsWindowVisible(handle), 3):
                raise FormError("请关闭上一笔已提交 OA 的详情窗口后重试。")

    def show_templates(self, doc: Any) -> None:
        area = doc.rectangle()
        targets = set()
        for item in doc.descendants(control_type="Text"):
            if self.name(item) == "发起申请" and self.center_in(item, area):
                point = item.rectangle().mid_point()
                if point.x < area.left + min(260, area.width() // 3):
                    targets.add((point.x, point.y))
        if len(targets) != 1:
            raise FormError("未找到审批列表左侧的「发起申请」入口。")
        self.click_point(targets.pop())

    def wait_for_form(self, labels) -> None:
        missing = None

        def ready():
            nonlocal missing
            self.guard()
            for doc, items in self.draft_candidates():
                for label in labels:
                    try:
                        _, field = self.field(label, items)
                        if not field.is_enabled():
                            raise FormError("输入框还未启用。")
                    except FormError:
                        missing = label
                        break
                else:
                    return doc
            return None

        self.document = poll(ready, 12)
        if self.document is None:
            detail = f"未等到字段「{missing}」的可用输入框。" if missing else "新申请表单未加载完成。"
            raise FormError(detail)

    def wait_for_page(self, accepts, seconds: float):
        def current():
            self.guard()
            page = self.approval_page()
            return page if accepts(page[0]) else None

        return poll(current, seconds) or (None, None)

    def ensure_form(self, labels=REVIEW_FIELDS) -> None:
        route, doc = self.approval_page()
        if route == "draft":
            self.wait_for_form(labels)
            return
        if route == "detail":
            self.leave_detail(doc)
            route, doc = self.wait_for_page(lambda state: state not in ("detail", "loading"), 5)
        if route not in ("home", "history", "draft"):
            self.open_approval()
            route, doc = self.wait_for_page(lambda state: state in ("draft", "detail", "home", "history"), 8)
        if route == "detail":
            self.leave_detail(doc)
            route, doc = self.wait_for_page(lambda state: state not in ("detail", "loading"), 5)
            if route is None:
                self.open_approval()
                route, doc = self.wait_for_page(lambda state: state in ("home", "history", "draft"), 8)
        if route == "draft":
            self.wait_for_form(labels)
            return
        if route == "history":
            self.show_templates(doc)
            route, doc = self.wait_for_page(lambda state: state == "home", 6)
        if route != "home":
            raise FormError("未进入采购审批模板列表。")
        choice = poll(self.template_choice, 7)
        if not choice:
            raise FormError(f"审批中未找到「{TEMPLATE}」模板。")
        _, template = choice
        point = template.rectangle().mid_point()
        self.click_point((point.x, point.y))
        self.wait_for_form(labels)

    def content_rect(self):
        area = self.document.rectangle()
        for item in self.parts():
            if self.kind(item) == "Button" and self.name(item) == "提交":
                footer = item.rectangle()
                if footer.top > area.top:
                    area.bottom = min(area.bottom, footer.top - 4)
                break
        return area

    @staticmethod
    def center_in(item: Any, area: Any) -> bool:
        rect = item.rectangle()
        pt = rect.mid_point()
        return (rect.width() > 0 and rect.height() > 0 and area.left <= pt.x < area.right
                and area.top <= pt.y < area.bottom)

    def click(self, item: Any, *, modal: Any = None) -> None:
        area = modal.rectangle() if modal is not None else self.content_rect()
        if not self.center_in(item, area) or self.name(item) in {"提交", "提交申请", "取消", "添加附件"}:
            raise FormError("控件被遮挡或不在可操作区域。")
        handle = self.handle if modal is None else modal.handle
        pt = item.rectangle().mid_point()
        self.click_point((pt.x, pt.y), handle)

    def scroll_at(self, point: tuple[int, int], direction: int) -> None:
        self.guard()
        if not self.belongs_to(self.gui.WindowFromPoint(point), self.handle):
            raise FormError("滚动位置不在企微表单内。")
        self.mouse.scroll(coords=point, wheel_dist=direction)

    def scroll_field(self, getter, *, fully_visible: bool = False):
        for _ in range(35):
            items = self.parts()
            index, target = getter(items)
            area = self.content_rect()
            rect = target.rectangle()
            # A textarea center can be reported inside the form while a fixed footer covers it.
            clear = not fully_visible or (rect.top >= area.top + 8 and rect.bottom <= area.bottom - 8)
            if clear and self.center_in(target, area):
                return target
            visible = [i for i, item in enumerate(items) if self.kind(item) == "Edit"
                       and self.center_in(item, area)]
            clipped_top = fully_visible and rect.height() > 0 and rect.top < area.top + 8
            direction = 1 if clipped_top or (visible and index < visible[0]) else -1
            x, y = area.right - 28, (area.top + area.bottom) // 2
            self.scroll_at((x, y), direction * 3)
            sleep(0.10)
        raise FormError("无法滚动定位目标控件。")

    def focused(self, element) -> bool:
        return bool(element.element_info.element.CurrentHasKeyboardFocus)

    def type_text(self, element: Any, text: str, *, modal: Any = None) -> None:
        self.click(element, modal=modal)
        if not poll(lambda: self.focused(element), 0.7):
            raise FormError("输入框没有获得焦点，未发送键盘输入。")
        # Quote pywinauto metacharacters; send no Enter or Tab.
        line = " ".join(text.splitlines())
        literal = re.sub(r"[+^%~(){}]", lambda m: "{" + m[0] + "}", line)
        self.guard(modal.handle if modal is not None else None)
        self.keyboard.send_keys("^a", pause=0)
        if literal:
            self.keyboard.send_keys(literal, pause=0, with_spaces=True)
        else:
            self.keyboard.send_keys("{BACKSPACE}", pause=0)

    def edit(self, label: str, expected: str) -> None:
        element = self.scroll_field(lambda items: self.field(label, items), fully_visible=label == "Remark")
        if self.value(element) == expected:
            return
        self.type_text(element, expected)
        def matches():
            return self.value(self.field(label)[1]) == " ".join(expected.splitlines())

        if not poll(matches, 0.8):
            raise FormError("未能回读确认输入值。")
        if label == "Remark":
            area = self.content_rect()
            heading = next((c for c in self.parts() if self.kind(c) == "Text"
                            and self.name(c) == TEMPLATE and self.center_in(c, area)), None)
            if heading is None:
                raise FormError("备注已输入，未能验证失焦后是否保留。")
            self.click(heading)
            if not poll(matches, 0.8):
                raise FormError("备注在离开输入框后未保留，请手动核对。")

    def option_list(self):
        for control in self.parts():
            if self.kind(control) != "List":
                continue
            options = control.children(control_type="ListItem")
            if options and control.rectangle().width() > 0:
                return control, options
        return None

    def dismiss_picker(self) -> None:
        if not (self.option_list() or self.calendar_panel()):
            return
        area = self.content_rect()
        label = next((c for c in self.parts() if self.name(c) == TEMPLATE
                      and self.center_in(c, area)), None)
        if label is not None:
            self.click(label)
            sleep(0.12)
        if self.option_list() or self.calendar_panel():
            raise FormError("请手动关闭表单中已打开的选项或日历。")

    def select(self, label: str, expected: str) -> None:
        element = self.scroll_field(lambda items: self.field(label, items))
        if normalized_choice(self.value(element)) == normalized_choice(expected):
            return
        self.click(element)
        try:
            result = poll(self.option_list)
            if not result:
                raise FormError("未找到下拉选项。")
            for _ in range(32):
                popup, options = self.option_list() or result
                matches = [i for i, item in enumerate(options)
                           if normalized_choice(self.name(item) or "".join(self.name(c) for c in item.children()))
                           == normalized_choice(expected)]
                if len(matches) != 1:
                    raise FormError(f"下拉中未找到唯一匹配「{expected}」。")
                index = matches[0]
                target = options[index]
                area, view = popup.rectangle(), self.content_rect()
                if self.center_in(target, area) and self.center_in(target, view):
                    self.click(target)
                    if poll(lambda: normalized_choice(self.value(self.field(label)[1])) ==
                            normalized_choice(expected)):
                        return
                    raise FormError(f"未能回读确认「{expected}」。")
                visible = [i for i, item in enumerate(options) if self.center_in(item, area)
                           and self.center_in(item, view)]
                direction = 1 if visible and index < visible[0] else -1
                if visible:
                    anchor = options[visible[len(visible) // 2]].rectangle().mid_point()
                    point = (anchor.x, anchor.y)
                else:
                    point = viewport_point(bounds(area), bounds(view))
                if point is None:
                    raise FormError("下拉面板不在当前表单可见范围内。")
                self.scroll_at(point, direction * 2)
                sleep(0.10)
            raise FormError(f"无法滚动到选项「{expected}」。")
        finally:
            self.dismiss_picker()

    def calendar_panel(self):
        items = self.parts()
        previous = next((i for i, item in enumerate(items) if self.name(item) == "上个月"), -1)
        if previous < 3 or previous + 2 >= len(items):
            return None
        month, year, before, after, table = items[previous - 3], items[previous - 2], *items[previous:previous + 3]
        m = re.search(r"\d+", self.value(month))
        y = re.fullmatch(r"\d{4}", self.value(year))
        if m and y and self.name(after) == "下个月" and self.kind(table) == "Table":
            return int(y[0]), int(m[0]), before, after, table
        return None

    def choose_date(self, label: str, expected: date) -> None:
        def matches() -> bool:
            current = self.value(self.field(label)[1])
            match = re.fullmatch(r"(\d{4})[/-](\d{1,2})[/-](\d{1,2})", current)
            return bool(match and tuple(map(int, match.groups())) ==
                        (expected.year, expected.month, expected.day))

        element = self.scroll_field(lambda items: self.field(label, items))
        if matches():
            return
        self.click(element)
        try:
            panel = poll(self.calendar_panel)
            if not panel:
                raise FormError("未识别出日期选择器。")
            y, m, _, _, _ = panel
            months = (expected.year - y) * 12 + expected.month - m
            if abs(months) > 18:
                raise FormError("日期与当前日历相差较远，请手动选择。")
            for _ in range(abs(months)):
                y, m, before, after, _ = panel
                self.click(after if months > 0 else before)
                panel = poll(lambda: (found := self.calendar_panel()) and found[:2] != (y, m) and found)
                if not panel:
                    raise FormError("日期选择器未切换月份。")
            y, m, _, _, table = panel
            cells = [c for c in table.descendants(control_type="DataItem") if self.name(c).isdigit()]
            slots = current_month_slots([int(self.name(c)) for c in cells], y, m)
            if (y, m) != (expected.year, expected.month) or expected.day not in slots:
                raise FormError("不能唯一确认日期单元格。")
            self.click(cells[slots[expected.day]])
            if not poll(matches):
                raise FormError("未能回读确认日期。")
        finally:
            self.dismiss_picker()

    def preflight(self, fields: dict[str, str | date], *, require_blank: bool = False) -> None:
        items = self.parts()
        controls = {label: self.field(label, items)[1] for label in fields}
        if require_blank:
            # Apply Date and the default purchase type may be prefilled by the template.
            if any(self.value(control) for label, control in controls.items()
                   if label not in {"Apply Date", "Purchase Type"}):
                raise FormError("表单已有未提交的申请内容，未改动。请先处理当前草稿，再发起新申请。")
            return
        existing_code = self.value(controls["Product Classification"])
        if existing_code and existing_code != fields["Product Classification"]:
            raise FormError("表单已有其它物料编码，未改动。请先打开一张新申请。")
        if existing_code:
            actual_project = self.value(self.field("Project name", items)[1])
            if actual_project and normalized_choice(actual_project) != normalized_choice(str(fields["Project name"])):
                raise FormError("表单已有其它项目，未改动。请先打开一张新申请。")
        if not existing_code:
            for label in ("Product Name(CN)", "Drawing No.", "Type/Main Spec.", "Apply Reason", "QTY"):
                if self.value(self.field(label, items)[1]):
                    raise FormError("表单已有未完成的申请内容，未改动。请先打开一张新申请。")

    def fill(self, fields: dict[str, str | date], stopped, progress, *, require_blank: bool = False) -> FillResult:
        self.cancel = stopped
        progress("打开采购审批")
        self.activate()
        self.ensure_form(tuple(fields))
        self.preflight(fields, require_blank=require_blank)
        self.dismiss_picker()
        result = FillResult([], [])
        for label, value in fields.items():
            self.guard()
            progress(label)
            try:
                if isinstance(value, date):
                    self.choose_date(label, value)
                elif label in CHOICES:
                    self.select(label, value)
                else:
                    self.edit(label, value)
            except FormError as exc:
                self.guard()
                result.manual.append(f"{label}：{exc}")
                self.dismiss_picker()
            else:
                result.filled.append(label)
        return result
