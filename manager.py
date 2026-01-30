"""
Manager.py - 调度器/网关
负责流量分发、进程生命周期管理、成本统计

新增特性：
- 资源池限制：最大 Worker 数量
- VIP 专用池：预热，独占
- 免费用户共享池：有限容量，排队机制
"""
import atexit
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from queue import Queue
from typing import Optional

import psutil
import requests
from flask import Flask, Response, jsonify, request

import config

app = Flask(__name__)

# ========== 进程池管理 ==========
# VIP Worker 池：user_id -> WorkerInfo（专用，预热）
vip_workers: dict = {}
vip_workers_lock = threading.Lock()

# 免费用户 Worker 池：user_id -> WorkerInfo（共享，有限容量）
free_workers: dict = {}
free_workers_lock = threading.Lock()

# 免费用户等待队列信号量（控制并发创建数量）
free_pool_semaphore = threading.Semaphore(config.FREE_POOL_SIZE)

# 端口计数器
next_port = config.WORKER_PORT_MIN

# 统计数据
stats = {
    "total_requests": 0,
    "cold_starts": 0,
    "total_memory_mb_seconds": 0.0,
    "queue_waits": 0,  # 排队等待次数
    "queue_timeouts": 0,  # 排队超时次数
}


@dataclass
class WorkerInfo:
    user_id: str
    port: int
    process: subprocess.Popen
    start_time: float
    last_access: float
    is_vip: bool = False
    memory_mb: float = 0.0


def get_next_port() -> int:
    """获取下一个可用端口"""
    global next_port
    port = next_port
    next_port += 1
    if next_port > config.WORKER_PORT_MAX:
        next_port = config.WORKER_PORT_MIN
    return port


