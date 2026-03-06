from __future__ import annotations

import sqlite3
from functools import wraps
from pathlib import Path

from flask import (
    Flask,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash


BASE_DIR = Path(__file__).resolve().parent
DATABASE = BASE_DIR / "projects.db"

ISSUE_TYPE_OPTIONS = ("史诗", "任务", "故事", "缺陷")
STATUS_OPTIONS = ("待办", "进行中", "评审中", "已完成")
PRIORITY_OPTIONS = ("P0", "P1", "P2", "P3")
DEFAULT_CATEGORY_COLOR = "#0f766e"

app = Flask(__name__)
app.config["SECRET_KEY"] = "dev-secret-key"


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        g.db = sqlite3.connect(DATABASE)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(_: object | None) -> None:
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db() -> None:
    db = get_db()
    project_columns = {
        row["name"]
        for row in db.execute("PRAGMA table_info(projects)").fetchall()
    }
    if project_columns and {"code", "owner_name"} - project_columns:
        db.executescript(
            """
            DROP TABLE IF EXISTS comments;
            DROP TABLE IF EXISTS subtasks;
            DROP TABLE IF EXISTS issues;
            DROP TABLE IF EXISTS tasks;
            DROP TABLE IF EXISTS projects;
            """
        )

    db.executescript(
        """
        PRAGMA foreign_keys = ON;

        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS categories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            color TEXT NOT NULL DEFAULT '#0f766e',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, name),
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS projects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            category_id INTEGER,
            name TEXT NOT NULL,
            code TEXT NOT NULL,
            description TEXT NOT NULL,
            owner_name TEXT NOT NULL,
            due_date TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, code),
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY (category_id) REFERENCES categories(id) ON DELETE SET NULL
        );

        CREATE TABLE IF NOT EXISTS issues (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id INTEGER NOT NULL,
            issue_key TEXT NOT NULL UNIQUE,
            title TEXT NOT NULL,
            description TEXT NOT NULL,
            issue_type TEXT NOT NULL DEFAULT '任务',
            status TEXT NOT NULL DEFAULT '待办',
            priority TEXT NOT NULL DEFAULT 'P2',
            assignee_name TEXT NOT NULL,
            reporter_name TEXT NOT NULL,
            sprint_name TEXT,
            story_points INTEGER NOT NULL DEFAULT 0,
            due_date TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS subtasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            issue_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            is_done INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (issue_id) REFERENCES issues(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS comments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            issue_id INTEGER NOT NULL,
            author_name TEXT NOT NULL,
            body TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (issue_id) REFERENCES issues(id) ON DELETE CASCADE
        );
        """
    )
    db.commit()


@app.before_request
def setup() -> None:
    init_db()
    g.user = None
    user_id = session.get("user_id")
    if user_id is not None:
        g.user = get_db().execute(
            "SELECT id, username FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()


@app.context_processor
def inject_globals():
    return {
        "issue_type_options": ISSUE_TYPE_OPTIONS,
        "status_options": STATUS_OPTIONS,
        "priority_options": PRIORITY_OPTIONS,
    }


def login_required(view):
    @wraps(view)
    def wrapped_view(**kwargs):
        if g.user is None:
            flash("请先登录。")
            return redirect(url_for("login"))
        return view(**kwargs)

    return wrapped_view


def ensure_default_categories(user_id: int) -> None:
    db = get_db()
    count = db.execute(
        "SELECT COUNT(*) FROM categories WHERE user_id = ?",
        (user_id,),
    ).fetchone()[0]
    if count:
        return
    defaults = [
        ("产品研发", "#0f766e"),
        ("增长运营", "#1d4ed8"),
        ("内部工具", "#b45309"),
    ]
    db.executemany(
        "INSERT INTO categories (user_id, name, color) VALUES (?, ?, ?)",
        [(user_id, name, color) for name, color in defaults],
    )
    db.commit()


def get_categories(user_id: int):
    return get_db().execute(
        "SELECT * FROM categories WHERE user_id = ? ORDER BY created_at ASC",
        (user_id,),
    ).fetchall()


def get_projects(user_id: int):
    return get_db().execute(
        """
        SELECT projects.*,
               categories.name AS category_name,
               categories.color AS category_color,
               COUNT(issues.id) AS issue_count
        FROM projects
        LEFT JOIN categories ON categories.id = projects.category_id
        LEFT JOIN issues ON issues.project_id = projects.id
        WHERE projects.user_id = ?
        GROUP BY projects.id
        ORDER BY projects.created_at DESC
        """,
        (user_id,),
    ).fetchall()


def get_project(project_id: int, user_id: int):
    return get_db().execute(
        """
        SELECT projects.*, categories.name AS category_name, categories.color AS category_color
        FROM projects
        LEFT JOIN categories ON categories.id = projects.category_id
        WHERE projects.id = ? AND projects.user_id = ?
        """,
        (project_id, user_id),
    ).fetchone()


def get_issue(issue_id: int, user_id: int):
    return get_db().execute(
        """
        SELECT issues.*,
               projects.name AS project_name,
               projects.code AS project_code,
               projects.id AS project_id,
               categories.name AS category_name,
               categories.color AS category_color
        FROM issues
        JOIN projects ON projects.id = issues.project_id
        LEFT JOIN categories ON categories.id = projects.category_id
        WHERE issues.id = ? AND projects.user_id = ?
        """,
        (issue_id, user_id),
    ).fetchone()


def parse_project_form():
    name = request.form.get("name", "").strip()
    code = request.form.get("code", "").strip().upper()
    description = request.form.get("description", "").strip()
    owner_name = request.form.get("owner_name", "").strip()
    due_date = request.form.get("due_date", "").strip() or None
    category_id = request.form.get("category_id", "").strip() or None
    return name, code, description, owner_name, due_date, category_id


def parse_issue_form():
    project_id = request.form.get("project_id", "").strip()
    title = request.form.get("title", "").strip()
    description = request.form.get("description", "").strip()
    issue_type = request.form.get("issue_type", "任务").strip()
    status = request.form.get("status", "待办").strip()
    priority = request.form.get("priority", "P2").strip()
    assignee_name = request.form.get("assignee_name", "").strip()
    reporter_name = request.form.get("reporter_name", "").strip()
    sprint_name = request.form.get("sprint_name", "").strip() or None
    story_points = request.form.get("story_points", "0").strip()
    due_date = request.form.get("due_date", "").strip() or None
    return (
        project_id,
        title,
        description,
        issue_type,
        status,
        priority,
        assignee_name,
        reporter_name,
        sprint_name,
        story_points,
        due_date,
    )


def next_issue_key(project_code: str) -> str:
    db = get_db()
    last_key_row = db.execute(
        """
        SELECT issue_key
        FROM issues
        WHERE issue_key LIKE ?
        ORDER BY id DESC
        LIMIT 1
        """,
        (f"{project_code}-%",),
    ).fetchone()
    if last_key_row is None:
        return f"{project_code}-1"
    last_number = int(last_key_row["issue_key"].split("-")[-1])
    return f"{project_code}-{last_number + 1}"


@app.get("/")
def root():
    if g.user:
        return redirect(url_for("overview"))
    return redirect(url_for("login"))


@app.route("/register", methods=("GET", "POST"))
def register():
    if g.user:
        return redirect(url_for("overview"))

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        if not username or not password:
            flash("用户名和密码不能为空。")
        elif password != confirm_password:
            flash("两次输入的密码不一致。")
        else:
            db = get_db()
            try:
                cursor = db.execute(
                    "INSERT INTO users (username, password_hash) VALUES (?, ?)",
                    (username, generate_password_hash(password)),
                )
                db.commit()
            except sqlite3.IntegrityError:
                flash("用户名已存在。")
            else:
                ensure_default_categories(cursor.lastrowid)
                flash("注册成功，请登录。")
                return redirect(url_for("login"))

    return render_template("auth.html", mode="register")


@app.route("/login", methods=("GET", "POST"))
def login():
    if g.user:
        return redirect(url_for("overview"))

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user = get_db().execute(
            "SELECT * FROM users WHERE username = ?",
            (username,),
        ).fetchone()

        if user is None or not check_password_hash(user["password_hash"], password):
            flash("用户名或密码错误。")
        else:
            session.clear()
            session["user_id"] = user["id"]
            ensure_default_categories(user["id"])
            flash("登录成功。")
            return redirect(url_for("overview"))

    return render_template("auth.html", mode="login")


@app.post("/logout")
@login_required
def logout():
    session.clear()
    flash("你已退出登录。")
    return redirect(url_for("login"))


@app.get("/overview")
@login_required
def overview():
    db = get_db()
    ensure_default_categories(g.user["id"])
    projects = get_projects(g.user["id"])
    categories = get_categories(g.user["id"])

    issue_stats = db.execute(
        """
        SELECT
            COUNT(*) AS total_issues,
            SUM(CASE WHEN status = '待办' THEN 1 ELSE 0 END) AS todo_count,
            SUM(CASE WHEN status = '进行中' THEN 1 ELSE 0 END) AS progress_count,
            SUM(CASE WHEN status = '评审中' THEN 1 ELSE 0 END) AS review_count,
            SUM(CASE WHEN status = '已完成' THEN 1 ELSE 0 END) AS done_count
        FROM issues
        JOIN projects ON projects.id = issues.project_id
        WHERE projects.user_id = ?
        """,
        (g.user["id"],),
    ).fetchone()
    project_stats = db.execute(
        """
        SELECT COUNT(*) AS total_projects
        FROM projects
        WHERE user_id = ?
        """,
        (g.user["id"],),
    ).fetchone()
    assignee_stats = db.execute(
        """
        SELECT assignee_name, COUNT(*) AS issue_count
        FROM issues
        JOIN projects ON projects.id = issues.project_id
        WHERE projects.user_id = ?
        GROUP BY assignee_name
        ORDER BY issue_count DESC, assignee_name ASC
        LIMIT 6
        """,
        (g.user["id"],),
    ).fetchall()
    type_stats = db.execute(
        """
        SELECT issue_type, COUNT(*) AS issue_count
        FROM issues
        JOIN projects ON projects.id = issues.project_id
        WHERE projects.user_id = ?
        GROUP BY issue_type
        ORDER BY issue_count DESC
        """,
        (g.user["id"],),
    ).fetchall()
    recent_issues = db.execute(
        """
        SELECT issues.*, projects.name AS project_name, projects.code AS project_code
        FROM issues
        JOIN projects ON projects.id = issues.project_id
        WHERE projects.user_id = ?
        ORDER BY issues.updated_at DESC, issues.created_at DESC
        LIMIT 8
        """,
        (g.user["id"],),
    ).fetchall()

    stats = {
        "total_projects": project_stats["total_projects"] or 0,
        "total_issues": issue_stats["total_issues"] or 0,
        "progress_count": issue_stats["progress_count"] or 0,
        "done_count": issue_stats["done_count"] or 0,
    }
    chart_data = {
        "status": {
            "labels": list(STATUS_OPTIONS),
            "values": [
                issue_stats["todo_count"] or 0,
                issue_stats["progress_count"] or 0,
                issue_stats["review_count"] or 0,
                issue_stats["done_count"] or 0,
            ],
        },
        "types": {
            "labels": [row["issue_type"] for row in type_stats],
            "values": [row["issue_count"] for row in type_stats],
        },
        "assignees": {
            "labels": [row["assignee_name"] for row in assignee_stats],
            "values": [row["issue_count"] for row in assignee_stats],
        },
    }

    return render_template(
        "overview.html",
        stats=stats,
        chart_data=chart_data,
        projects=projects,
        categories=categories,
        recent_issues=recent_issues,
    )


@app.get("/projects")
@login_required
def project_list():
    ensure_default_categories(g.user["id"])
    return render_template(
        "projects.html",
        projects=get_projects(g.user["id"]),
        categories=get_categories(g.user["id"]),
    )


@app.post("/projects")
@login_required
def create_project():
    name, code, description, owner_name, due_date, category_id = parse_project_form()
    if not all([name, code, description, owner_name]):
        flash("项目名称、代号、负责人和描述不能为空。")
        return redirect(url_for("project_list"))

    try:
        get_db().execute(
            """
            INSERT INTO projects (user_id, category_id, name, code, description, owner_name, due_date)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (g.user["id"], category_id, name, code, description, owner_name, due_date),
        )
        get_db().commit()
        flash("项目已创建。")
    except sqlite3.IntegrityError:
        flash("项目代号已存在，请更换。")
    return redirect(url_for("project_list"))


@app.post("/categories")
@login_required
def create_category():
    name = request.form.get("name", "").strip()
    color = request.form.get("color", "").strip() or DEFAULT_CATEGORY_COLOR
    if not name:
        flash("分类名称不能为空。")
        return redirect(url_for("project_list"))
    try:
        get_db().execute(
            "INSERT INTO categories (user_id, name, color) VALUES (?, ?, ?)",
            (g.user["id"], name, color),
        )
        get_db().commit()
        flash("分类已创建。")
    except sqlite3.IntegrityError:
        flash("该分类已存在。")
    return redirect(url_for("project_list"))


@app.get("/issues")
@login_required
def backlog():
    project_filter = request.args.get("project_id", "").strip()
    status_filter = request.args.get("status", "").strip()
    assignee_filter = request.args.get("assignee", "").strip()
    search_query = request.args.get("q", "").strip()

    where_clauses = ["projects.user_id = ?"]
    params: list[object] = [g.user["id"]]
    if project_filter:
        where_clauses.append("issues.project_id = ?")
        params.append(project_filter)
    if status_filter:
        where_clauses.append("issues.status = ?")
        params.append(status_filter)
    if assignee_filter:
        where_clauses.append("issues.assignee_name = ?")
        params.append(assignee_filter)
    if search_query:
        where_clauses.append("(issues.title LIKE ? OR issues.issue_key LIKE ?)")
        params.extend([f"%{search_query}%", f"%{search_query}%"])

    issues = get_db().execute(
        f"""
        SELECT issues.*, projects.name AS project_name, projects.code AS project_code
        FROM issues
        JOIN projects ON projects.id = issues.project_id
        WHERE {' AND '.join(where_clauses)}
        ORDER BY
            CASE issues.priority
                WHEN 'P0' THEN 0
                WHEN 'P1' THEN 1
                WHEN 'P2' THEN 2
                ELSE 3
            END,
            issues.updated_at DESC
        """,
        params,
    ).fetchall()

    assignees = get_db().execute(
        """
        SELECT DISTINCT issues.assignee_name
        FROM issues
        JOIN projects ON projects.id = issues.project_id
        WHERE projects.user_id = ?
        ORDER BY issues.assignee_name ASC
        """,
        (g.user["id"],),
    ).fetchall()

    return render_template(
        "backlog.html",
        issues=issues,
        projects=get_projects(g.user["id"]),
        assignees=assignees,
        current_project=project_filter,
        current_status=status_filter,
        current_assignee=assignee_filter,
        current_query=search_query,
    )


@app.get("/board")
@login_required
def board():
    project_filter = request.args.get("project_id", "").strip()
    where_clauses = ["projects.user_id = ?"]
    params: list[object] = [g.user["id"]]
    if project_filter:
        where_clauses.append("issues.project_id = ?")
        params.append(project_filter)

    issues = get_db().execute(
        f"""
        SELECT issues.*, projects.name AS project_name, projects.code AS project_code
        FROM issues
        JOIN projects ON projects.id = issues.project_id
        WHERE {' AND '.join(where_clauses)}
        ORDER BY issues.updated_at DESC
        """,
        params,
    ).fetchall()

    lanes = {status: [] for status in STATUS_OPTIONS}
    for issue in issues:
        lanes[issue["status"]].append(issue)

    return render_template(
        "board.html",
        lanes=lanes,
        projects=get_projects(g.user["id"]),
        current_project=project_filter,
    )


@app.get("/issues/new")
@login_required
def new_issue():
    projects = get_projects(g.user["id"])
    if not projects:
        flash("请先创建项目，再创建任务。")
        return redirect(url_for("project_list"))
    return render_template("issue_form.html", projects=projects, issue=None)


@app.post("/issues")
@login_required
def create_issue():
    (
        project_id,
        title,
        description,
        issue_type,
        status,
        priority,
        assignee_name,
        reporter_name,
        sprint_name,
        story_points,
        due_date,
    ) = parse_issue_form()

    if not all([project_id, title, description, assignee_name, reporter_name]):
        flash("项目、标题、描述、负责人和报告人不能为空。")
        return redirect(url_for("new_issue"))

    project = get_project(int(project_id), g.user["id"])
    if project is None:
        flash("项目不存在。")
        return redirect(url_for("backlog"))

    issue_key = next_issue_key(project["code"])
    try:
        story_points_value = max(int(story_points or 0), 0)
    except ValueError:
        flash("故事点必须是数字。")
        return redirect(url_for("new_issue"))

    get_db().execute(
        """
        INSERT INTO issues (
            project_id, issue_key, title, description, issue_type, status, priority,
            assignee_name, reporter_name, sprint_name, story_points, due_date
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            project_id,
            issue_key,
            title,
            description,
            issue_type,
            status,
            priority,
            assignee_name,
            reporter_name,
            sprint_name,
            story_points_value,
            due_date,
        ),
    )
    get_db().commit()
    flash(f"任务 {issue_key} 已创建。")
    return redirect(url_for("backlog"))


@app.get("/issues/<int:issue_id>")
@login_required
def issue_detail(issue_id: int):
    issue = get_issue(issue_id, g.user["id"])
    if issue is None:
        flash("任务不存在。")
        return redirect(url_for("backlog"))

    subtasks = get_db().execute(
        "SELECT * FROM subtasks WHERE issue_id = ? ORDER BY created_at ASC",
        (issue_id,),
    ).fetchall()
    comments = get_db().execute(
        "SELECT * FROM comments WHERE issue_id = ? ORDER BY created_at DESC",
        (issue_id,),
    ).fetchall()
    done_subtasks = sum(item["is_done"] for item in subtasks)
    progress = int(done_subtasks * 100 / len(subtasks)) if subtasks else 0
    return render_template(
        "issue_detail.html",
        issue=issue,
        subtasks=subtasks,
        comments=comments,
        progress=progress,
    )


@app.get("/issues/<int:issue_id>/edit")
@login_required
def edit_issue(issue_id: int):
    issue = get_issue(issue_id, g.user["id"])
    if issue is None:
        flash("任务不存在。")
        return redirect(url_for("backlog"))
    return render_template(
        "issue_form.html",
        issue=issue,
        projects=get_projects(g.user["id"]),
    )


@app.post("/issues/<int:issue_id>/edit")
@login_required
def update_issue(issue_id: int):
    issue = get_issue(issue_id, g.user["id"])
    if issue is None:
        flash("任务不存在。")
        return redirect(url_for("backlog"))

    (
        project_id,
        title,
        description,
        issue_type,
        status,
        priority,
        assignee_name,
        reporter_name,
        sprint_name,
        story_points,
        due_date,
    ) = parse_issue_form()
    if not all([project_id, title, description, assignee_name, reporter_name]):
        flash("项目、标题、描述、负责人和报告人不能为空。")
        return redirect(url_for("edit_issue", issue_id=issue_id))
    try:
        story_points_value = max(int(story_points or 0), 0)
    except ValueError:
        flash("故事点必须是数字。")
        return redirect(url_for("edit_issue", issue_id=issue_id))

    project = get_project(int(project_id), g.user["id"])
    if project is None:
        flash("项目不存在。")
        return redirect(url_for("backlog"))

    get_db().execute(
        """
        UPDATE issues
        SET project_id = ?, title = ?, description = ?, issue_type = ?, status = ?, priority = ?,
            assignee_name = ?, reporter_name = ?, sprint_name = ?, story_points = ?, due_date = ?,
            updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """,
        (
            project_id,
            title,
            description,
            issue_type,
            status,
            priority,
            assignee_name,
            reporter_name,
            sprint_name,
            story_points_value,
            due_date,
            issue_id,
        ),
    )
    get_db().commit()
    flash("任务已更新。")
    return redirect(url_for("issue_detail", issue_id=issue_id))


@app.post("/issues/<int:issue_id>/move")
@login_required
def move_issue(issue_id: int):
    issue = get_issue(issue_id, g.user["id"])
    if issue is None:
        flash("任务不存在。")
        return redirect(url_for("board"))
    status = request.form.get("status", "").strip()
    if status not in STATUS_OPTIONS:
        flash("非法状态。")
        return redirect(url_for("board"))
    get_db().execute(
        "UPDATE issues SET status = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
        (status, issue_id),
    )
    get_db().commit()
    flash(f"{issue['issue_key']} 已移动到 {status}。")
    return redirect(url_for("board", project_id=request.args.get("project_id", "")))


@app.post("/issues/<int:issue_id>/delete")
@login_required
def delete_issue(issue_id: int):
    issue = get_issue(issue_id, g.user["id"])
    if issue is None:
        flash("任务不存在。")
        return redirect(url_for("backlog"))
    get_db().execute("DELETE FROM issues WHERE id = ?", (issue_id,))
    get_db().commit()
    flash(f"{issue['issue_key']} 已删除。")
    return redirect(url_for("backlog"))


@app.post("/issues/<int:issue_id>/subtasks")
@login_required
def create_subtask(issue_id: int):
    issue = get_issue(issue_id, g.user["id"])
    if issue is None:
        flash("任务不存在。")
        return redirect(url_for("backlog"))
    title = request.form.get("title", "").strip()
    if not title:
        flash("子任务内容不能为空。")
        return redirect(url_for("issue_detail", issue_id=issue_id))
    get_db().execute(
        "INSERT INTO subtasks (issue_id, title) VALUES (?, ?)",
        (issue_id, title),
    )
    get_db().commit()
    flash("子任务已添加。")
    return redirect(url_for("issue_detail", issue_id=issue_id))


@app.post("/subtasks/<int:subtask_id>/toggle")
@login_required
def toggle_subtask(subtask_id: int):
    subtask = get_db().execute(
        """
        SELECT subtasks.*, issues.id AS issue_id, projects.user_id AS user_id
        FROM subtasks
        JOIN issues ON issues.id = subtasks.issue_id
        JOIN projects ON projects.id = issues.project_id
        WHERE subtasks.id = ? AND projects.user_id = ?
        """,
        (subtask_id, g.user["id"]),
    ).fetchone()
    if subtask is None:
        flash("子任务不存在。")
        return redirect(url_for("backlog"))
    get_db().execute(
        "UPDATE subtasks SET is_done = ? WHERE id = ?",
        (0 if subtask["is_done"] else 1, subtask_id),
    )
    get_db().commit()
    flash("子任务状态已更新。")
    return redirect(url_for("issue_detail", issue_id=subtask["issue_id"]))


@app.post("/subtasks/<int:subtask_id>/delete")
@login_required
def delete_subtask(subtask_id: int):
    subtask = get_db().execute(
        """
        SELECT subtasks.id, issues.id AS issue_id
        FROM subtasks
        JOIN issues ON issues.id = subtasks.issue_id
        JOIN projects ON projects.id = issues.project_id
        WHERE subtasks.id = ? AND projects.user_id = ?
        """,
        (subtask_id, g.user["id"]),
    ).fetchone()
    if subtask is None:
        flash("子任务不存在。")
        return redirect(url_for("backlog"))
    get_db().execute("DELETE FROM subtasks WHERE id = ?", (subtask_id,))
    get_db().commit()
    flash("子任务已删除。")
    return redirect(url_for("issue_detail", issue_id=subtask["issue_id"]))


@app.post("/issues/<int:issue_id>/comments")
@login_required
def create_comment(issue_id: int):
    issue = get_issue(issue_id, g.user["id"])
    if issue is None:
        flash("任务不存在。")
        return redirect(url_for("backlog"))
    body = request.form.get("body", "").strip()
    if not body:
        flash("评论不能为空。")
        return redirect(url_for("issue_detail", issue_id=issue_id))
    get_db().execute(
        "INSERT INTO comments (issue_id, author_name, body) VALUES (?, ?, ?)",
        (issue_id, g.user["username"], body),
    )
    get_db().commit()
    flash("评论已添加。")
    return redirect(url_for("issue_detail", issue_id=issue_id))


@app.get("/reports")
@login_required
def reports():
    db = get_db()
    priority_stats = db.execute(
        """
        SELECT issues.priority, COUNT(*) AS issue_count
        FROM issues
        JOIN projects ON projects.id = issues.project_id
        WHERE projects.user_id = ?
        GROUP BY issues.priority
        ORDER BY issues.priority
        """,
        (g.user["id"],),
    ).fetchall()
    sprint_stats = db.execute(
        """
        SELECT COALESCE(issues.sprint_name, '未分配阶段') AS sprint_name,
               COUNT(*) AS issue_count,
               SUM(issues.story_points) AS story_points
        FROM issues
        JOIN projects ON projects.id = issues.project_id
        WHERE projects.user_id = ?
        GROUP BY COALESCE(issues.sprint_name, '未分配阶段')
        ORDER BY issue_count DESC, sprint_name ASC
        """,
        (g.user["id"],),
    ).fetchall()
    throughput = db.execute(
        """
        SELECT projects.code AS project_code,
               SUM(CASE WHEN issues.status = '已完成' THEN 1 ELSE 0 END) AS done_count,
               COUNT(issues.id) AS total_count
        FROM projects
        LEFT JOIN issues ON issues.project_id = projects.id
        WHERE projects.user_id = ?
        GROUP BY projects.id
        ORDER BY total_count DESC, project_code ASC
        """,
        (g.user["id"],),
    ).fetchall()

    chart_data = {
        "priority": {
            "labels": [row["priority"] for row in priority_stats],
            "values": [row["issue_count"] for row in priority_stats],
        },
        "sprint": {
            "labels": [row["sprint_name"] for row in sprint_stats],
            "values": [row["story_points"] or 0 for row in sprint_stats],
        },
        "throughput": {
            "labels": [row["project_code"] for row in throughput],
            "done": [row["done_count"] or 0 for row in throughput],
            "open": [(row["total_count"] or 0) - (row["done_count"] or 0) for row in throughput],
        },
    }
    return render_template("reports.html", chart_data=chart_data, sprint_stats=sprint_stats)


if __name__ == "__main__":
    app.run(debug=True)
