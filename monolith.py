"""
Monolith.py - 对照组
传统多租户单体架构，所有用户共享一个进程和数据库
"""
import os
import sqlite3
import time

from flask import Flask, jsonify, request

import config

app = Flask(__name__)

# 共享数据库连接
db_conn = None


def init_db() -> sqlite3.Connection:
    """初始化共享数据库"""
    os.makedirs(config.DATA_DIR, exist_ok=True)
    db_path = os.path.join(config.DATA_DIR, "monolith.db")
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS user_data (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tenant_id TEXT,
            key TEXT,
            value TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(tenant_id, key)
        )
    """)
    conn.commit()
    return conn


@app.route("/api", methods=["GET", "POST"])
def api():
    """多租户 API"""
    user_id = request.headers.get("X-User-ID")
    if not user_id:
        return jsonify({"error": "Missing X-User-ID header"}), 400

    if request.method == "GET":
        cursor = db_conn.execute(
            "SELECT key, value FROM user_data WHERE tenant_id = ?",
            (user_id,)
        )
        data = {row[0]: row[1] for row in cursor.fetchall()}
        return jsonify({"user": user_id, "data": data})

    elif request.method == "POST":
        key = request.json.get("key", "default")
        value = request.json.get("value", str(time.time()))
        db_conn.execute(
            "INSERT OR REPLACE INTO user_data (tenant_id, key, value) VALUES (?, ?, ?)",
            (user_id, key, value)
        )
        db_conn.commit()
        return jsonify({"user": user_id, "status": "ok", "key": key})


@app.route("/health")
def health():
    """健康检查"""
    return jsonify({"status": "ok", "type": "monolith"})


def main():
    global db_conn

    db_conn = init_db()

    print(f"[Monolith] Starting on port {config.MONOLITH_PORT}")

    # 禁用 Flask 日志
    import logging
    log = logging.getLogger('werkzeug')
    log.setLevel(logging.WARNING)

    app.run(host="0.0.0.0", port=config.MONOLITH_PORT, threaded=True)


if __name__ == "__main__":
    main()
