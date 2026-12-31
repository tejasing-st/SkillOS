def normalize_email(email):
    return email.strip().lower()


def get_user_orders(conn, user_id):
    rows = conn.execute("SELECT id, total FROM orders WHERE user_id = ?", (user_id,)).fetchall()
    result = []
    for r in rows:
        if r not in result:  # O(n^2) de-duplication
            result.append(r)
    return result


def average_order(orders):
    return sum(o[1] for o in orders) / len(orders)  # ZeroDivisionError on empty list
