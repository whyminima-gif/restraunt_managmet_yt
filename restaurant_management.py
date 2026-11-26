"""Restaurant Management System - Python + MySQL (with SQLite fallback)."""
import argparse
import getpass
import hashlib
import os
import socket
import sqlite3
import sys
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

import mysql.connector

GST_RATE = Decimal("0.05")
MAX_PRICE = Decimal("999999.99")
MAX_ORDER_TOTAL = Decimal("99999999.99")
DB_NAME = "restaurant_db"
SQLITE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "restaurant_db.sqlite3")
DB_ERRORS = (mysql.connector.Error, sqlite3.Error)
INTEGRITY_ERRORS = (mysql.connector.IntegrityError, sqlite3.IntegrityError)

db = None  # global connection, set in connect()
db_backend = None  # "mysql" or "sqlite"


# ---------------------------------------------------------------- sqlite adapter
class _SQLiteCursor:
    """Thin DB-API wrapper adapting %s placeholders and Decimal/date params for sqlite3."""

    def __init__(self, raw_cursor):
        self._cur = raw_cursor

    @staticmethod
    def _adapt_params(params):
        if params is None:
            return ()
        adapted = []
        for val in params:
            if isinstance(val, Decimal):
                adapted.append(str(val))
            elif isinstance(val, (date, datetime)):
                adapted.append(val.isoformat(sep=" ") if isinstance(val, datetime) else val.isoformat())
            else:
                adapted.append(val)
        return tuple(adapted)

    def execute(self, query, params=None):
        sql = query.replace("%s", "?")
        if params is None:
            self._cur.execute(sql)
        else:
            self._cur.execute(sql, self._adapt_params(params))

    def executemany(self, query, seq_of_params):
        sql = query.replace("%s", "?")
        self._cur.executemany(sql, [self._adapt_params(p) for p in seq_of_params])

    @property
    def lastrowid(self):
        return self._cur.lastrowid

    def fetchone(self):
        return self._cur.fetchone()

    def fetchall(self):
        return self._cur.fetchall()

    def close(self):
        self._cur.close()


class _SQLiteConnection:
    """Thin sqlite3 connection wrapper matching mysql-connector interface used here."""

    def __init__(self, path):
        self._conn = sqlite3.connect(path)
        self._conn.execute("PRAGMA foreign_keys = ON")

    def cursor(self):
        return _SQLiteCursor(self._conn.cursor())

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()


# ---------------------------------------------------------------- setup
def _mysql_reachable(host, port, timeout=1.0):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _init_mysql(host, port, user, password):
    conn = mysql.connector.connect(host=host, port=port, user=user, password=password)
    cur = conn.cursor()
    try:
        cur.execute(f"CREATE DATABASE IF NOT EXISTS {DB_NAME}")
        cur.execute(f"USE {DB_NAME}")
        cur.execute("""CREATE TABLE IF NOT EXISTS admin (
            username VARCHAR(30) PRIMARY KEY, password_hash CHAR(64) NOT NULL)""")
        cur.execute("""CREATE TABLE IF NOT EXISTS menu (
            item_id INT AUTO_INCREMENT PRIMARY KEY,
            name VARCHAR(50) NOT NULL UNIQUE,
            category VARCHAR(30) NOT NULL,
            price DECIMAL(8,2) NOT NULL CHECK (price > 0),
            available BOOLEAN NOT NULL DEFAULT 1)""")
        cur.execute("""CREATE TABLE IF NOT EXISTS orders (
            order_id INT AUTO_INCREMENT PRIMARY KEY,
            table_no INT NOT NULL CHECK (table_no > 0),
            order_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            subtotal DECIMAL(10,2) NOT NULL,
            gst DECIMAL(10,2) NOT NULL,
            total DECIMAL(10,2) NOT NULL)""")
        cur.execute("""CREATE TABLE IF NOT EXISTS order_items (
            id INT AUTO_INCREMENT PRIMARY KEY,
            order_id INT NOT NULL,
            item_id INT NULL,
            item_name VARCHAR(50) NOT NULL,
            qty INT NOT NULL CHECK (qty > 0),
            price DECIMAL(8,2) NOT NULL,
            FOREIGN KEY (order_id) REFERENCES orders(order_id) ON DELETE CASCADE,
            FOREIGN KEY (item_id) REFERENCES menu(item_id) ON DELETE SET NULL)""")
        cur.execute("SELECT COUNT(*) FROM admin")
        if cur.fetchone()[0] == 0:  # first run: default admin, CHANGE THIS
            cur.execute("INSERT INTO admin VALUES (%s, %s)", ("admin", hash_pw("admin123")))
        conn.commit()
    finally:
        cur.close()
    return conn


