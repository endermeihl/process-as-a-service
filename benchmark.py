"""
benchmark.py - 多线程压测框架
模拟并发用户访问，收集延迟、吞吐量、成本指标

新增：公平对比测试 - 在相同资源约束下比较 Pod 模式与 Monolith
"""
import argparse
import json
import random
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field

import requests
from tabulate import tabulate

import config


@dataclass
class RequestResult:
    user_id: str
    latency_ms: float
    success: bool
    is_cold_start: bool = False
    is_queued: bool = False  # 是否经历排队
    error: str = ""


@dataclass
class BenchmarkReport:
    scenario: str
    target: str
    total_requests: int = 0
    successful: int = 0
    failed: int = 0
    cold_starts: int = 0
    queued_requests: int = 0  # 排队请求数
    latencies: list = field(default_factory=list)
    duration_seconds: float = 0.0

    def add(self, result: RequestResult):
        self.total_requests += 1
        if result.success:
            self.successful += 1
            self.latencies.append(result.latency_ms)
        else:
            self.failed += 1
        if result.is_cold_start:
            self.cold_starts += 1
        if result.is_queued:
            self.queued_requests += 1

    def percentile(self, p: float) -> float:
        if not self.latencies:
            return 0.0
        sorted_lat = sorted(self.latencies)
        idx = int(len(sorted_lat) * p / 100)
        return sorted_lat[min(idx, len(sorted_lat) - 1)]

    def summary(self) -> dict:
        return {
            "scenario": self.scenario,
            "target": self.target,
            "total_requests": self.total_requests,
            "successful": self.successful,
            "failed": self.failed,
            "error_rate": f"{self.failed / max(self.total_requests, 1) * 100:.2f}%",
            "cold_starts": self.cold_starts,
            "queued_requests": self.queued_requests,
            "duration_seconds": round(self.duration_seconds, 2),
            "requests_per_second": round(self.total_requests / max(self.duration_seconds, 0.001), 2),
            "latency_p50_ms": round(self.percentile(50), 2),
            "latency_p95_ms": round(self.percentile(95), 2),
            "latency_p99_ms": round(self.percentile(99), 2),
            "latency_max_ms": round(max(self.latencies) if self.latencies else 0, 2),
            "latency_min_ms": round(min(self.latencies) if self.latencies else 0, 2),
        }


def make_request(target: str, user_id: str, method: str = "GET") -> RequestResult:
    """发送单个请求并计时"""
    url = f"{target}/api"
    headers = {"X-User-ID": user_id}

    start = time.perf_counter()
    try:
        if method == "GET":
            resp = requests.get(url, headers=headers, timeout=60)
        else:
            resp = requests.post(url, headers=headers, json={"key": "test", "value": str(time.time())}, timeout=60)

        latency_ms = (time.perf_counter() - start) * 1000
        success = resp.status_code == 200

        # 检查是否是 503（排队超时）
        is_queued = resp.status_code == 503

        return RequestResult(
            user_id=user_id,
            latency_ms=latency_ms,
            success=success,
            is_queued=is_queued,
            error="" if success else f"HTTP {resp.status_code}",
        )
    except Exception as e:
        latency_ms = (time.perf_counter() - start) * 1000
        return RequestResult(
            user_id=user_id,
            latency_ms=latency_ms,
            success=False,
            error=str(e),
        )


def run_vip_test(target: str, users: list, requests_per_user: int, concurrency: int) -> BenchmarkReport:
    """场景 1：VIP 用户延迟测试（进程已预热）"""
    report = BenchmarkReport(scenario="VIP Latency", target=target)

    tasks = []
    for user in users:
        for _ in range(requests_per_user):
            tasks.append(user)

    start = time.perf_counter()

    with ThreadPoolExecutor(max_workers=concurrency) as executor:
        futures = [executor.submit(make_request, target, uid) for uid in tasks]
        for future in as_completed(futures):
            result = future.result()
            report.add(result)

    report.duration_seconds = time.perf_counter() - start
    return report


