# 后台刷新保持当前页面

原因：setView仅修改内存view，刷新初始化为inbox；启动逻辑只识别setup和任务ID。

修复：侧栏导航同步URL hash（inbox/settings/knowledge）；初始化和hashchange统一恢复路由。保留setup及任务UUID直达链接，不覆盖任务hash；无效路径回退回复审核。无需存储个人数据。

隔离浏览器验证：三个页面刷新、前进后退、setup、任务详情刷新、从任务切到知识库、无效路由均通过；无页面错误，无POST请求。JS语法与git diff --check通过。