def _init_sqlite(path=SQLITE_PATH):
    conn = _SQLiteConnection(path)
    cur = conn.cursor()
    try:
        cur.execute("""CREATE TABLE IF NOT EXISTS admin (
            username TEXT PRIMARY KEY,
            password_hash TEXT NOT NULL)""")
        cur.execute("""CREATE TABLE IF NOT EXISTS menu (
            item_id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE COLLATE NOCASE,
            category TEXT NOT NULL,
            price NUMERIC NOT NULL CHECK (price > 0),
            available INTEGER NOT NULL DEFAULT 1)""")
        cur.execute("""CREATE TABLE IF NOT EXISTS orders (
            order_id INTEGER PRIMARY KEY AUTOINCREMENT,
            table_no INTEGER NOT NULL CHECK (table_no > 0),
            order_time TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
            subtotal NUMERIC NOT NULL,
            gst NUMERIC NOT NULL,
            total NUMERIC NOT NULL)""")
        cur.execute("""CREATE TABLE IF NOT EXISTS order_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id INTEGER NOT NULL,
            item_id INTEGER NULL,
            item_name TEXT NOT NULL,
            qty INTEGER NOT NULL CHECK (qty > 0),
            price NUMERIC NOT NULL,
            FOREIGN KEY (order_id) REFERENCES orders(order_id) ON DELETE CASCADE,
            FOREIGN KEY (item_id) REFERENCES menu(item_id) ON DELETE SET NULL)""")
        cur.execute("SELECT COUNT(*) FROM admin")
        if cur.fetchone()[0] == 0:  # first run: default admin, CHANGE THIS
            cur.execute("INSERT INTO admin VALUES (%s, %s)", ("admin", hash_pw("admin123")))
        conn.commit()
    finally:
        cur.close()
    return conn


def connect(backend=None, sqlite_path=SQLITE_PATH):
    global db, db_backend
    mode = (backend or os.environ.get("DB_BACKEND") or "auto").strip().lower()
    if mode not in ("auto", "mysql", "sqlite"):
        raise ValueError(f"Unsupported DB backend: {mode}")

    if mode == "sqlite":
        db = _init_sqlite(sqlite_path)
        db_backend = "sqlite"
        print(f"Connected to local SQLite database: {sqlite_path}\n")
        return

    host = os.environ.get("MYSQL_HOST", "localhost")
    port = int(os.environ.get("MYSQL_PORT", "3306"))
    user = os.environ.get("MYSQL_USER", "root")

    if mode == "auto" and not _mysql_reachable(host, port):
        print(f"[!] MySQL server not reachable at {host}:{port}. Using local SQLite ({os.path.basename(sqlite_path)}).\n")
        db = _init_sqlite(sqlite_path)
        db_backend = "sqlite"
        return

    pwd = os.environ["MYSQL_PASSWORD"] if "MYSQL_PASSWORD" in os.environ else _read_input("MySQL root password: ", secret=True)
    try:
        db = _init_mysql(host, port, user, pwd)
        db_backend = "mysql"
    except mysql.connector.Error as e:
        # Only fall back when the server cannot be reached; surface auth/permission errors directly.
        if mode == "auto" and e.errno in (2002, 2003, 2005, 2006, 2013):
            print(f"[!] MySQL unavailable ({e}). Using local SQLite ({os.path.basename(sqlite_path)}).\n")
            db = _init_sqlite(sqlite_path)
            db_backend = "sqlite"
            return
        raise


def hash_pw(pw):
    return hashlib.sha256(pw.encode()).hexdigest()


def _to_decimal(val):
    return Decimal(str(val)).quantize(Decimal("0.01"))


def _truncate(text, width):
    if len(text) <= width:
        return text
    return text[: max(0, width - 2)] + ".."