def spawn_worker(user_id: str, is_vip: bool = False) -> WorkerInfo:
    """启动新的 Worker 进程"""
    port = get_next_port()

    # 启动子进程
    proc = subprocess.Popen(
        [sys.executable, "worker.py", "--user", user_id, "--port", str(port)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )

    # 等待 Worker 就绪（读取 READY 信号）
    start = time.time()
    while True:
        line = proc.stdout.readline()
        if line.startswith("READY:"):
            break
        if proc.poll() is not None:
            raise RuntimeError(f"Worker {user_id} failed to start")
        if time.time() - start > 30:
            proc.kill()
            raise RuntimeError(f"Worker {user_id} startup timeout")

    info = WorkerInfo(
        user_id=user_id,
        port=port,
        process=proc,
        start_time=time.time(),
        last_access=time.time(),
        is_vip=is_vip,
    )

    print(f"[Manager] Spawned worker for {user_id} on port {port} (VIP={is_vip})")
    return info


def kill_free_worker(user_id: str):
    """终止免费用户 Worker 进程，并释放信号量"""
    with free_workers_lock:
        if user_id in free_workers:
            info = free_workers[user_id]
            info.process.terminate()
            try:
                info.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                info.process.kill()
            del free_workers[user_id]
            # 释放信号量，允许等待的用户创建新 Worker
            free_pool_semaphore.release()
            print(f"[Manager] Killed free worker for {user_id}, released slot")


def get_or_create_vip_worker(user_id: str) -> WorkerInfo:
    """获取或创建 VIP Worker（无排队，专用资源）"""
    with vip_workers_lock:
        if user_id in vip_workers:
            info = vip_workers[user_id]
            info.last_access = time.time()
            return info

    # VIP 冷启动（正常情况下应该预热，这里是后备）
    stats["cold_starts"] += 1
    info = spawn_worker(user_id, is_vip=True)

    with vip_workers_lock:
        vip_workers[user_id] = info

    return info


def get_or_create_free_worker(user_id: str) -> Optional[WorkerInfo]:
    """
    获取或创建免费用户 Worker

    逻辑：
    1. 如果该用户已有 Worker -> 直接复用
    2. 尝试获取信号量（资源池名额）
       - 成功 -> 创建新 Worker
       - 超时 -> 返回 None（排队失败）
    """
    # 1. 检查是否已有 Worker
    with free_workers_lock:
        if user_id in free_workers:
            info = free_workers[user_id]
            info.last_access = time.time()
            return info

    # 2. 尝试获取资源池名额（排队等待）
    stats["queue_waits"] += 1
    acquired = free_pool_semaphore.acquire(timeout=config.QUEUE_TIMEOUT_SECONDS)

    if not acquired:
        # 排队超时
        stats["queue_timeouts"] += 1
        print(f"[Manager] Queue timeout for {user_id}")
        return None

    # 3. 再次检查（可能在等待期间其他线程已创建）
    with free_workers_lock:
        if user_id in free_workers:
            # 已存在，释放刚获取的信号量
            free_pool_semaphore.release()
            info = free_workers[user_id]
            info.last_access = time.time()
            return info

    # 4. 创建新 Worker
    try:
        stats["cold_starts"] += 1
        info = spawn_worker(user_id, is_vip=False)

        with free_workers_lock:
            free_workers[user_id] = info

        return info
    except Exception as e:
        # 创建失败，释放信号量
        free_pool_semaphore.release()
        print(f"[Manager] Failed to spawn worker for {user_id}: {e}")
        return None


def forward_request(worker: WorkerInfo, method: str, path: str, headers: dict, data: bytes) -> Response:
    """转发请求到 Worker"""
    url = f"http://127.0.0.1:{worker.port}{path}"

    # 过滤掉 hop-by-hop headers
    forward_headers = {k: v for k, v in headers.items()
                       if k.lower() not in ('host', 'connection', 'content-length')}

    try:
        resp = requests.request(
            method=method,
            url=url,
            headers=forward_headers,
            data=data,
            timeout=30,
        )
        return Response(resp.content, status=resp.status_code,
                        headers=dict(resp.headers))
    except requests.RequestException as e:
        return Response(f"Worker error: {e}", status=502)


@app.route("/api", methods=["GET", "POST"])
def api():
    """主 API 入口"""
    stats["total_requests"] += 1

    user_id = request.headers.get("X-User-ID")
    if not user_id:
        return jsonify({"error": "Missing X-User-ID header"}), 400

    is_vip = user_id in config.VIP_USERS

    if is_vip:
        worker = get_or_create_vip_worker(user_id)
    else:
        worker = get_or_create_free_worker(user_id)
        if worker is None:
            # 排队超时，返回 503
            return jsonify({
                "error": "Service temporarily unavailable",
                "reason": "No available worker slots, please retry later",
                "queue_timeout": config.QUEUE_TIMEOUT_SECONDS,
            }), 503

    return forward_request(
        worker,
        request.method,
        "/api",
        dict(request.headers),
        request.get_data(),
    )


@app.route("/stats")
def get_stats():
    """获取系统统计"""
    active_workers = []
    total_memory = 0.0

    # VIP Workers
    with vip_workers_lock:
        for uid, info in vip_workers.items():
            try:
                proc = psutil.Process(info.process.pid)
                mem_mb = proc.memory_info().rss / 1024 / 1024
                info.memory_mb = mem_mb
                total_memory += mem_mb
            except psutil.NoSuchProcess:
                mem_mb = 0

            active_workers.append({
                "user_id": uid,
                "port": info.port,
                "is_vip": True,
                "uptime_seconds": time.time() - info.start_time,
                "idle_seconds": time.time() - info.last_access,
                "memory_mb": round(mem_mb, 2),
            })

    # Free Workers
    with free_workers_lock:
        for uid, info in free_workers.items():
            try:
                proc = psutil.Process(info.process.pid)
                mem_mb = proc.memory_info().rss / 1024 / 1024
                info.memory_mb = mem_mb
                total_memory += mem_mb
            except psutil.NoSuchProcess:
                mem_mb = 0

            active_workers.append({
                "user_id": uid,
                "port": info.port,
                "is_vip": False,
                "uptime_seconds": time.time() - info.start_time,
                "idle_seconds": time.time() - info.last_access,
                "memory_mb": round(mem_mb, 2),
            })

    # 计算成本
    hours = stats["total_memory_mb_seconds"] / 3600
    cost = hours * config.COST_PER_MB_PER_HOUR

    return jsonify({
        "total_requests": stats["total_requests"],
        "cold_starts": stats["cold_starts"],
        "queue_waits": stats["queue_waits"],
        "queue_timeouts": stats["queue_timeouts"],
        "active_workers": len(active_workers),
        "vip_workers": len([w for w in active_workers if w["is_vip"]]),
        "free_workers": len([w for w in active_workers if not w["is_vip"]]),
        "free_pool_capacity": config.FREE_POOL_SIZE,
        "total_memory_mb": round(total_memory, 2),
        "estimated_cost_usd": round(cost, 4),
        "workers": active_workers,
    })


def monitor_loop():
    """后台监控线程：空闲回收 + 资源统计"""
    while True:
        time.sleep(1)

        now = time.time()
        to_kill = []

        # 统计 VIP Workers 内存（VIP 不回收）
        with vip_workers_lock:
            for uid, info in vip_workers.items():
                try:
                    proc = psutil.Process(info.process.pid)
                    mem_mb = proc.memory_info().rss / 1024 / 1024
                    stats["total_memory_mb_seconds"] += mem_mb
                except psutil.NoSuchProcess:
                    pass

        # 检查免费用户空闲超时
        with free_workers_lock:
            for uid, info in free_workers.items():
                try:
                    proc = psutil.Process(info.process.pid)
                    mem_mb = proc.memory_info().rss / 1024 / 1024
                    stats["total_memory_mb_seconds"] += mem_mb
                except psutil.NoSuchProcess:
                    pass

                # 检查空闲超时
                idle = now - info.last_access
                if idle > config.IDLE_TIMEOUT_SECONDS:
                    to_kill.append(uid)

        # 杀死空闲进程（释放资源池名额）
        for uid in to_kill:
            kill_free_worker(uid)


def warmup_vip():
    """预热 VIP 用户进程"""
    print(f"[Manager] Warming up VIP users: {config.VIP_USERS}")
    for uid in config.VIP_USERS:
        try:
            info = spawn_worker(uid, is_vip=True)
            with vip_workers_lock:
                vip_workers[uid] = info
        except Exception as e:
            print(f"[Manager] Failed to warm up {uid}: {e}")


def cleanup():
    """清理所有 Worker 进程"""
    print("[Manager] Cleaning up workers...")

    with vip_workers_lock:
        for uid, info in list(vip_workers.items()):
            info.process.terminate()
            try:
                info.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                info.process.kill()

    with free_workers_lock:
        for uid, info in list(free_workers.items()):
            info.process.terminate()
            try:
                info.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                info.process.kill()


def main():
    # 注册退出清理
    atexit.register(cleanup)

    print(f"[Manager] Resource pool config:")
    print(f"  - Max Workers: {config.MAX_WORKERS}")
    print(f"  - VIP Reserved: {config.VIP_RESERVED_WORKERS}")
    print(f"  - Free Pool Size: {config.FREE_POOL_SIZE}")
    print(f"  - Queue Timeout: {config.QUEUE_TIMEOUT_SECONDS}s")

    # 预热 VIP
    warmup_vip()

    # 启动监控线程
    monitor_thread = threading.Thread(target=monitor_loop, daemon=True)
    monitor_thread.start()

    print(f"[Manager] Starting on port {config.MANAGER_PORT}")

    # 禁用 Flask 日志
    import logging
    log = logging.getLogger('werkzeug')
    log.setLevel(logging.WARNING)

    app.run(host="0.0.0.0", port=config.MANAGER_PORT, threaded=True)


if __name__ == "__main__":
    main()
