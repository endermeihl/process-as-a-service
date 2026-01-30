"""
Worker.py - 算力单元
每个 Worker 服务单一用户，拥有独立的 SQLite 数据库
"""
import argparse
import os
import signal
import sqlite3
import sys
import time

from flask import Flask, jsonify, request

import config

app = Flask(__name__)

# 全局变量
user_id = None
db_conn = None


def init_db(uid: str) -> sqlite3.Connection:
    """初始化用户专属数据库"""
    os.makedirs(config.DATA_DIR, exist_ok=True)
    db_path = os.path.join(config.DATA_DIR, f"{uid}.db")
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS user_data (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            key TEXT UNIQUE,
            value TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.commit()
    return conn


@app.route("/api", methods=["GET", "POST"])
def api():
    """用户 API：读写数据"""
    global db_conn

    if request.method == "GET":
        cursor = db_conn.execute("SELECT key, value FROM user_data")
        data = {row[0]: row[1] for row in cursor.fetchall()}
        return jsonify({"user": user_id, "data": data})

    elif request.method == "POST":
        key = request.json.get("key", "default")
        value = request.json.get("value", str(time.time()))
        db_conn.execute(
            "INSERT OR REPLACE INTO user_data (key, value) VALUES (?, ?)",
            (key, value)
        )
        db_conn.commit()
        return jsonify({"user": user_id, "status": "ok", "key": key})


@app.route("/health")
def health():
    """健康检查"""
    return jsonify({"status": "ok", "user": user_id})


def graceful_shutdown(signum, frame):
    """优雅关闭"""
    print(f"[Worker {user_id}] Shutting down...", file=sys.stderr)
    if db_conn:
        db_conn.close()
    sys.exit(0)


def main():
    global user_id, db_conn

    parser = argparse.ArgumentParser(description="Worker - 算力单元")
    parser.add_argument("--user", required=True, help="用户 ID")
    parser.add_argument("--port", type=int, required=True, help="监听端口")
    args = parser.parse_args()

    user_id = args.user

    # 模拟冷启动延迟
    time.sleep(config.COLD_START_DELAY)

    # 初始化数据库
    db_conn = init_db(user_id)

    # 注册信号处理
    signal.signal(signal.SIGTERM, graceful_shutdown)
    signal.signal(signal.SIGINT, graceful_shutdown)

    # 输出就绪信号（Manager 会读取）
    print(f"READY:{args.port}", flush=True)

    # 启动 Flask（禁用日志减少噪音）
    import logging
    log = logging.getLogger('werkzeug')
    log.setLevel(logging.ERROR)

    app.run(host="127.0.0.1", port=args.port, threaded=True)


if __name__ == "__main__":
    main()