# ---------------------------------------------------------------- input helpers
def _read_password_masked(prompt):
    """Read password on Windows console with '*' feedback; handles extended keys cleanly."""
    import msvcrt

    sys.stdout.write(prompt)
    sys.stdout.flush()
    chars = []
    while True:
        ch = msvcrt.getwch()
        if ch in ("\r", "\n"):
            sys.stdout.write("\n")
            sys.stdout.flush()
            return "".join(chars)
        if ch == "\x03":
            sys.stdout.write("\n")
            raise KeyboardInterrupt
        if ch in ("\x04", "\x1a"):
            sys.stdout.write("\n")
            raise EOFError
        if ch in ("\x00", "\xe0"):
            msvcrt.getwch()  # discard arrow/function key scan code
            continue
        if ch == "\b":
            if chars:
                chars.pop()
                sys.stdout.write("\b \b")
                sys.stdout.flush()
            continue
        chars.append(ch)
        sys.stdout.write("*")
        sys.stdout.flush()


def _read_input(prompt, secret=False):
    try:
        if secret and sys.stdin.isatty():
            if os.name == "nt":
                return _read_password_masked(prompt)
            return getpass.getpass(prompt)
        return input(prompt)
    except EOFError:
        raise SystemExit("\nInput closed. Exiting.")


def ask_text(prompt, max_len=None):
    while True:
        v = _read_input(prompt).strip()
        if not v:
            print("Input cannot be empty.")
            continue
        if max_len is not None and len(v) > max_len:
            print(f"Input too long (max {max_len} characters).")
            continue
        return v


def ask_int(prompt, minimum=None, maximum=None):
    while True:
        try:
            v = int(_read_input(prompt).strip())
            if minimum is not None and v < minimum:
                print(f"Enter a number >= {minimum}.")
                continue
            if maximum is not None and v > maximum:
                print(f"Enter a number <= {maximum}.")
                continue
            return v
        except ValueError:
            print("Enter a valid whole number.")


def ask_price(prompt):
    while True:
        raw = _read_input(prompt).strip()
        try:
            v = Decimal(raw)
            if not v.is_finite():
                print("Enter a valid price, e.g. 149.50")
                continue
            v = v.quantize(Decimal("0.01"))
            if v <= 0:
                print("Price must be greater than 0.")
                continue
            if v > MAX_PRICE:
                print(f"Price must be <= {MAX_PRICE}.")
                continue
            return v
        except InvalidOperation:
            print("Enter a valid price, e.g. 149.50")


def line(ch="=", n=64):
    print(ch * n)


# ---------------------------------------------------------------- auth
def login():
    cur = db.cursor()
    try:
        for _ in range(3):
            user = ask_text("Username : ", max_len=30)
            pw = _read_input("Password : ", secret=True)
            cur.execute("SELECT 1 FROM admin WHERE username=%s AND password_hash=%s",
                        (user, hash_pw(pw)))
            if cur.fetchone():
                print(f"\nWelcome, {user}!\n")
                return True
            print("Incorrect username or password.\n")
        print("Too many failed attempts.")
        return False
    finally:
        cur.close()


def change_password():
    cur = db.cursor()
    try:
        user = ask_text("Username : ", max_len=30)
        old = _read_input("Current password : ", secret=True)
        cur.execute("SELECT 1 FROM admin WHERE username=%s AND password_hash=%s",
                    (user, hash_pw(old)))
        if not cur.fetchone():
            print("Incorrect credentials.")
            return
        new = _read_input("New password (min 6 chars) : ", secret=True)
        if len(new) < 6 or not new.strip():
            print("Password must be at least 6 non-space characters.")
            return
        confirm = _read_input("Confirm new password : ", secret=True)
        if new != confirm:
            print("Passwords do not match.")
            return
        cur.execute("UPDATE admin SET password_hash=%s WHERE username=%s",
                    (hash_pw(new), user))
        db.commit()
        print("Password changed.")
    except DB_ERRORS as e:
        db.rollback()
        print("Could not change password:", e)
    finally:
        cur.close()


# ---------------------------------------------------------------- menu management
def show_menu(only_available=False):
    cur = db.cursor()
    try:
        q = "SELECT item_id, name, category, price, available FROM menu"
        if only_available:
            q += " WHERE available=1"
        cur.execute(q + " ORDER BY category, name")
        rows = cur.fetchall()
    finally:
        cur.close()
    line()
    print(f"{'ID':<5} {'NAME':<24} {'CATEGORY':<14} {'PRICE':>9}  STATUS")
    for i, n, c, p, a in rows:
        price_str = f"{_to_decimal(p):.2f}"
        print(f"{i:<5} {_truncate(n, 24):<24} {_truncate(c, 14):<14} {price_str:>9}  "
              f"{'Available' if a else 'Unavailable'}")
    if not rows:
        print("(menu is empty)")
    line()
    return rows