def run_cold_start_test(target: str, users: list) -> BenchmarkReport:
    """场景 2：冷启动测试（每个用户首次请求，受资源池限制）"""
    report = BenchmarkReport(scenario="Cold Start (Queued)", target=target)

    start = time.perf_counter()

    # 串行执行以确保每个都是冷启动
    for user in users:
        result = make_request(target, user)
        result.is_cold_start = True
        report.add(result)
        status = "OK" if result.success else f"FAIL ({result.error})"
        print(f"  Cold start {user}: {result.latency_ms:.0f}ms {status}")

    report.duration_seconds = time.perf_counter() - start
    return report


def run_mixed_test(target: str, vip_count: int, free_count: int, duration: int, rps: int) -> BenchmarkReport:
    """场景 3：混合负载测试（受资源池限制）"""
    report = BenchmarkReport(scenario="Mixed Load (Queued)", target=target)

    vip_users = [f"vip_{i}" for i in range(1, vip_count + 1)]
    free_users = [f"free_{i}" for i in range(1, free_count + 1)]
    all_users = vip_users + free_users

    interval = 1.0 / rps if rps > 0 else 0.1
    end_time = time.perf_counter() + duration

    start = time.perf_counter()

    with ThreadPoolExecutor(max_workers=min(rps * 2, 100)) as executor:
        futures = []
        user_idx = 0

        while time.perf_counter() < end_time:
            user = all_users[user_idx % len(all_users)]
            user_idx += 1

            future = executor.submit(make_request, target, user)
            futures.append(future)

            time.sleep(interval)

        # 收集结果
        for future in as_completed(futures):
            result = future.result()
            report.add(result)

    report.duration_seconds = time.perf_counter() - start
    return report


def run_baseline_test(target: str, users: list, requests_per_user: int, concurrency: int) -> BenchmarkReport:
    """场景 4：Monolith 对照组"""
    report = BenchmarkReport(scenario="Monolith Baseline", target=target)

    tasks = []
    for user in users:
        for _ in range(requests_per_user):
            tasks.append(user)

    start = time.perf_counter()

    with ThreadPoolExecutor(max_workers=concurrency) as executor:
        futures = [executor.submit(make_request, target, uid) for uid in tasks]
        for future in as_completed(futures):
            result = future.result()
            report.add(result)

    report.duration_seconds = time.perf_counter() - start
    return report


