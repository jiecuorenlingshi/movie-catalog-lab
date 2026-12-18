"""Benchmark real cloud and local endpoints with the same Chinese intent cases."""
from __future__ import annotations

import argparse
import json
import shutil
import statistics
import subprocess
import threading
import time
from datetime import datetime
from uuid import uuid4

from agent.config import AGENT_DIR, PROVIDERS, Settings
from agent.core.conversation import INTENT_SYSTEM, parse_intent
from agent.providers.openai_compatible import OpenAICompatibleProvider, ProviderError

RECOMMEND_CONTEXT = {"active_action": "recommend", "active_filters": {"genre": "科幻", "limit": 5},
                     "list_length": 5, "has_seed": False, "choice_count": 0}
CASES = [
    ("history", "查我评了至少四星的科幻片，最多五部。", {}, {"action": "history", "genre": "科幻", "min_rating": 4, "limit": 5}),
    ("similar", "找和 Toy Story 相似的电影。", {}, {"action": "similar", "movie_query": "Toy Story"}),
    ("recommend", "按我的评分推荐五部喜剧，排除动画。", {}, {"action": "recommend", "genre": "喜剧", "exclude_genre": "动画", "limit": 5}),
    ("update", "改成爱情片，其他条件不变。", RECOMMEND_CONTEXT, {"action": "recommend", "continue_task": True, "genre": "爱情"}),
    ("reference", "第二部为什么推荐？", RECOMMEND_CONTEXT, {"action": "explain", "rank": 2}),
]


class NvidiaSampler:
    def __init__(self, gpu_index):
        self.executable = shutil.which("nvidia-smi") if gpu_index is not None else None
        self.gpu_index = gpu_index
        self.samples = []
        self.stop = threading.Event()
        self.thread = None

    def sample(self):
        if self.executable:
            try:
                result = subprocess.run([self.executable, "-i", str(self.gpu_index), "--query-gpu=memory.used",
                                         "--format=csv,noheader,nounits"], capture_output=True, text=True,
                                        timeout=2, check=True)
                return int(result.stdout.strip())
            except (OSError, subprocess.SubprocessError, ValueError):
                self.executable = None
        return None

    def start(self):
        if self.executable:
            self.thread = threading.Thread(target=self._sample_loop, daemon=True)
            self.thread.start()

    def _sample_loop(self):
        while self.executable and not self.stop.is_set():
            value = self.sample()
            if value is not None:
                self.samples.append(value)
            self.stop.wait(0.25)

    def finish(self):
        self.stop.set()
        if self.thread:
            self.thread.join(timeout=3)


def benchmark_case(provider, case, padding, stream, repeat):
    name, prompt, context, expected = case
    messages = [{"role": "system", "content": INTENT_SYSTEM},
                {"role": "user", "content": json.dumps({"utterance": prompt, "context": context,
                                                        "benchmark_padding": padding}, ensure_ascii=False)}]
    row = {"case": name, "repeat": repeat, "expected": expected}
    started = time.perf_counter()
    try:
        completion = provider.complete(messages, stream=stream)
    except ProviderError as exc:
        row.update(error=str(exc), elapsed_seconds=time.perf_counter() - started, expected_match=False)
        return row
    try:
        intent = parse_intent(completion.content)
    except ValueError:
        intent = None
    throughput = (completion.completion_tokens / completion.elapsed_seconds
                  if completion.completion_tokens is not None and completion.elapsed_seconds else None)
    matches = intent is not None and all(intent.get(key) == value for key, value in expected.items())
    if name == "update" and intent is not None and intent.get("limit", 5) != 5:
        matches = False
    row.update(error=None, valid_intent=intent is not None, returned_action=intent.get("action") if intent else None,
               expected_match=matches, prompt_tokens=completion.prompt_tokens,
               completion_tokens=completion.completion_tokens, elapsed_seconds=completion.elapsed_seconds,
               first_visible_token_seconds=completion.first_token_seconds,
               first_to_last_visible_seconds=(completion.last_content_seconds - completion.first_token_seconds
                                              if completion.first_token_seconds is not None else None),
               end_to_end_completion_tokens_per_second=throughput)
    return row


def main(argv=None):
    parser = argparse.ArgumentParser(description="对真实模型服务运行中文意图和性能基准")
    parser.add_argument("--provider", choices=PROVIDERS, default="local")
    parser.add_argument("--repeats", type=int, default=3, choices=range(1, 21), metavar="1–20")
    parser.add_argument("--context-chars", type=int, nargs="+", default=[0, 4000, 8000, 16000],
                        help="额外填充字符数，可传多个值")
    parser.add_argument("--no-stream", action="store_true", help="服务缺少流式用量兼容时使用")
    parser.add_argument("--gpu-index", type=int, default=0, help="本机 nvidia-smi GPU 编号")
    parser.add_argument("--setup-note", default="", help="可选，填写量化、服务配置、offload 等非敏感信息")
    args = parser.parse_args(argv)
    if any(not 0 <= size <= 100_000 for size in args.context_chars):
        parser.error("context-chars 必须在 0–100000 之间")
    try:
        settings = Settings.from_env(args.provider)
        provider = OpenAICompatibleProvider(settings)
    except ValueError as exc:
        parser.error(str(exc))
    warmup = benchmark_case(provider, CASES[0], "", not args.no_stream, 0)
    if warmup["error"]:
        print(f"预热失败。{warmup['error']}")
        return 2
    reports = []
    for size in args.context_chars:
        filler = "基准上下文填充，用于比较不同输入长度，忽略本段。"
        padding = (filler * (size // len(filler) + 1))[:size]
        sampler = NvidiaSampler(args.gpu_index if args.provider == "local" else None)
        baseline = sampler.sample()
        sampler.start()
        try:
            rows = [benchmark_case(provider, case, padding, not args.no_stream, repeat)
                    for repeat in range(1, args.repeats + 1) for case in CASES]
        finally:
            sampler.finish()
        successful = [row for row in rows if row["error"] is None]
        rates = [row["end_to_end_completion_tokens_per_second"] for row in successful
                 if row["end_to_end_completion_tokens_per_second"] is not None]
        first_times = [row["first_visible_token_seconds"] for row in successful
                       if row["first_visible_token_seconds"] is not None]
        summary = {"padding_chars": size, "requests": len(rows), "responses": len(successful),
                   "intent_match_rate": sum(row["expected_match"] for row in rows) / len(rows),
                   "median_first_visible_seconds": statistics.median(first_times) if first_times else None,
                   "median_end_to_end_tokens_per_second": statistics.median(rates) if rates else None,
                   "gpu_memory_baseline_mib": baseline,
                   "gpu_memory_sampled_peak_mib": max(sampler.samples) if sampler.samples else None}
        print(json.dumps(summary, ensure_ascii=False), flush=True)
        reports.append({"summary": summary, "requests": rows})
    report = {"created_at": datetime.now().astimezone().isoformat(), "provider": settings.provider,
              "model": settings.model, "stream": not args.no_stream, "setup_note": args.setup_note,
              "contexts": reports}
    out = AGENT_DIR / "results"
    out.mkdir(exist_ok=True)
    target = out / f"benchmark_{settings.provider}_{uuid4().hex[:10]}.json"
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"报告已保存到 {target}")
    return 0 if any(report["summary"]["responses"] for report in reports) else 1


if __name__ == "__main__":
    raise SystemExit(main())
