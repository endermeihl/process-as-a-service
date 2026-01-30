"""POC 配置文件"""

# 服务端口
MANAGER_PORT = 8080
MONOLITH_PORT = 8081

# VIP 用户列表（启动时预热）
VIP_USERS = ["vip_1", "vip_2", "vip_3"]

# ========== 资源池配置 ==========
# 总 Worker 数量限制（类似 K8s 总 Pod 数）
MAX_WORKERS = 10

# VIP 保留 Worker 数（预热，专用）
VIP_RESERVED_WORKERS = len(VIP_USERS)  # = 3

# 免费用户共享池大小
FREE_POOL_SIZE = MAX_WORKERS - VIP_RESERVED_WORKERS  # = 7

# 排队超时（秒）- 免费用户等待可用 Worker 的最大时间
QUEUE_TIMEOUT_SECONDS = 30

# 进程管理
IDLE_TIMEOUT_SECONDS = 10  # 空闲超时，超时后杀死进程
COLD_START_DELAY = 1.5     # 模拟冷启动延迟（秒）

# Worker 端口范围
WORKER_PORT_MIN = 9000
WORKER_PORT_MAX = 9999

# 成本模型
COST_PER_MB_PER_HOUR = 0.01  # $/MB/hour

# 数据目录
DATA_DIR = "./data"
