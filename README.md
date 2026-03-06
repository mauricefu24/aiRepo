# Maurice个人项目管理

一个使用 Python、Flask 和 SQLite 构建的 Maurice 个人项目管理网站。

## 当前能力

- 用户注册、登录和独立数据
- 项目管理：项目代号、负责人、分类、截止日期
- 任务管理：类型、状态、优先级、负责人、报告人、阶段、工作量点数
- 任务列表：按项目、状态、负责人、关键词筛选
- 看板：按状态分栏推进任务
- 任务详情：子任务、评论、进度条
- 报表：状态、类型、优先级、阶段、吞吐统计

## 运行方式

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python3 -c "from app import app; app.run(debug=True, port=5001)"
```

访问 `http://127.0.0.1:5001`

## 主要页面

- `/overview` 总览
- `/projects` 项目管理
- `/issues` 任务列表
- `/board` 状态看板
- `/issues/new` 新建任务
- `/reports` 报表中心
