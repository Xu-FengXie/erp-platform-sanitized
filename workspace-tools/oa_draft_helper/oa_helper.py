import os
import argparse
import ctypes
import json
import queue
import threading
import tkinter as tk
import webbrowser
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from oa_data import SYSTEM_ORIGIN, Request, build_fields, read_pending, read_system_requests
from wecom_form import FillResult, FormError, WeComForm


SOURCE = Path(os.getenv("ERP_WORKSPACE_DIR", "data/demo")) / "业务示例.xlsm"
LOCAL_TZ = timezone(timedelta(hours=8))
LABELS = {
    "打开采购审批": "打开采购审批",
    "Apply Date": "申请日期", "Apply Reason": "申请说明", "Purchase Type": "采购类型",
    "Project name": "项目", "Product Classification": "物料编码",
    "Product Name(CN)": "中文名称", "Product Name(EN)": "英文名称",
    "Std./None Std.": "标准／非标", "Drawing No.": "图号", "Type/Main Spec.": "规格型号",
    "Product Description(CN)": "中文描述", "Product Description(EN)": "英文描述",
    "Brandname(CN&EN)": "品牌", "QTY": "需求数量", "Basic Unit": "单位", "Expect Date": "需求时间",
    "Request reason": "用途", "Remark": "备注",
}


def today_local() -> date:
    return datetime.now(LOCAL_TZ).date()


def fill_wecom(fields, stopped, progress, *, require_blank: bool = False) -> FillResult:
    import pythoncom
    import win32api

    pythoncom.CoInitialize()
    try:
        form = WeComForm(open_template=True)
        return form.fill(fields, lambda: stopped() or bool(win32api.GetAsyncKeyState(0x77) & 0x8000),
                         progress, require_blank=require_blank)
    finally:
        pythoncom.CoUninitialize()


def fill_selected_oa(item_ids: tuple[int, ...]) -> None:
    stage = "读取选中的需求"

    def progress(label: str) -> None:
        nonlocal stage
        stage = LABELS[label]

    try:
        row, = read_system_requests(item_ids)
        fields = build_fields(row, bool(row.custom), today_local())
        stage = "连接企业微信"
        result = fill_wecom(fields, lambda: False, progress, require_blank=True)
    except (ValueError, FormError, OSError) as exc:
        print(json.dumps({"error": f"{stage}：{exc}。OA 未提交。"}))
        raise SystemExit(1) from None
    except Exception as exc:
        print(json.dumps({"error": f"{stage}失败（{type(exc).__name__}）。请检查企业微信当前表单；OA 未提交。"}))
        raise SystemExit(1) from None

    manual = []
    for detail in result.manual:
        label, separator, reason = detail.partition("：")
        manual.append(LABELS.get(label, label) + separator + reason)
    print(json.dumps({"filled": len(result.filled), "manual": manual}))


