"""Run with: python -m tastelab.cli run"""
import os

os.environ.setdefault("OPENBLAS_NUM_THREADS", "4")
os.environ.setdefault("OMP_NUM_THREADS", "4")

import argparse
import json

from .data import ROOT, download, load_dataset
from .store import Store


def main():
    parser = argparse.ArgumentParser(description="电影口味匹配与热门校准初版")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("prepare", help="下载官方数据并导入数据库")
    run = commands.add_parser("run", help="调参、测试、稳健性、结构对比和演示模型")
    run.add_argument("--seed", type=int, default=42)
    run.add_argument("--full", action="store_true", help="使用 27 组邻域参数；默认初版 5 组")
    run.add_argument("--skip-benchmarks", action="store_true")
    run.add_argument("--skip-robustness", action="store_true")
    commands.add_parser("benchmark", help="独立运行两种存储结构对比")
    commands.add_parser("schema", help="导出同一套 PostgreSQL 建表 SQL")
    rating = commands.add_parser("rating", help="更新当前评分，旧实验快照保持不变")
    rating.add_argument("user", type=int)
    rating.add_argument("movie", type=int)
    rating.add_argument("value", type=int)
    args = parser.parse_args()
    if args.command == "run":
        from .pipeline import run_pipeline
        manifest = run_pipeline(args.seed, args.full, not args.skip_benchmarks, not args.skip_robustness,
                                progress=lambda message: print(message, flush=True))
        print(json.dumps(manifest, ensure_ascii=False, indent=2), flush=True)
    elif args.command == "prepare":
        download()
        data = load_dataset()
        store = Store()
        store.import_dataset(data)
        store.export_postgres_ddl(ROOT / "sql" / "postgresql_schema.sql")
        print(json.dumps({"cleaning": data.report, "database": store.summary()}, ensure_ascii=False, indent=2))
    elif args.command == "benchmark":
        from .benchmark import run_benchmarks
        download()
        print(run_benchmarks(load_dataset()).to_string(index=False))
    elif args.command == "schema":
        Store().export_postgres_ddl(ROOT / "sql" / "postgresql_schema.sql")
    elif args.command == "rating":
        Store().set_rating(args.user, args.movie, args.value)
        print("评分已保存；旧模型已标记过期。运行 run 可重新训练。")


if __name__ == "__main__":
    main()