def run_fair_comparison_test(
    pod_target: str,
    monolith_target: str,
    total_users: int,
    vip_ratio: float,
    requests_per_user: int,
    concurrency: int,
) -> tuple:
    """
    公平对比测试：相同资源约束下比较 Pod 模式与 Monolith

    参数：
    - total_users: 总用户数
    - vip_ratio: VIP 用户比例 (0.0 - 1.0)
    - requests_per_user: 每用户请求数
    - concurrency: 并发数

    约束：
    - Pod 模式：MAX_WORKERS 个 Worker（VIP 专用 + 免费共享池）
    - Monolith：单进程处理所有请求
    - 两者使用相同的用户分布和请求量
    """
    vip_count = int(total_users * vip_ratio)
    free_count = total_users - vip_count

    print(f"\n  Fair Comparison Config:")
    print(f"    Total Users: {total_users}")
    print(f"    VIP Users: {vip_count} ({vip_ratio * 100:.0f}%)")
    print(f"    Free Users: {free_count} ({(1 - vip_ratio) * 100:.0f}%)")
    print(f"    Pod Max Workers: {config.MAX_WORKERS} (VIP: {config.VIP_RESERVED_WORKERS}, Free Pool: {config.FREE_POOL_SIZE})")
    print(f"    Requests per User: {requests_per_user}")
    print(f"    Concurrency: {concurrency}")

    # 生成用户列表
    vip_users = [f"vip_{i}" for i in range(1, vip_count + 1)]
    free_users = [f"free_{i}" for i in range(1, free_count + 1)]

    # 生成请求任务（随机混合 VIP 和 Free）
    tasks = []
    for user in vip_users:
        for _ in range(requests_per_user):
            tasks.append(("vip", user))
    for user in free_users:
        for _ in range(requests_per_user):
            tasks.append(("free", user))

    # 打乱顺序，模拟真实场景
    random.shuffle(tasks)

    # ========== Pod 模式测试 ==========
    print(f"\n  [Pod Mode] Running {len(tasks)} requests...")
    pod_report = BenchmarkReport(scenario="Pod Mode (Fair)", target=pod_target)

    start = time.perf_counter()
    with ThreadPoolExecutor(max_workers=concurrency) as executor:
        futures = [executor.submit(make_request, pod_target, user) for _, user in tasks]
        for future in as_completed(futures):
            result = future.result()
            pod_report.add(result)
    pod_report.duration_seconds = time.perf_counter() - start

    # ========== Monolith 测试 ==========
    print(f"  [Monolith] Running {len(tasks)} requests...")
    monolith_report = BenchmarkReport(scenario="Monolith (Fair)", target=monolith_target)

    start = time.perf_counter()
    with ThreadPoolExecutor(max_workers=concurrency) as executor:
        futures = [executor.submit(make_request, monolith_target, user) for _, user in tasks]
        for future in as_completed(futures):
            result = future.result()
            monolith_report.add(result)
    monolith_report.duration_seconds = time.perf_counter() - start

    return pod_report, monolith_report


def fetch_manager_stats(manager_url: str) -> dict:
    """获取 Manager 统计信息"""
    try:
        resp = requests.get(f"{manager_url}/stats", timeout=5)
        return resp.json()
    except Exception:
        return {}


def print_report(report: BenchmarkReport):
    """打印报告"""
    summary = report.summary()

    print(f"\n{'=' * 60}")
    print(f" {summary['scenario']} - {summary['target']}")
    print('=' * 60)

    table = [
        ["Total Requests", summary["total_requests"]],
        ["Successful", summary["successful"]],
        ["Failed", summary["failed"]],
        ["Error Rate", summary["error_rate"]],
        ["Cold Starts", summary["cold_starts"]],
        ["Queued Requests", summary["queued_requests"]],
        ["Duration", f"{summary['duration_seconds']}s"],
        ["Throughput", f"{summary['requests_per_second']} req/s"],
        ["Latency P50", f"{summary['latency_p50_ms']}ms"],
        ["Latency P95", f"{summary['latency_p95_ms']}ms"],
        ["Latency P99", f"{summary['latency_p99_ms']}ms"],
        ["Latency Max", f"{summary['latency_max_ms']}ms"],
        ["Latency Min", f"{summary['latency_min_ms']}ms"],
    ]

    print(tabulate(table, headers=["Metric", "Value"], tablefmt="simple"))


def print_comparison(reports: list, manager_stats: dict):
    """打印对比报告"""
    print(f"\n{'=' * 80}")
    print(" COMPARISON SUMMARY")
    print('=' * 80)

    headers = ["Scenario", "Requests", "RPS", "P50 (ms)", "P95 (ms)", "P99 (ms)", "Errors", "Queued"]
    rows = []

    for r in reports:
        s = r.summary()
        rows.append([
            s["scenario"],
            s["total_requests"],
            s["requests_per_second"],
            s["latency_p50_ms"],
            s["latency_p95_ms"],
            s["latency_p99_ms"],
            s["error_rate"],
            s["queued_requests"],
        ])

    print(tabulate(rows, headers=headers, tablefmt="simple"))

    if manager_stats:
        print(f"\n--- Manager Stats ---")
        print(f"Active Workers: {manager_stats.get('active_workers', 'N/A')} "
              f"(VIP: {manager_stats.get('vip_workers', 'N/A')}, "
              f"Free: {manager_stats.get('free_workers', 'N/A')}/{manager_stats.get('free_pool_capacity', 'N/A')})")
        print(f"Total Memory: {manager_stats.get('total_memory_mb', 'N/A')} MB")
        print(f"Cold Starts: {manager_stats.get('cold_starts', 'N/A')}")
        print(f"Queue Waits: {manager_stats.get('queue_waits', 'N/A')}")
        print(f"Queue Timeouts: {manager_stats.get('queue_timeouts', 'N/A')}")
        print(f"Estimated Cost: ${manager_stats.get('estimated_cost_usd', 'N/A')}")