class Helper:
    def __init__(self, root: tk.Tk, path: Path | None, item_ids: tuple[int, ...] = ()):
        self.root = root
        self.root.title("采购 OA 填单助手")
        self.root.geometry("1000x670")
        self.root.minsize(840, 575)
        self.path = path
        self.item_ids = item_ids
        self.requests: dict[int, Request] = {}
        self.pending: queue.Queue = queue.Queue()
        self.running = False
        self.cancel = threading.Event()
        self.query = tk.StringVar()
        self.part_type = tk.StringVar()
        self.reason = tk.StringVar()
        self.source_text = tk.StringVar(value=str(self.path) if self.path else "物料需求请购 · 本次勾选明细")
        self.status = tk.StringVar()
        self.selection_status = tk.StringVar()

        frame = ttk.Frame(root, padding=(14, 12))
        frame.pack(fill="both", expand=True)
        source = ttk.Frame(frame)
        source.pack(fill="x")
        ttk.Label(source, text="来源").pack(side="left")
        ttk.Entry(source, textvariable=self.source_text, state="readonly").pack(side="left", fill="x",
                                                                                expand=True, padx=8)
        self.browse_button = None
        if self.path:
            self.browse_button = ttk.Button(source, text="选择文件…", command=self.browse)
            self.browse_button.pack(side="left")
        self.reload_button = ttk.Button(source, text="刷新", command=self.reload)
        self.reload_button.pack(side="left", padx=(6, 0))
        filters = ttk.Frame(frame)
        filters.pack(fill="x", pady=(9, 6))
        ttk.Label(filters, text="检索").pack(side="left")
        search = ttk.Entry(filters, textvariable=self.query, width=34)
        search.pack(side="left", padx=8)
        ttk.Label(filters, textvariable=self.selection_status).pack(side="left", padx=8)

        self.req_tree = self.table(frame, ("需求追踪号" if self.item_ids else "行号", "请购人", "项目", "物料编码", "名称", "规格型号", "数量", "需求时间"),
                                   (172 if self.item_ids else 50, 80, 110, 135, 125, 166, 63, 93), height=7)
        self.req_tree.bind("<<TreeviewSelect>>", self.request_selected)

        options = ttk.Frame(frame)
        options.pack(fill="x", pady=8)
        ttk.Label(options, text="物料类型").grid(row=0, column=0, sticky="w")
        self.part_types = ttk.Combobox(options, textvariable=self.part_type, state="readonly",
                                       values=("标准件", "非标件"), width=9)
        self.part_types.grid(row=0, column=1, sticky="w", padx=(6, 14))
        ttk.Label(options, text="申请说明").grid(row=0, column=2, sticky="w")
        self.reason_entry = ttk.Entry(options, textvariable=self.reason, width=26)
        self.reason_entry.grid(row=0, column=3, sticky="ew", padx=(6, 0))
        options.columnconfigure(3, weight=1)

        ttk.Label(frame, text="OA 字段预览").pack(anchor="w", pady=(0, 4))
        self.preview = self.table(frame, ("字段", "值"), (155, 690), height=8, expand=True)
        self.preview.bind("<Double-1>", lambda _: self.copy_field())
        self.preview.bind("<Control-c>", lambda _: self.copy_field())

        bottom = ttk.Frame(frame)
        bottom.pack(fill="x", pady=(8, 3))
        ttk.Button(bottom, text="复制字段值", command=self.copy_field).pack(side="left")
        self.log_button = ttk.Button(bottom, text="填写结果", command=self.show_result, state="disabled")
        self.log_button.pack(side="right", padx=(6, 0))
        self.fill_button = ttk.Button(bottom, text="填入企业微信 OA", command=self.start, state="disabled")
        self.fill_button.pack(side="right")
        ttk.Label(frame, textvariable=self.status, wraplength=820).pack(anchor="w")
        self.query.trace_add("write", lambda *_: self.render_requests())
        for variable in (self.part_type, self.reason):
            variable.trace_add("write", lambda *_: self.render_preview())
        self.last_result: list[str] = []
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.after(100, self.consume)
        self.reload()
        search.focus_set()

    @staticmethod
    def table(parent, cols, widths, *, height, expand=False):
        wrapper = ttk.Frame(parent)
        wrapper.pack(fill="both" if expand else "x", expand=expand)
        tree = ttk.Treeview(wrapper, columns=cols, show="headings", height=height, selectmode="browse")
        vertical = ttk.Scrollbar(wrapper, orient="vertical", command=tree.yview)
        horizontal = ttk.Scrollbar(wrapper, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        tree.grid(row=0, column=0, sticky="nsew")
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")
        wrapper.rowconfigure(0, weight=1)
        wrapper.columnconfigure(0, weight=1)
        for col, width in zip(cols, widths):
            tree.heading(col, text=col)
            tree.column(col, width=width, minwidth=42, stretch=col in {"名称", "规格型号", "值"},
                        anchor="center" if col in {"行号", "数量", "需求时间"} else "w")
        return tree

    def browse(self):
        if self.path is None:
            return
        selected = filedialog.askopenfilename(parent=self.root, initialdir=self.path.parent,
                                              filetypes=[("Excel 工作簿", "*.xlsm *.xlsx")])
        if selected:
            self.path = Path(selected)
            self.source_text.set(selected)
            self.reload()

    def read_requests(self) -> list[Request]:
        return read_pending(self.path) if self.path else read_system_requests(self.item_ids, skip_submitted=True)

    def reload(self):
        try:
            self.requests = {r.number: r for r in self.read_requests()}
        except (OSError, ValueError, KeyError) as exc:
            self.requests.clear()
            self.status.set(f"读取失败：{exc}")
        except Exception as exc:
            self.requests.clear()
            self.status.set(f"无法读取需求：{exc}。请刷新后重试。")
        else:
            self.status.set(f"已读取 {len(self.requests)} 条未填 OA 的需求。")
        self.render_requests()

    def render_requests(self):
        current = self.req_tree.selection()
        self.req_tree.delete(*self.req_tree.get_children())
        terms = self.query.get().casefold().split()
        for number, row in self.requests.items():
            values = (row.trace or number, row.applicant, row.project, row.code, row.name, row.model,
                      f"{row.quantity} {row.unit}".strip(), row.needed or "")
            if all(term in " ".join(map(str, values)).casefold() for term in terms):
                self.req_tree.insert("", "end", iid=str(number), values=values)
        if current and self.req_tree.exists(current[0]):
            self.req_tree.selection_set(current[0])
        elif self.item_ids and self.req_tree.get_children():
            self.req_tree.selection_set(self.req_tree.get_children()[0])
            self.request_selected()
        self.selection_status.set(f"{len(self.req_tree.get_children())} 条待办")
        self.render_preview()

    def selected(self) -> Request | None:
        choice = self.req_tree.selection()
        return self.requests.get(int(choice[0])) if choice else None

    def request_selected(self, _event=None):
        row = self.selected()
        if row and getattr(self, "last_row", None) != row.number:
            self.last_row = row.number
            self.part_type.set("" if row.custom is None else ("非标件" if row.custom else "标准件"))
            self.reason.set(f"{row.project} 项目物料请购" if row.project else "")
        self.render_preview()

    def render_preview(self):
        self.preview.delete(*self.preview.get_children())
        row = self.selected()
        self.fill_button.configure(state="disabled")
        if not row:
            return
        part_type = self.part_type.get()
        try:
            fields = build_fields(row, part_type == "非标件", today_local(), self.reason.get())
        except ValueError as exc:
            self.preview.insert("", "end", values=("数据问题", str(exc)))
            return
        for key, value in fields.items():
            if not part_type and key in {"Drawing No.", "Type/Main Spec.", "Std./None Std."}:
                value = ""
            self.preview.insert("", "end", values=(LABELS[key], str(value)))
        if part_type and not self.running:
            self.fill_button.configure(state="normal")

    def copy_field(self):
        selected = self.preview.selection()
        if selected:
            value = self.preview.item(selected[0], "values")[1]
            self.root.clipboard_clear()
            self.root.clipboard_append(value)
            self.status.set("已复制当前字段值。")

    def start(self):
        row = self.selected()
        if not row or not self.part_type.get() or self.running:
            return
        try:
            current = read_system_requests((row.number,)) if self.item_ids else self.read_requests()
            reread = next((r for r in current if r.number == row.number), None)
            if reread != row:
                raise ValueError("选中需求已修改或填写了 OA 号，请刷新并重新选择。")
            fields = build_fields(row, self.part_type.get() == "非标件", today_local(), self.reason.get())
        except Exception as exc:
            self.status.set(str(exc))
            return
        self.running = True
        self.cancel.clear()
        self.fill_button.configure(state="disabled")
        if self.browse_button:
            self.browse_button.configure(state="disabled")
        self.reload_button.configure(state="disabled")
        self.log_button.configure(state="disabled")
        self.status.set(f"{row.trace or f'第 {row.number} 行'}：正在识别企微表单。")
        threading.Thread(target=self.worker, args=(fields,), daemon=True).start()

    def worker(self, fields):
        stage = "连接企业微信"

        def progress(label: str):
            nonlocal stage
            stage = LABELS[label]
            self.pending.put(("progress", stage))

        try:
            result = fill_wecom(fields, self.cancel.is_set, progress)
            self.pending.put(("result", result))
        except FormError as exc:
            self.pending.put(("error", f"{stage}：{exc}"))
        except Exception as exc:
            reason = getattr(exc, "strerror", None) or str(exc) or type(exc).__name__
            action = getattr(exc, "funcname", None)
            self.pending.put(("error", f"{stage}：{f'{action}：' if action else ''}{reason}。OA 未提交。"))

    def consume(self):
        while not self.pending.empty():
            kind, detail = self.pending.get()
            if kind == "progress":
                self.status.set(f"正在处理：{detail}")
                continue
            self.running = False
            if self.browse_button:
                self.browse_button.configure(state="normal")
            self.reload_button.configure(state="normal")
            self.log_button.configure(state="normal")
            self.render_preview()
            if kind == "error":
                self.last_result = [detail, "OA 未提交。"]
                self.status.set(detail)
                continue
            self.last_result = [f"已核对 {len(detail.filled)} 项。OA 未提交。"]
            if detail.manual:
                self.last_result += ["", "待人工处理：", *detail.manual]
                names = "、".join(line.split("：", 1)[0] for line in detail.manual)
                self.status.set(f"未提交。请核对：{names}")
            else:
                self.status.set("已填入草稿，未提交。")
        self.root.after(120, self.consume)

    def show_result(self):
        messagebox.showinfo("填写结果", "\n".join(self.last_result), parent=self.root)

    def close(self):
        self.cancel.set()
        self.root.destroy()


def main():
    parser = argparse.ArgumentParser(description="企业微信采购 OA 草稿助手")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--workbook", type=Path)
    source.add_argument("--demand-items")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--preview-row", type=int, help="只读预览某一待办行，不打开企业微信")
    parser.add_argument("--custom", action="store_true", help="预览非标件字段")
    mode.add_argument("--check-form", action="store_true", help="只读检测企业微信表单，不填入")
    mode.add_argument("--smoke-ui", action="store_true", help=argparse.SUPPRESS)
    mode.add_argument("--fill-oa", action="store_true", help="将选中的一条系统需求直接填入企业微信")
    args = parser.parse_args()
    item_ids = ()
    if args.demand_items is not None:
        try:
            item_ids = tuple(dict.fromkeys(int(value) for value in args.demand_items.split(",")))
            if not 1 <= len(item_ids) <= 200 or any(value <= 0 for value in item_ids):
                raise ValueError
        except ValueError:
            parser.error("请在主系统勾选有效的需求明细。")

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except (AttributeError, OSError):
        pass
    if args.fill_oa:
        if len(item_ids) != 1:
            parser.error("直接填单必须指定一条已保存的系统需求。")
        fill_selected_oa(item_ids)
        return
    if args.preview_row is not None:
        rows = read_system_requests(item_ids) if item_ids else read_pending(args.workbook or SOURCE)
        row = next((r for r in rows if r.number == args.preview_row), None)
        if row is None:
            parser.error(f"第 {args.preview_row} 行不在待办中。")
        print(json.dumps({"row": row.number,
                          "fields": build_fields(row, args.custom or bool(row.custom), today_local())},
                         ensure_ascii=False, indent=2, default=str))
        return
    if args.check_form:
        form = WeComForm()
        from wecom_form import REVIEW_FIELDS

        for name in sorted(REVIEW_FIELDS):
            form.field(name)
            print(name, "OK")
        if (panel := form.calendar_panel()) is not None:
            print("Calendar:", panel[0], panel[1])
        return
    if not item_ids and not args.workbook and not args.smoke_ui:
        webbrowser.open(SYSTEM_ORIGIN + "/material-requisition")
        return
    root = tk.Tk()
    Helper(root, args.workbook or (None if item_ids else SOURCE), item_ids)
    if args.smoke_ui:
        root.after(500, root.destroy)
    root.mainloop()


if __name__ == "__main__":
    main()