def add_item():
    name = ask_text("Item name : ", max_len=50)
    cat = ask_text("Category (Starter/Main/Dessert/Drink...) : ", max_len=30)
    price = ask_price("Price : ")
    cur = db.cursor()
    try:
        cur.execute("INSERT INTO menu (name, category, price) VALUES (%s,%s,%s)",
                    (name, cat, price))
        db.commit()
        print("Item added.")
    except INTEGRITY_ERRORS:
        db.rollback()
        print("An item with that name already exists.")
    except DB_ERRORS as e:
        db.rollback()
        print("Could not add item:", e)
    finally:
        cur.close()


def item_exists(item_id):
    cur = db.cursor()
    try:
        cur.execute("SELECT 1 FROM menu WHERE item_id=%s", (item_id,))
        return cur.fetchone() is not None
    finally:
        cur.close()


def update_item():
    if not show_menu():
        return
    iid = ask_int("Item ID to modify : ", 1)
    if not item_exists(iid):
        print("No such item.")
        return
    print("1. Change price\n2. Toggle availability\n3. Back")
    ch = ask_int("Choice : ", 1, 3)
    if ch == 3:
        return
    cur = db.cursor()
    try:
        if ch == 1:
            cur.execute("UPDATE menu SET price=%s WHERE item_id=%s", (ask_price("New price : "), iid))
            print("Price updated.")
        elif ch == 2:
            cur.execute("UPDATE menu SET available = NOT available WHERE item_id=%s", (iid,))
            print("Availability toggled.")
        db.commit()
    except DB_ERRORS as e:
        db.rollback()
        print("Could not update item:", e)
    finally:
        cur.close()


def delete_item():
    if not show_menu():
        return
    iid = ask_int("Item ID to delete : ", 1)
    if not item_exists(iid):
        print("No such item.")
        return
    if _read_input("Confirm delete? [y/n] : ").strip().lower() != "y":
        print("Cancelled.")
        return
    cur = db.cursor()
    try:
        cur.execute("DELETE FROM menu WHERE item_id=%s", (iid,))
        db.commit()
        print("Item deleted (past bills are unaffected).")
    except DB_ERRORS as e:
        db.rollback()
        print("Could not delete item:", e)
    finally:
        cur.close()


# ---------------------------------------------------------------- orders & billing
def print_bill(order_id):
    cur = db.cursor()
    try:
        cur.execute("SELECT table_no, order_time, subtotal, gst, total FROM orders WHERE order_id=%s",
                    (order_id,))
        head = cur.fetchone()
        if not head:
            print("No such order.")
            return
        cur.execute("SELECT item_name, qty, price FROM order_items WHERE order_id=%s", (order_id,))
        items = cur.fetchall()
    finally:
        cur.close()
    table, when, sub, gst, total = head
    if isinstance(when, str):
        when = datetime.fromisoformat(when)
    line()
    print("RESTAURANT BILL".center(64))
    print(f"Order #{order_id}   Table {table}   {when:%Y-%m-%d %H:%M}")
    line("-")
    print(f"{'ITEM':<25} {'QTY':>5} {'RATE':>10} {'AMOUNT':>12}")
    for n, q, p in items:
        rate = _to_decimal(p)
        amount = rate * q
        print(f"{_truncate(n, 25):<25} {q:>5} {rate:>10.2f} {amount:>12.2f}")
    line("-")
    print(f"{'Subtotal':<43}{_to_decimal(sub):>12.2f}")
    print(f"{'GST (5%)':<43}{_to_decimal(gst):>12.2f}")
    print(f"{'TOTAL':<43}{_to_decimal(total):>12.2f}")
    line()