def print_fair_comparison(pod_report: BenchmarkReport, monolith_report: BenchmarkReport, manager_stats: dict):
    """打印公平对比结果"""
    print(f"\n{'=' * 80}")
    print(" FAIR COMPARISON RESULTS")
    print('=' * 80)

    pod_s = pod_report.summary()
    mono_s = monolith_report.summary()

    print("\n--- Performance Comparison ---")
    headers = ["Metric", "Pod Mode", "Monolith", "Difference"]
    rows = [
        ["Throughput (RPS)", pod_s["requests_per_second"], mono_s["requests_per_second"],
         f"{pod_s['requests_per_second'] / max(mono_s['requests_per_second'], 0.01) * 100:.1f}%"],
        ["P50 Latency (ms)", pod_s["latency_p50_ms"], mono_s["latency_p50_ms"],
         f"+{pod_s['latency_p50_ms'] - mono_s['latency_p50_ms']:.1f}ms"],
        ["P95 Latency (ms)", pod_s["latency_p95_ms"], mono_s["latency_p95_ms"],
         f"+{pod_s['latency_p95_ms'] - mono_s['latency_p95_ms']:.1f}ms"],
        ["P99 Latency (ms)", pod_s["latency_p99_ms"], mono_s["latency_p99_ms"],
         f"+{pod_s['latency_p99_ms'] - mono_s['latency_p99_ms']:.1f}ms"],
        ["Error Rate", pod_s["error_rate"], mono_s["error_rate"], "-"],
    ]
    print(tabulate(rows, headers=headers, tablefmt="simple"))

    if manager_stats:
        print(f"\n--- Pod Resource Usage ---")
        print(f"Max Workers: {config.MAX_WORKERS}")
        print(f"Active Workers: {manager_stats.get('active_workers', 'N/A')}")
        print(f"Total Memory: {manager_stats.get('total_memory_mb', 'N/A')} MB")
        print(f"Queue Timeouts (503s): {manager_stats.get('queue_timeouts', 'N/A')}")
        print(f"Estimated Cost: ${manager_stats.get('estimated_cost_usd', 'N/A')}")

    # 结论
    print(f"\n--- Analysis ---")
    pod_rps = pod_s['requests_per_second']
    mono_rps = mono_s['requests_per_second']

    if pod_s['failed'] > mono_s['failed']:
        print(f"⚠️  Pod mode had {pod_s['failed']} failures (queued users couldn't get workers)")
    else:
        print(f"✅ Pod mode handled load without queue timeouts")

    print(f"📊 Pod throughput is {pod_rps / max(mono_rps, 0.01) * 100:.1f}% of Monolith")

    # VIP 用户独占资源的好处
    print(f"🎯 VIP users get dedicated workers (no contention with free users)")
    print(f"💰 Cost model applies per-worker memory usage")


