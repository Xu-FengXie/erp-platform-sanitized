# PMC 采购进度只读接入

采购端继续管理采购数据。PMC 只读取进展、承诺交期、交付预警、PO 单号、合同编号和供应商，不更新采购系统，也不覆盖 PMC 的金蝶 PO 核对、需求数量或手工备注。采购端已有的记录以及账户配置均保留。

## 采购管理员部署

1. 备份在用的 `standalone-server.ps1` 和 `config/demo-server.json`。本补丁针对已安装 PMC 交接模块的 V1.3 服务。在 `DemoImport.psm1` 同目录部署 [PmcProgress.ps1](PmcProgress.ps1)。
2. 在 `standalone-server.ps1` 原有 `Import-Module (Join-Path $root 'DemoImport.psm1') -Force` 后增加：

   ```powershell
   . (Join-Path $root 'PmcProgress.ps1')
   ```

3. 在 `Handle-ApiRequest` 函数的 `param(...)` 后、其他路由前增加：

   ```powershell
   if (Invoke-PmcProgressApi $Request $Stream $Path $serverConfig $stateFile) { return }
   ```

4. 使用公司认可的密码管理工具生成单独的高强度 ASCII 密钥（32–256 字符，无空格）。只把它的 UTF-8 SHA-256 小写十六进制摘要写入原 `config/demo-server.json` 的 `demoProgressKeySha256`，并配置 `"pmcProgressEnabled": true`。不要覆盖其他设置，不复用现有导入或管理员密钥。按采购端自身流程重启服务。
5. 新接口为 `GET /api/integrations/demo/progress`，请求头 `X-Demo-Progress-Key`。只返回用于匹配和同步的字段。无正确密钥返回 401；禁用时返回 503；非 GET 不处理。请将网络访问限制在 PMC 和授权内网，支持可信 HTTPS，已有固定内网地址也可按现有部署使用。

## PMC 启用及核验

由实际启动主系统的同一个 Windows 用户，在本机执行 [Set-PmcProgressKey.ps1](Set-PmcProgressKey.ps1)，在安全提示框中输入专用密钥。密钥使用 Windows 当前用户 DPAPI 加密，不要在聊天或命令参数里发送。默认读取地址是已配置的采购内网服务器；使用其他可信 HTTPS 地址时设置主系统服务环境变量 `PMC_PROCUREMENT_PROGRESS_URL` 为完整接口地址。

一分钟内检查主系统 [物料需求请购](http://127.0.0.1:8765/material-requisition) 的最后同步时间和匹配条数。PMC 后台每 60 秒读取一次，打开的页面每 20 秒检查是否有新数据；单元格编辑期间不强制重画表格。新导入明细按采购回执 UID 校验，历史已匹配明细仅按两端均唯一的 PR＋物料编码更新。丢失、重复或无法核对的记录保留上次数据。

## 回滚

采购侧将 `pmcProgressEnabled` 设为 `false` 后重启即可关闭读取；彻底撤销时恢复备份的服务器代码。PMC 侧执行设置脚本的 `-Remove` 关闭自动读取，已缓存数据保留。不需要恢复旧业务库或重新导入需求单。
