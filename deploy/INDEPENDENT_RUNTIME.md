# 平台独立运行说明

主系统和分享页由 Windows 任务计划程序分别管理，不需要打开 Codex、终端或浏览器才能运行。

| 任务 | 用途 |
| --- | --- |
| DemoErpMain | 主系统，127.0.0.1:8765 |
| DemoErpShare | 分享页，0.0.0.0:8766 |
| DemoErpWatchdog | 每分钟检查两个页面，异常时请求 Windows 启动或恢复对应服务 |

登录当前 Windows 用户后自动启动。锁屏不影响运行；注销、关机、睡眠会停止或暂停服务。重启后需要登录运行用户，无需打开 Codex。保留当前用户交互环境是为了继续使用金蝶桌面自动化及当前用户的文件权限。

本部署不属于 Windows 系统服务，不承诺在无人登录的情况下可用。若需要此能力，应把网页后台与金蝶桌面操作进一步分开部署，另行配置服务账号及文件访问权限。

## 运维

项目目录：`C:\erp-demo\erp-material-platform`。

```powershell
# 安装或重新注册当前用户的独立任务
powershell -NoProfile -ExecutionPolicy Bypass -File .\deploy\install_platform_watchdog.ps1

# 按需检查和恢复。实际进程由 Windows 启动，不挂在当前终端下面。
powershell -NoProfile -ExecutionPolicy Bypass -File .\start_platform_services.ps1

Get-ScheduledTask -TaskName DemoErpMain,DemoErpShare,DemoErpWatchdog
```

服务无命令窗口；日志为 `logs/platform-service-8765.log`、`logs/platform-service-8766.log`。恢复过程查看 `logs/platform-startup.log`、`logs/platform-watchdog.log`、`logs/platform-recovery.log`。原有业务数据、金蝶自动化操作及文件位置保持原有配置。

两个服务分别启动，不再因主系统超过 20 秒启动而跳过分享页。恢复脚本最多等待 120 秒；守护进程的子命令最多等待 150 秒；守护计划任务最多运行 3 分钟，不会无限阻挡后续检查。运行中的服务有 180 秒启动保护期，以免慢启动被反复终止。每分钟检查不代表故障后立即恢复，还需应用启动时间。

任务重注册前自动备份旧 XML 到 `deploy/backups/runtime-tasks-*`。本次修改前的脚本、任务定义和进程快照位于 `deploy/backups/runtime-tasks-<timestamp>`，其中 `rollback.ps1` 可恢复原启动方式，不恢复或清空业务数据库。