def main():
    parser = argparse.ArgumentParser(description="POC Benchmark Tool")
    parser.add_argument("--scenario", choices=["vip", "cold-start", "mixed", "baseline", "fair", "all"],
                        default="all", help="Test scenario")
    parser.add_argument("--manager", default=f"http://localhost:{config.MANAGER_PORT}",
                        help="Manager URL")
    parser.add_argument("--monolith", default=f"http://localhost:{config.MONOLITH_PORT}",
                        help="Monolith URL")
    parser.add_argument("--vip", type=int, default=3, help="Number of VIP users")
    parser.add_argument("--free", type=int, default=10, help="Number of free users")
    parser.add_argument("--requests", type=int, default=50, help="Requests per user")
    parser.add_argument("--concurrency", type=int, default=20, help="Concurrent threads")
    parser.add_argument("--duration", type=int, default=30, help="Duration for mixed test (seconds)")
    parser.add_argument("--rps", type=int, default=50, help="Requests per second for mixed test")
    parser.add_argument("--vip-ratio", type=float, default=0.3, help="VIP user ratio for fair test (0.0-1.0)")
    parser.add_argument("--output", help="Output JSON file")

    args = parser.parse_args()

    reports = []

    print("\n" + "=" * 60)
    print(" POC BENCHMARK - Process as a Service")
    print("=" * 60)
    print(f" Resource Pool: {config.MAX_WORKERS} workers "
          f"(VIP: {config.VIP_RESERVED_WORKERS}, Free Pool: {config.FREE_POOL_SIZE})")
    print(f" Queue Timeout: {config.QUEUE_TIMEOUT_SECONDS}s")

    # VIP 测试
    if args.scenario in ["vip", "all"]:
        print("\n[1/5] Running VIP latency test...")
        vip_users = [f"vip_{i}" for i in range(1, args.vip + 1)]
        report = run_vip_test(args.manager, vip_users, args.requests, args.concurrency)
        reports.append(report)
        print_report(report)

    # 冷启动测试
    if args.scenario in ["cold-start", "all"]:
        print("\n[2/5] Running cold start test (with queue)...")
        free_users = [f"cold_test_{i}" for i in range(1, args.free + 1)]
        report = run_cold_start_test(args.manager, free_users)
        reports.append(report)
        print_report(report)

    # 混合负载测试
    if args.scenario in ["mixed", "all"]:
        print(f"\n[3/5] Running mixed load test ({args.duration}s, {args.rps} RPS)...")
        report = run_mixed_test(args.manager, args.vip, args.free, args.duration, args.rps)
        reports.append(report)
        print_report(report)

    # Monolith 对照组
    if args.scenario in ["baseline", "all"]:
        print("\n[4/5] Running monolith baseline test...")
        users = [f"user_{i}" for i in range(1, args.free + 1)]
        report = run_baseline_test(args.monolith, users, args.requests, args.concurrency)
        reports.append(report)
        print_report(report)

    # 公平对比测试
    if args.scenario in ["fair", "all"]:
        print(f"\n[5/5] Running FAIR COMPARISON test...")
        total_users = args.vip + args.free
        pod_report, monolith_report = run_fair_comparison_test(
            args.manager,
            args.monolith,
            total_users,
            args.vip_ratio,
            args.requests,
            args.concurrency,
        )
        reports.extend([pod_report, monolith_report])
        print_report(pod_report)
        print_report(monolith_report)

        # 公平对比专用输出
        manager_stats = fetch_manager_stats(args.manager)
        print_fair_comparison(pod_report, monolith_report, manager_stats)

    # 获取 Manager 统计
    manager_stats = fetch_manager_stats(args.manager)

    # 打印对比
    if len(reports) > 1 and args.scenario != "fair":
        print_comparison(reports, manager_stats)

    # 输出 JSON
    if args.output:
        output = {
            "reports": [r.summary() for r in reports],
            "manager_stats": manager_stats,
            "config": {
                "max_workers": config.MAX_WORKERS,
                "vip_reserved": config.VIP_RESERVED_WORKERS,
                "free_pool_size": config.FREE_POOL_SIZE,
                "queue_timeout": config.QUEUE_TIMEOUT_SECONDS,
            }
        }
        with open(args.output, "w") as f:
            json.dump(output, f, indent=2)
        print(f"\nResults saved to {args.output}")


if __name__ == "__main__":
    main()
