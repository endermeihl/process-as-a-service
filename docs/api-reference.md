# API 参考文档

## Manager API (Port 8080)

### GET/POST /api

用户数据读写接口。

**请求头：**

| Header | 必需 | 说明 |
|--------|------|------|
| `X-User-ID` | 是 | 用户标识符 |

#### GET - 读取用户数据

**请求：**
```bash
curl -H "X-User-ID: vip_1" http://localhost:8080/api
```

**响应 (200 OK)：**
```json
{
  "user": "vip_1",
  "data": {
    "key1": "value1",
    "key2": "value2"
  }
}
```

#### POST - 写入用户数据

**请求：**
```bash
curl -X POST \
  -H "X-User-ID: vip_1" \
  -H "Content-Type: application/json" \
  -d '{"key": "name", "value": "Alice"}' \
  http://localhost:8080/api
```

**请求体：**
```json
{
  "key": "name",
  "value": "Alice"
}
```

**响应 (200 OK)：**
```json
{
  "user": "vip_1",
  "status": "ok",
  "key": "name"
}
```

#### 错误响应

**400 Bad Request - 缺少用户 ID：**
```json
{
  "error": "Missing X-User-ID header"
}
```

**503 Service Unavailable - 排队超时：**
```json
{
  "error": "Service temporarily unavailable",
  "reason": "No available worker slots, please retry later",
  "queue_timeout": 30
}
```

**502 Bad Gateway - Worker 错误：**
```
Worker error: Connection refused
```

---

### GET /stats

获取系统运行状态和统计信息。

**请求：**
```bash
curl http://localhost:8080/stats
```

**响应 (200 OK)：**
```json
{
  "total_requests": 1500,
  "cold_starts": 45,
  "queue_waits": 120,
  "queue_timeouts": 8,
  "active_workers": 10,
  "vip_workers": 3,
  "free_workers": 7,
  "free_pool_capacity": 7,
  "total_memory_mb": 352.45,
  "estimated_cost_usd": 0.0456,
  "workers": [
    {
      "user_id": "vip_1",
      "port": 9000,
      "is_vip": true,
      "uptime_seconds": 3600.5,
      "idle_seconds": 2.3,
      "memory_mb": 35.12
    },
    {
      "user_id": "free_5",
      "port": 9005,
      "is_vip": false,
      "uptime_seconds": 45.2,
      "idle_seconds": 8.1,
      "memory_mb": 34.89
    }
  ]
}
```

**字段说明：**

| 字段 | 类型 | 说明 |
|------|------|------|
| `total_requests` | int | 总请求数 |
| `cold_starts` | int | 冷启动次数 |
| `queue_waits` | int | 排队等待次数 |
| `queue_timeouts` | int | 排队超时次数（503 错误） |
| `active_workers` | int | 当前活跃 Worker 数 |
| `vip_workers` | int | VIP Worker 数 |
| `free_workers` | int | 免费用户 Worker 数 |
| `free_pool_capacity` | int | 免费用户池容量上限 |
| `total_memory_mb` | float | 所有 Worker 总内存使用 |
| `estimated_cost_usd` | float | 预估成本（美元） |
| `workers` | array | Worker 详情列表 |

**Worker 详情字段：**

| 字段 | 类型 | 说明 |
|------|------|------|
| `user_id` | string | 用户标识符 |
| `port` | int | Worker 监听端口 |
| `is_vip` | bool | 是否 VIP 用户 |
| `uptime_seconds` | float | Worker 运行时间 |
| `idle_seconds` | float | 距离上次请求的空闲时间 |
| `memory_mb` | float | 内存使用量 (MB) |

---

## Monolith API (Port 8081)

### GET/POST /api

与 Manager API 功能相同，但所有用户共享单一进程。

**请求/响应格式同上。**

### GET /stats

获取 Monolith 统计信息。

**响应 (200 OK)：**
```json
{
  "total_requests": 500,
  "unique_users": 15,
  "memory_mb": 45.23
}
```

