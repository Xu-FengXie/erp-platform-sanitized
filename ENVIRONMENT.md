# 物料编码管理系统环境说明

## 系统工具

- Python: 3.12.10
  - 路径: `C:\Users\demo\AppData\Local\Programs\Python\Python312\python.exe`
- Node.js: v24.18.0
  - 路径: `C:\Program Files\nodejs\node.exe`
- npm: 11.16.0
  - 路径: `C:\Program Files\nodejs\npm.cmd`
- Git: 2.55.0.windows.1
  - 路径: `C:\Program Files\Git\cmd\git.exe`

以上工具已写入系统 PATH。当前已打开的终端可能需要重开后才能直接识别 `python`、`node`、`npm`、`git` 命令。

## 项目独立环境

- 项目目录: `C:\erp-demo\erp-material-platform`
- Python 虚拟环境: `C:\erp-demo\erp-material-platform\.venv`
- 依赖清单: `C:\erp-demo\erp-material-platform\requirements.txt`

启动虚拟环境：

```powershell
C:\erp-demo\erp-material-platform\.venv\Scripts\activate
```

验证环境：

```powershell
python -m pip check
python -c "import fastapi, uvicorn, sqlalchemy, openpyxl; print('ok')"
```

## 已安装后端组件

- FastAPI
- Uvicorn
- SQLAlchemy
- Pydantic Settings
- Alembic
- OpenPyXL
- Jinja2
- HTTPX
- Python Multipart

## 数据库能力

第一版系统建议使用 SQLite，无需额外安装数据库服务。

已完成 SQLite 写入和读取验证，测试库位置：

```text
C:\erp-demo\erp-material-platform\data\environment_check.db
```

## 原表格状态

本次环境检测与安装没有修改原来的 WPS/Excel 文件。原文件仍位于：

```text
C:\erp-demo\outputs\material_rule_report\material_coding_rules_maintenance_fast.xlsm
```
