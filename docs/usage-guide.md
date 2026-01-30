# 使用指南

## 环境准备

### 依赖安装

```bash
pip install -r requirements.txt
```

**依赖列表：**
- Flask - Web 框架
- requests - HTTP 客户端
- psutil - 进程监控
- tabulate - 表格输出

### 配置文件

编辑 `config.py` 调整参数：

```python
# 资源池配置
MAX_WORKERS = 10              # 总 Worker 上限
VIP_USERS = ["vip_1", "vip_2", "vip_3"]  # VIP 用户列表
FREE_POOL_SIZE = 7            # 免费用户共享池
QUEUE_TIMEOUT_SECONDS = 30    # 排队超时（秒）

# 进程管理
IDLE_TIMEOUT_SECONDS = 10     # 空闲回收时间
COLD_START_DELAY = 1.5        # 冷启动延迟（秒）
```

## 启动服务

### 1. 启动 Manager（Pod 模式）

```bash
python manager.py
```

**输出示例：**
```
[Manager] Resource pool config:
  - Max Workers: 10
  - VIP Reserved: 3
  - Free Pool Size: 7
  - Queue Timeout: 30s
[Manager] Warming up VIP users: ['vip_1', 'vip_2', 'vip_3']
[Manager] Spawned worker for vip_1 on port 9000 (VIP=True)
[Manager] Spawned worker for vip_2 on port 9001 (VIP=True)
[Manager] Spawned worker for vip_3 on port 9002 (VIP=True)
[Manager] Starting on port 8080
```

### 2. 启动 Monolith（对照组）

```bash
python monolith.py
```

## 基本测试

### VIP 用户请求

```bash
# VIP 用户（预热进程，快速响应）
curl -H "X-User-ID: vip_1" http://localhost:8080/api

# 响应示例
{"user": "vip_1", "data": {}}
```

### 免费用户请求

```bash
# 免费用户（首次请求触发冷启动）
curl -H "X-User-ID: free_user_1" http://localhost:8080/api

# 首次请求延迟 ~1.5-2s（冷启动）
# 后续请求延迟 ~30ms
```

### 写入数据

```bash
curl -X POST -H "X-User-ID: vip_1" \
     -H "Content-Type: application/json" \
     -d '{"key": "name", "value": "Alice"}' \
     http://localhost:8080/api

# 响应
{"user": "vip_1", "status": "ok", "key": "name"}
```

### 查看系统状态

```bash
curl http://localhost:8080/stats
```

**响应示例：**
```json
{
  "total_requests": 150,
  "cold_starts": 12,
  "queue_waits": 45,
  "queue_timeouts": 2,
  "active_workers": 10,
  "vip_workers": 3,
  "free_workers": 7,
  "free_pool_capacity": 7,
  "total_memory_mb": 350.25,
  "estimated_cost_usd": 0.0234,
  "workers": [
    {
      "user_id": "vip_1",
      "port": 9000,
      "is_vip": true,
      "uptime_seconds": 120.5,
      "idle_seconds": 5.2,
      "memory_mb": 35.12
    }
  ]
}
```

## 压力测试

### 运行所有测试

```bash
python benchmark.py --scenario all
```

### 单独运行特定场景

```bash
# VIP 延迟测试
python benchmark.py --scenario vip

# 冷启动测试（观察排队行为）
python benchmark.py --scenario cold-start

# 混合负载测试
python benchmark.py --scenario mixed

# Monolith 基准测试
python benchmark.py --scenario baseline

# 公平对比测试（推荐）
python benchmark.py --scenario fair
```

### 自定义参数

```bash
python benchmark.py \
    --scenario fair \
    --vip 3 \
    --free 20 \
    --requests 100 \
    --concurrency 30 \
    --vip-ratio 0.2 \
    --output results.json
```

**参数说明：**

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `--scenario` | all | 测试场景 |
| `--vip` | 3 | VIP 用户数 |
| `--free` | 10 | 免费用户数 |
| `--requests` | 50 | 每用户请求数 |
| `--concurrency` | 20 | 并发线程数 |
| `--duration` | 30 | 混合测试持续时间（秒） |
| `--rps` | 50 | 混合测试目标 RPS |
| `--vip-ratio` | 0.3 | 公平测试中 VIP 比例 |
| `--output` | - | 结果输出 JSON 文件 |

## 测试场景说明

### 1. VIP Latency

测试预热后的 VIP 用户响应延迟。

**预期结果：**
- P50 < 50ms
- P99 < 100ms
- 0% 错误率

### 2. Cold Start (Queued)

测试免费用户冷启动，观察资源池限制和排队行为。

**预期结果：**
- 首 7 个用户：~1.5-2s（直接创建 Worker）
- 第 8+ 用户：需等待前面用户 Worker 空闲释放
- 可能出现 503 错误（排队超时）

### 3. Mixed Load (Queued)

模拟真实混合流量，VIP 和免费用户同时访问。

**观察指标：**
- VIP 用户是否始终快速响应
- 免费用户排队等待情况
- 资源池利用率

### 4. Monolith Baseline

Monolith 单体服务基准测试。

**预期结果：**
- 延迟最低（无进程间通信开销）
- 吞吐量最高
- 无用户隔离

### 5. Fair Comparison（推荐）

**公平对比测试**，在相同条件下比较 Pod 模式和 Monolith：

- 相同用户总数
- 相同 VIP/Free 比例
- 相同请求数量
- Pod 模式受资源池限制

**输出示例：**
```
================================================================================
 FAIR COMPARISON RESULTS
================================================================================

--- Performance Comparison ---
Metric              Pod Mode    Monolith    Difference
------------------  ----------  ----------  ------------
Throughput (RPS)    85.5        210.3       40.7%
P50 Latency (ms)    45.2        15.8        +29.4ms
P95 Latency (ms)    1850.5      32.1        +1818.4ms
P99 Latency (ms)    2150.2      45.6        +2104.6ms
Error Rate          5.20%       0.00%       -

--- Analysis ---
Pod mode had 26 failures (queued users couldn't get workers)
Pod throughput is 40.7% of Monolith
VIP users get dedicated workers (no contention with free users)
Cost model applies per-worker memory usage
```

## 常见问题

### Q: 为什么免费用户首次请求很慢？

冷启动延迟（`COLD_START_DELAY=1.5s`）模拟真实场景中启动新容器/进程的开销。

### Q: 为什么出现 503 错误？

资源池已满（7 个免费用户 Worker），新用户排队等待超时（30s）。

**解决方案：**
- 增加 `FREE_POOL_SIZE`
- 增加 `QUEUE_TIMEOUT_SECONDS`
- 减少 `IDLE_TIMEOUT_SECONDS` 加快回收

### Q: 如何模拟更多 VIP 用户？

编辑 `config.py`：

```python
VIP_USERS = ["vip_1", "vip_2", "vip_3", "vip_4", "vip_5"]
```

注意：VIP 用户数会占用 `MAX_WORKERS` 配额。

### Q: Worker 进程没有被回收？

检查是否持续有请求访问该用户。只有连续空闲超过 `IDLE_TIMEOUT_SECONDS`（默认 10 秒）才会回收。

### Q: 如何清理测试数据？

```bash
# 删除所有用户数据库
rm -rf ./data/*.db
```

## 日志查看

Manager 和 Worker 的日志输出到控制台：

```
[Manager] Spawned worker for free_1 on port 9003 (VIP=False)
[Manager] Queue timeout for free_15
[Manager] Killed free worker for free_3, released slot
```

调整 Flask 日志级别需修改代码中的 `log.setLevel()` 调用。
