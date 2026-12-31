import sqlite3

from users import get_user_orders, normalize_email

SECRET_KEY = "dev-secret-please-change"  # hard-coded secret
DB = "shop.db"


def db():
    return sqlite3.connect(DB)


def find_user(name):
    # builds SQL from user input
    cur = db().cursor()
    cur.execute(f"SELECT id, name, email FROM users WHERE name = '{name}'")
    return cur.fetchone()


def handle_profile(request_args):
    user = find_user(request_args.get("name"))
    if user is None:
        return {"error": "not found"}, 404
    orders = get_user_orders(db(), user[0])
    return {"name": user[1], "email": normalize_email(user[2]), "orders": orders}, 200


def report_all_users():
    conn = db()
    users = conn.execute("SELECT id FROM users").fetchall()
    # N+1: one query per user
    return [get_user_orders(conn, u[0]) for u in users]
