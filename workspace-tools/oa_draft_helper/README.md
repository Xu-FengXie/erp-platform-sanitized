# 采购 OA 填单助手

在运行主系统的本机使用主系统的「物料需求请购」，不需要 Codex 或企微 API。桌面快捷方式也可打开该页面。

1. 确认企业微信已登录。在主系统勾选已保存的需求，点击「OA提单」。系统直接打开企微采购审批并填写，不再弹出助手窗口，不读取历史业务表。
2. 同一需求单选多项时只填选中明细中的首项；不同需求单请分开提单。标准件或非标件使用需求中的「定制」设置。申请说明默认是「项目名 + 项目物料请购」，备注为空时填 `/`。
3. 填单时不要切换窗口；按 F8 或切离企微可停止。若企微当前表单已经有业务内容，系统会停止，不覆盖已有草稿。
4. 核对企微内容；识别不到的下拉值或读取失败会显示在主系统顶部。抄送人、邮件附件、提交和 OA 流程号回填均由用户处理，不触发金蝶 PR。

## 安装与检查

在本目录执行：

```powershell
uv venv --python 3.12 .venv
uv pip install --python .venv/Scripts/python.exe -r requirements.txt
.venv/Scripts/python.exe -m unittest discover -v
.venv/Scripts/python.exe oa_helper.py --preview-row 47
.venv/Scripts/python.exe oa_helper.py --check-form
```

最后两个命令为只读检查：第 47 行仅在还处于待办时能预览；检测表单需事先打开企微新申请。工作台入口使用 Windows 本机简体中文文字识别，模板及字段使用辅助功能控件定位；客户端改版导致控件识别失败时，可手动打开模板再点填入。
