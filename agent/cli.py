"""Interactive entry point and independent data/API checks."""
from __future__ import annotations

import argparse
import sys

from agent.config import PROVIDERS, Settings
from agent.core.conversation import ConversationAgent
from agent.providers.openai_compatible import OpenAICompatibleProvider, ProviderError

HELP = """/help 查看示例，/reset 清空上下文，/pick 2 选择片名候选，/exit 退出。
试试：查我的 4 星以上科幻片、推荐 5 部喜剧、排除动画、第二部为什么推荐？"""


def build_parser():
    parser = argparse.ArgumentParser(description="MovieLens 100K 终端电影推荐智能体")
    parser.add_argument("--provider", choices=PROVIDERS, help="覆盖 AGENT_PROVIDER")
    parser.add_argument(
        "--endpoint",
        choices=("DEEPSEEK", "AGNES", "QWEN_CLOUD"),
        help="检查或运行独立的云端模型配置，例如 QWEN_CLOUD",
    )
    parser.add_argument("--user-id", type=int, help="本会话固定使用的 MovieLens 用户 ID")
    parser.add_argument("--debug", action="store_true", help="打印动作、参数字段名、耗时和结果数量")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check-data", action="store_true", help="检查数据库、用户和现有推荐模型")
    mode.add_argument("--check-api", action="store_true", help="只发送一条固定 API 诊断请求")
    mode.add_argument("--ask", help="发送单轮问题并退出")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        settings = Settings.from_env(args.provider, endpoint=args.endpoint)
        if args.check_api:
            provider = OpenAICompatibleProvider(settings, qwen_cloud=args.endpoint == "QWEN_CLOUD")
            completion = provider.complete([{"role": "user", "content": "请只回复 OK。"}])
            print(f"{settings.provider} 模型已返回文本，耗时 {completion.elapsed_seconds:.2f} 秒。")
            return 0
        if not args.check_data:
            provider = OpenAICompatibleProvider(settings, qwen_cloud=args.endpoint == "QWEN_CLOUD")
        try:
            from agent.tools.catalog import ReadOnlyCatalogue
        except ModuleNotFoundError as exc:
            raise RuntimeError(f"缺少依赖 {exc.name}，请安装 agent/requirements.txt。") from None
        catalogue = ReadOnlyCatalogue(settings.database_url, settings.manifest_path)
        try:
            if args.check_data:
                if args.user_id is not None:
                    catalogue.validate_user(args.user_id)
                print(f"数据库可读，电影 {len(catalogue.movies)} 部。", flush=True)
                users, movies = catalogue.check_model()
                print(f"演示模型可读，评分矩阵 {users} × {movies}。")
                return 0
            user_id = args.user_id
            if user_id is None:
                raw = input("输入 MovieLens 历史用户编号（例如 1）> ").strip()
                user_id = int(raw) if raw.isdecimal() and len(raw) <= 9 else 0
            catalogue.validate_user(user_id)
            trace = (lambda line: print(f"[debug] {line}", file=sys.stderr)) if args.debug else None
            agent = ConversationAgent(provider, catalogue, user_id, trace=trace)
            if args.ask is not None:
                print(agent.answer(args.ask))
                return 0
            print(f"MovieLens 用户 {user_id} | {settings.provider} | {settings.model}")
            print(HELP)
            while True:
                prompt = input("你> ").strip()
                if prompt in {"/exit", "/quit"}:
                    return 0
                if prompt == "/reset":
                    agent.state.reset()
                    print("已清空本次会话。")
                elif prompt == "/help":
                    print(HELP)
                elif prompt:
                    print("助手> " + agent.respond(prompt))
        finally:
            catalogue.close()
    except (EOFError, KeyboardInterrupt):
        print("\n会话结束。")
        return 0
    except (ValueError, ProviderError, RuntimeError, OSError) as exc:
        print(f"执行失败。{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
