# TrainPilot Web

一个轻量的聊天前端，界面参考 ChatGPT 的侧栏和对话布局，使用原生 JavaScript 与 Vite。

## 启动

需要 Node.js 20.19+ 和已配置的 TrainPilot 后端。在项目根目录打开两个终端。

在第一个终端进入后端目录，激活项目的 Python 环境并启动服务。

~~~powershell
cd backend
python -m app.main web
~~~

在第二个终端启动前端。

~~~powershell
cd frontend
npm install
npm run dev
~~~

打开 http://127.0.0.1:5173/ 。首次使用时点击「立即注册」，填写用户名（可用邮箱）和两次相同的密码（12 至 256 个字符）。注册成功后，登录表单会保留用户名，重新输入密码即可登录。

刷新页面时，前端通过 `GET /auth/v1/me` 验证后端登录 Cookie。点击侧栏底部的「退出登录」会注销当前登录会话。

开发服务器和本地预览将 `/auth` 和 `/conversations` 转发到 http://127.0.0.1:8000 。部署静态构建时也要为这两个路径配置同源反向代理。现有聊天、附件和审批接口尚未按账号隔离，项目分组与定时任务仍由浏览器本地保存。请仅在本机使用。

## 当前页面功能

- 创建新会话、列出现有会话、读取会话历史。
- 发送消息并通过 SSE 等待 Agent 最终回复。
- 搜索会话、切换会话、移动端侧栏。
- 支持 Enter 发送、Shift+Enter 换行。

后端目前推送最终回复事件，不推送逐 token 内容。
