Restaurant Management System
1. pip install mysql-connector-python
2. Make sure MySQL server is running (optional: if MySQL is not running at localhost:3306,
   the app automatically falls back to local SQLite in restaurant_db.sqlite3; pass --sqlite
   or --mysql to force a specific backend).
3. (optional) set MYSQL_PASSWORD env var (or MYSQL_HOST / MYSQL_PORT / MYSQL_USER),
   otherwise you'll be prompted when connecting to MySQL.
4. python restaurant_management.py
First run creates the database/tables and a default login: admin / admin123
-> change it from menu option 8 immediately.
