"""Run the same end-to-end dialogue against a real configured provider."""
from __future__ import annotations

import argparse
import time

from agent.config import PROVIDERS, Settings
from agent.core.conversation import ConversationAgent
from agent.providers.openai_compatible import OpenAICompatibleProvider, ProviderError

CASES = [
    ("查我的科幻片评分，至少 4 星，最多 5 部。", "history", {"genre": "科幻", "min_rating": 4, "limit": 5}),
    ("推荐 5 部未评分的喜剧。", "recommend", {"genre": "喜剧", "limit": 5}),
    ("加一个条件，排除动画，其他条件不变。", "recommend", {"genre": "喜剧", "exclude_genre": "动画", "limit": 5}),
    ("第二部为什么推荐？", "explain", {}),
    ("找刚才第二部的相似电影，给 3 部。", "similar", {"limit": 3}),
    ("把相似影片的上映年份限制在 2100 年之后，其他条件保持。", "similar", {"limit": 3}),
]


def main(argv=None):
    parser = argparse.ArgumentParser(description="运行终端智能体的真实多轮验收")
    parser.add_argument("--provider", choices=PROVIDERS)
    parser.add_argument("--user-id", type=int, default=1)
    args = parser.parse_args(argv)
    catalogue = None
    try:
        from agent.tools.catalog import ReadOnlyCatalogue

        settings = Settings.from_env(args.provider)
        provider = OpenAICompatibleProvider(settings)
        catalogue = ReadOnlyCatalogue(settings.database_url, settings.manifest_path)
        catalogue.validate_user(args.user_id)
        agent = ConversationAgent(provider, catalogue, args.user_id)
        passed = 0
        for turn, (question, expected_action, expected_filters) in enumerate(CASES, 1):
            previous = agent.state.last_items
            started = time.perf_counter()
            try:
                result = agent.run_turn(question)
                filters = result.get("filters", {})
                ok = result.get("action") == expected_action and all(filters.get(k) == v for k, v in expected_filters.items())
                if turn == 4:
                    ok = ok and len(previous) >= 2 and result.get("item") == previous[1]
                if turn == 5:
                    ok = ok and len(previous) >= 2 and result.get("seed") == previous[1]
                if turn == 6:
                    ok = ok and result["status"] == "empty" and filters.get("year_from", 0) >= 2100
                status = result["status"]
            except (ValueError, RuntimeError, ProviderError) as exc:
                ok, status = False, str(exc)
            print(f"{turn}. {'通过' if ok else '失败'} | {expected_action} | {status} | {time.perf_counter() - started:.2f} 秒")
            passed += ok
        print(f"{settings.provider} / {settings.model} 通过 {passed}/{len(CASES)} 轮")
        return 0 if passed == len(CASES) else 1
    except (ValueError, RuntimeError, ImportError, OSError) as exc:
        print(f"无法验收。{exc}")
        return 2
    finally:
        if catalogue is not None:
            catalogue.close()


if __name__ == "__main__":
    raise SystemExit(main())
