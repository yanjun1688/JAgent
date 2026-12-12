# JAgent Admin（shadcn-admin 基座）

这是新的 JAgent 前台，基于 [`satnaing/shadcn-admin`](https://github.com/satnaing/shadcn-admin) v2.2.1（MIT）。

## 运行

```bash
npm install
npm run dev
```

- 开发地址：`http://127.0.0.1:5273`
- API 代理：`/api`、`/chat`、`/runs`、`/healthz`、`/requests`、`/sessions`、`/capabilities` → `http://127.0.0.1:8021`
- 生产构建：`npm run build`，后端直接读取 `ui-admin/dist`（不需要复制）

## 路由

使用 **hash 路由**（`/#/runs/...`），因为当前后端只做静态文件服务，没有 SPA 深链回退；这样刷新/直达不需要改后端。

## 页面

- 总览：运行/完成率/待处理/标准数 + 最近运行 + 状态分布 + 当前环境
- 任务：会话列表 → 任务详情（历史消息 + 追问 + 审批）
- 新建任务：选环境 → 目标 → `/chat` → 澄清/审批 → 跳运行
- 运行：列表 + 详情（结论 / 证据 / 过程 / 标准 / 导出）
- 资产：标准库、被测环境、知识档案
- 系统：技能、日志（SSE）、设置（外观/关于）

## 已知环境问题（Windows + npm）

本机 npm 从镜像下载大体积原生可选包时可能截断，表现为：

```text
Cannot find native binding
... is not a valid Win32 application
Cannot find module '../lightningcss.win32-x64-msvc.node'
```

需要确保这三个包是完整文件（不是被截断的版本）：

- `node_modules/@rolldown/binding-win32-x64-msvc/rolldown-binding.win32-x64-msvc.node`
- `node_modules/lightningcss-win32-x64-msvc/lightningcss.win32-x64-msvc.node`
- `node_modules/@tailwindcss/oxide-win32-x64-msvc/tailwindcss-oxide.win32-x64-msvc.node`

若安装后 Vite 报错，直接从对应 npm 包 tarball 解压并覆盖 `.node` 文件即可。

## 约定

- 后端投影是唯一真相；前端不解析事件。
- 单用户本地工作区：没有登录/用户/权限页。
- 运行过程用「步骤表 + 事件时间线」渲染，旧的五相环/拓扑动画不在这里。
- 环境凭据永远只显示掩码；编辑时需要重新填写。
