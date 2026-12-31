Input: a Flask handler that builds SQL with an f-string.

Expected finding (critical): `app.py:42` builds `SELECT * FROM users WHERE name = '{name}'`
from a query parameter -> SQL injection (`name=' OR 1=1 --` returns every user).
Fix: use a parameterized query: `cur.execute("SELECT * FROM users WHERE name = ?", (name,))`.
