"""
dbmeta.cli — 命令行入口

用法:
    dbmeta                        # 列出所有业务库
    dbmeta report <database>      # 体检指定库（输出 markdown 报告 + 文件）
    dbmeta report <database> -s sequential
    dbmeta report <database> --provider ollama --no-save
    dbmeta info <database>        # 只采数据不打 LLM
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path


# 自动加载 .env（按优先级扫 4 个位置，找不到不报错）
def _find_env_candidates() -> list:
    """env 候选：cwd → cwd 父级 ×2 → dbmeta 源码根（editable install 解析）"""
    cands = [Path.cwd() / ".env", Path.cwd().parent / ".env", Path.cwd().parent.parent / ".env"]
    try:
        import importlib.util as _iu

        spec = _iu.find_spec("dbmeta")
        if spec and spec.origin:
            # editable install: spec.origin = site-packages\dbmeta\__init__.py
            # 真实源码在 src/dbmeta/，向上 3 层到 dbmeta/ 项目根
            src_root = Path(spec.origin).parent.parent.parent / ".env"
            cands.append(src_root)
    except Exception:
        pass
    return cands


try:
    from dotenv import load_dotenv as _load_dotenv

    for _p in _find_env_candidates():
        if _p.exists():
            _load_dotenv(_p, override=False)
            break
except ImportError:

    def _load_simple(_p):
        for _line in _p.read_text(encoding="utf-8").splitlines():
            _line = _line.strip()
            if not _line or _line.startswith("#") or "=" not in _line:
                continue
            _k, _v = _line.split("=", 1)
            os.environ.setdefault(_k.strip(), _v.strip())

    for _p in _find_env_candidates():
        if _p.exists():
            _load_simple(_p)
            break

import click
from rich.console import Console
from rich.table import Table

from dbmeta import __version__
from dbmeta._utf8 import use_utf8_stdio
from dbmeta.pipeline import health_check, load_experts, write_report
from dbmeta.tools import list_databases, list_tables

console = Console(stderr=True)
print_console = Console()


def _progress(msg: str, error: bool = False):
    style = "red" if error else "dim"
    console.print(f"  {msg}", style=style)


@click.group()
@click.version_option(__version__, prog_name="dbmeta")
def main():
    """dbmeta — AI-powered MySQL database health check."""
    use_utf8_stdio()


@main.command("list")
@click.option("--db-type", default=None, help="数据库类型: mysql/postgres (默认从 DB_TYPE env 读)")
def cmd_list(db_type: str | None):
    """列出实例内所有业务库。"""
    result = list_databases(db_type=db_type)
    if not result["databases"]:
        print_console.print("[yellow]未发现业务库[/yellow]")
        return
    db_type_name = result.get("db_type", "mysql").upper()
    t = Table(title=f"{db_type_name} 业务库概览")
    t.add_column("Database", style="cyan")
    t.add_column("Tables", justify="right")
    t.add_column("Size", justify="right")
    t.add_column("Last Update", style="dim")
    for d in result["databases"]:
        t.add_row(d["database"], str(d["tables"]), d["size"], d["last_update"])
    print_console.print(t)


@main.command()
@click.argument("database")
@click.option(
    "-s",
    "--strategy",
    default="parallel",
    type=click.Choice(["parallel", "sequential"]),
    help="编排策略（默认 parallel）",
)
@click.option(
    "-p",
    "--provider",
    default="auto",
    help="LLM provider（auto / zhipu / openai / deepseek / ollama）",
)
@click.option("--no-save", is_flag=True, help="不保存报告到文件（只打印到终端）")
@click.option("-o", "--output", default="./reports", help="报告输出目录（默认 ./reports）")
@click.option("--json", "as_json", is_flag=True, help="原始数据 JSON 模式（只跑 tools，不调 LLM）")
@click.option("--db-type", default=None, help="数据库类型: mysql/postgres")
def report(database, strategy, provider, no_save, output, as_json, db_type: str | None):
    """体检指定数据库，输出 markdown 体检报告。"""
    if as_json:
        # 调试/集成用：只采数据不打 LLM
        # collect_snapshot 不支持 db_type, 透传给 tools
        from dbmeta.adapters import get_adapter
        from dbmeta.tools import find_stale_tables, list_databases, list_tables

        a = get_adapter(db_type)
        if a.name == "postgres":
            snapshot = {
                "database": database,
                "databases": a.list_databases_pg(),
                "tables": list_tables(database, db_type=db_type),
                "stale": find_stale_tables(database, db_type=db_type),
                "db_type": a.name,
            }
        else:
            snapshot = {
                "database": database,
                "databases": list_databases(db_type=db_type),
                "tables": list_tables(database, db_type=db_type),
                "stale": find_stale_tables(database, db_type=db_type),
                "db_type": a.name,
            }
        print_console.print_json(json.dumps(snapshot, ensure_ascii=False, default=str))
        return
    try:
        result = health_check(database, strategy=strategy, provider=provider, progress=_progress)
    except Exception as e:
        print_console.print(f"[red]ERROR: {e}[/red]")
        sys.exit(1)
    # 打印
    print_console.rule(f"[bold]{database} 数据库体检报告[/bold]")
    for r in result.experts:
        print_console.print(f"\n[bold cyan]▶ {r.name}（{r.role}）[/bold cyan]")
        print_console.print(f"  [dim]{r.elapsed:.1f}s · {r.tokens_in + r.tokens_out} tokens[/dim]")
        print_console.print(r.result)
    print_console.print("\n[bold green]══ 最终报告 ══[/bold green]")
    print_console.print(result.final)
    # 保存
    if not no_save:
        try:
            fp = write_report(result, database, output)
            print_console.print(f"\n[green]✓ 报告已保存: {fp}[/green]")
        except Exception as e:
            print_console.print(f"[yellow]保存报告失败: {e}[/yellow]")


@main.command("info")
@click.argument("database")
@click.option("--db-type", default=None, help="数据库类型: mysql/postgres")
def info(database, db_type: str | None):
    """查看某库的表清单（不调 LLM，快）。"""
    data = list_tables(database, limit=200, db_type=db_type)
    db_type_name = data.get("db_type", "mysql").upper()
    t = Table(
        title=f"{database} ({db_type_name}) 表清单（共 {data['returned']} 张，{data['total_size']}）"
    )
    t.add_column("Table", style="cyan")
    t.add_column("Rows", justify="right")
    t.add_column("Size", justify="right")
    t.add_column("Engine")
    t.add_column("Stale(days)", justify="right")
    t.add_column("Updated", style="dim")
    t.add_column("Comment", style="dim")
    for tb in data["tables"]:
        t.add_row(
            tb["name"],
            str(tb["rows"]),
            tb["size"],
            tb["engine"] or "",
            str(tb["stale_days"]) if tb["stale_days"] is not None else "-",
            tb["updated_at"],
            tb["comment"],
        )
    print_console.print(t)


@main.command("doctor")
@click.option("--db-type", default=None, help="数据库类型: mysql/postgres (默认从 DB_TYPE env 读)")
def doctor(db_type: str | None):
    """自检：DB 连接 / LLM provider / 专家加载 是否就绪。"""
    from dbmeta.adapters import get_adapter
    from dbmeta.orchestrator import get_provider

    ok = True
    # DB
    try:
        a = get_adapter(db_type)
        from dbmeta.tools import list_databases

        dbs_result = list_databases(db_type=db_type)
        n = len(dbs_result["databases"])
        health = a.health_check()
        if health.get("ok"):
            print_console.print(
                f"[green][OK][/green] {a.name} 连接 OK ({health.get('host')}:{health.get('port')}, "
                f"v{health.get('version')})，{n} 个业务库"
            )
        else:
            print_console.print(f"[red][FAIL][/red] {a.name} 连接失败: {health.get('error')}")
            ok = False
    except Exception as e:
        print_console.print(f"[red][FAIL][/red] DB 连接失败: {e}")
        ok = False
    # LLM
    try:
        url, key, model = get_provider("auto")
        print_console.print(f"[green][OK][/green] LLM provider: {url}  model={model}")
    except Exception as e:
        print_console.print(f"[red][FAIL][/red] LLM 不可用: {e}")
        ok = False
    # Experts
    try:
        experts = load_experts()
        print_console.print(f"[green][OK][/green] 加载 {len(experts)} 个专家角色")
    except Exception as e:
        print_console.print(f"[red][FAIL][/red] experts 加载失败: {e}")
        ok = False
    sys.exit(0 if ok else 1)


@main.group("user")
def user():
    """用户管理 (多用户/角色/密码)。需要与 Web 相同的 DBMETA_RUNTIME_ENV 以定位 users.db。"""


def _users_cli():
    from dbmeta import users

    rt = os.environ.get("DBMETA_RUNTIME_ENV")
    base = Path(rt).parent if rt else Path.cwd()
    users.set_resolver(lambda: base / "users.db")
    users.init()
    return users


@user.command("list")
def user_list():
    """列出用户 (不含密码)。"""
    u = _users_cli()
    for x in u.list_users():
        print_console.print(
            f"{x['username']:<16} role={x['role']:<8} enabled={'yes' if x['enabled'] else 'no'}"
        )


@user.command("add")
@click.argument("username")
@click.option("--role", default="viewer", type=click.Choice(["admin", "editor", "viewer"]))
@click.option("--password", prompt=True, hide_input=True, confirmation_prompt=True)
def user_add(username, role, password):
    """创建用户。"""
    u = _users_cli()
    try:
        u.create_user(username, password, role, must_change_pwd=True)
    except ValueError as e:
        print_console.print(f"[red]FAIL:[/red] {e}")
        sys.exit(1)
    print_console.print(f"[green]OK[/green] 已创建 {username} ({role}), 首次登录后请修改密码")


@user.command("passwd")
@click.argument("username")
@click.option("--password", prompt=True, hide_input=True, confirmation_prompt=True)
def user_passwd(username, password):
    """管理员运维重置: 直接设置新密码 (忘记密码时的服务器端手段)。"""
    u = _users_cli()
    if not u.get_user(username):
        print_console.print(f"[red]FAIL:[/red] 用户不存在: {username}")
        sys.exit(1)
    u.update_user(username, password=password, must_change_pwd=True)
    print_console.print(f"[green]OK[/green] 已重置 {username} 的密码 (首次登录后请修改)")


@user.command("reset-token")
@click.argument("username")
def user_reset_token(username):
    """生成一次性密码重置令牌 (30 分钟有效), 供用户在登录页「忘记密码」使用。"""
    u = _users_cli()
    token = u.create_reset_token(username)
    if not token:
        print_console.print(f"[red]FAIL:[/red] 用户不存在: {username}")
        sys.exit(1)
    print_console.print("重置令牌 (30 分钟内有效, 仅可使用一次):")
    print_console.print(token)


if __name__ == "__main__":
    main()