def new_order():
    rows = show_menu(only_available=True)
    if not rows:
        return
    menu = {r[0]: r for r in rows}
    table = ask_int("Table number : ", 1)
    cart = {}  # item_id -> qty
    print("Enter item ID and quantity. Enter 0 as ID to finish.")
    while True:
        iid = ask_int("Item ID : ", 0)
        if iid == 0:
            break
        if iid not in menu:
            print("Not on the available menu.")
            continue
        qty = ask_int("Quantity : ", 1, 10000)
        cart[iid] = cart.get(iid, 0) + qty
    if not cart:
        print("Empty order cancelled.")
        return
    subtotal = sum((_to_decimal(menu[i][3]) * q for i, q in cart.items()), Decimal("0.00"))
    gst = (subtotal * GST_RATE).quantize(Decimal("0.01"))
    total = subtotal + gst
    if total > MAX_ORDER_TOTAL:
        print(f"Order total exceeds maximum allowed ({MAX_ORDER_TOTAL}). Order cancelled.")
        return
    cur = db.cursor()
    try:
        cur.execute("INSERT INTO orders (table_no, subtotal, gst, total) VALUES (%s,%s,%s,%s)",
                    (table, subtotal, gst, total))
        oid = cur.lastrowid
        cur.executemany(
            "INSERT INTO order_items (order_id, item_id, item_name, qty, price) VALUES (%s,%s,%s,%s,%s)",
            [(oid, i, menu[i][1], q, _to_decimal(menu[i][3])) for i, q in cart.items()])
        db.commit()  # order + items saved together or not at all
    except Exception as e:
        db.rollback()
        print("Order failed, nothing saved:", e)
        return
    finally:
        cur.close()
    print_bill(oid)


def find_order():
    print_bill(ask_int("Order ID : ", 1))


def todays_report():
    today_str = date.today().isoformat()
    cur = db.cursor()
    try:
        cur.execute("SELECT COUNT(*), COALESCE(SUM(total),0) FROM orders WHERE DATE(order_time)=%s",
                    (today_str,))
        n, rev = cur.fetchone()
        cur.execute("""SELECT oi.item_name, SUM(oi.qty) AS q FROM order_items oi
                       JOIN orders o ON o.order_id=oi.order_id
                       WHERE DATE(o.order_time)=%s
                       GROUP BY oi.item_name ORDER BY q DESC LIMIT 5""",
                    (today_str,))
        top = cur.fetchall()
    finally:
        cur.close()
    line()
    print("TODAY'S SALES REPORT".center(64))
    print(f"Orders: {n}    Revenue (incl. GST): {_to_decimal(rev):.2f}")
    print("Top sellers:")
    for name, q in top:
        print(f"  {name:<25}{int(q)} sold")
    if not top:
        print("  (no sales yet)")
    line()


# ---------------------------------------------------------------- main
def main_menu():
    options = {
        1: ("Take New Order", new_order),
        2: ("View Menu", show_menu),
        3: ("Add Menu Item", add_item),
        4: ("Modify Menu Item", update_item),
        5: ("Delete Menu Item", delete_item),
        6: ("Find Bill by Order ID", find_order),
        7: ("Today's Sales Report", todays_report),
        8: ("Change Admin Password", change_password),
        9: ("Exit", None),
    }
    while True:
        print("\n" + "*" * 50)
        print("MAIN MENU".center(50))
        for k, (label, _) in options.items():
            print(f"{k}. {label}")
        print("*" * 50)
        ch = ask_int("Enter your choice : ")
        if ch == 9:
            print("\nTHANK YOU! HAVE A NICE DAY!\n")
            break
        if ch in options:
            options[ch][1]()
        else:
            print("Please enter a choice between 1 and 9.")


def welcome():
    print("*" * 50)
    print("\n" + "RESTAURANT MANAGEMENT SYSTEM".center(50) + "\n")
    print("*" * 50 + "\n")


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Restaurant Management System")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--sqlite", action="store_true", help="Force local SQLite database")
    group.add_argument("--mysql", action="store_true", help="Require MySQL server")
    return parser.parse_args(argv)


if __name__ == "__main__":
    args = parse_args()
    backend = "sqlite" if args.sqlite else ("mysql" if args.mysql else None)
    welcome()
    try:
        connect(backend=backend)
        if login():
            main_menu()
    except mysql.connector.Error as e:
        raise SystemExit(f"Could not connect to MySQL: {e}")
    except KeyboardInterrupt:
        print("\nInterrupted. Exiting.")
    finally:
        if db is not None:
            db.close()