---

## Worker API (内部)

Worker 运行在动态端口（9000-9999），由 Manager 内部调用。

### GET /api

读取用户数据。

### POST /api

写入用户数据。

### GET /health

健康检查。

**响应：**
```json
{
  "status": "ok",
  "user": "vip_1"
}
```

---

## HTTP 状态码

| 状态码 | 含义 | 场景 |
|--------|------|------|
| 200 | 成功 | 正常请求 |
| 400 | 请求错误 | 缺少 X-User-ID |
| 502 | 网关错误 | Worker 不可用 |
| 503 | 服务不可用 | 排队超时 |

---

## 配置参数参考

| 参数 | 默认值 | 环境变量 | 说明 |
|------|--------|----------|------|
| `MANAGER_PORT` | 8080 | - | Manager 监听端口 |
| `MONOLITH_PORT` | 8081 | - | Monolith 监听端口 |
| `MAX_WORKERS` | 10 | - | 最大 Worker 数 |
| `VIP_USERS` | ["vip_1","vip_2","vip_3"] | - | VIP 用户列表 |
| `FREE_POOL_SIZE` | 7 | - | 免费用户池大小 |
| `QUEUE_TIMEOUT_SECONDS` | 30 | - | 排队超时 |
| `IDLE_TIMEOUT_SECONDS` | 10 | - | 空闲回收时间 |
| `COLD_START_DELAY` | 1.5 | - | 冷启动延迟 |
| `WORKER_PORT_MIN` | 9000 | - | Worker 端口起始 |
| `WORKER_PORT_MAX` | 9999 | - | Worker 端口结束 |
| `COST_PER_MB_PER_HOUR` | 0.01 | - | 成本系数 |

---

## 请求流程示例

### VIP 用户请求

```
Client                    Manager                   Worker (vip_1)
  │                          │                          │
  │  GET /api                │                          │
  │  X-User-ID: vip_1        │                          │
  │ ─────────────────────────►                          │
  │                          │                          │
  │                          │  (查找 VIP 池)            │
  │                          │  找到已预热 Worker        │
  │                          │                          │
  │                          │  GET /api                │
  │                          │ ─────────────────────────►
  │                          │                          │
  │                          │        200 OK            │
  │                          │ ◄─────────────────────────
  │                          │                          │
  │        200 OK            │                          │
  │ ◄─────────────────────────                          │
  │                          │                          │
```

### 免费用户首次请求（冷启动）

```
Client                    Manager                   Worker (new)
  │                          │
  │  GET /api                │
  │  X-User-ID: free_1       │
  │ ─────────────────────────►
  │                          │
  │                          │  (查找 Free 池)
  │                          │  未找到，尝试获取信号量
  │                          │  获取成功
  │                          │
  │                          │  spawn_worker()
  │                          │  ─────────────────────────► (创建进程)
  │                          │                          │
  │                          │  等待 READY 信号          │
  │                          │  (冷启动延迟 1.5s)        │
  │                          │                          │
  │                          │  READY:9003              │
  │                          │ ◄─────────────────────────
  │                          │                          │
  │                          │  GET /api                │
  │                          │ ─────────────────────────►
  │                          │                          │
  │                          │        200 OK            │
  │                          │ ◄─────────────────────────
  │                          │                          │
  │        200 OK            │                          │
  │ ◄─────────────────────────                          │
  │   (总延迟 ~1.5-2s)       │                          │
```

### 免费用户排队超时

```
Client                    Manager
  │                          │
  │  GET /api                │
  │  X-User-ID: free_99      │
  │ ─────────────────────────►
  │                          │
  │                          │  (查找 Free 池)
  │                          │  未找到
  │                          │  尝试获取信号量
  │                          │  (池已满，等待 30s)
  │                          │
  │                          │  ...等待中...
  │                          │
  │                          │  超时！
  │                          │
  │        503               │
  │ ◄─────────────────────────
  │   Service Unavailable    │
```
