# 源码交付说明

本仓库为物料综合管理平台的源码快照，涵盖物料编码、请购与需求审批、采购进度同步、BOM 管理、图纸管理、生产工单、领料/调仓及设备标签模块。

## 交付范围声明

- **不包含生产数据**：真实数据库、工程图纸文件、客户/供应商资料、业务 Excel/Word 模板、导出产物、日志、密码、API Key、隧道配置及第三方字体均未纳入本仓库。
- **配置与示例替换**：提交对象已使用通用身份重建。交付以复审通过的文件清单为准。

## 本地运行与测试

依赖见 `requirements.txt`，建议在独立 Python 3.12 虚拟环境中运行；首次启动前请先根据本地环境配置数据源与外部集成参数。

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m unittest discover -s tests -p test_database_configuration.py -q
.venv\Scripts\python.exe platform_service.py --port 8765
```
