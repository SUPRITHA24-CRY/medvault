"""One-step local start: asks for the MySQL password once, sets up the database, runs the app."""
import getpass
import os
import re
import secrets
import sys
import threading
import webbrowser

import mysql.connector

import app as medvault  # also loads .env if it exists

HERE = os.path.dirname(os.path.abspath(__file__))


def server_connect():
    cfg = medvault.get_db_config()
    cfg.pop("database")
    return mysql.connector.connect(**cfg)


def connect_asking_password():
    env_path = os.path.join(HERE, ".env")
    ask = not os.path.exists(env_path)
    while True:
        if ask:
            os.environ["MYSQL_PASSWORD"] = getpass.getpass("MySQL password for user 'root' (typing stays hidden): ")
        try:
            conn = server_connect()
            break
        except mysql.connector.Error as e:
            if e.errno != 1045:  # anything other than a wrong password
                sys.exit(f"Cannot reach MySQL: {e}\nStart the MySQL service, then run this again.")
            print("Wrong password, try again.")
            ask = True
    if ask:
        save_env(env_path)
    return conn


def save_env(path):
    source = path if os.path.exists(path) else os.path.join(HERE, ".env.example")
    with open(source, encoding="utf-8") as fh:
        text = fh.read()
    values = {"MYSQL_PASSWORD": os.environ["MYSQL_PASSWORD"]}
    if source != path:
        values["SECRET_KEY"] = secrets.token_hex(32)
        values["FLASK_DEBUG"] = "false"
    for key, value in values.items():
        line = f"{key}={value}"
        text, found = re.subn(rf"(?m)^{key}=.*$", lambda _: line, text)
        if not found:
            text += f"\n{line}\n"
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def statements(filename):
    with open(os.path.join(HERE, filename), encoding="utf-8") as fh:
        sql = "\n".join(l for l in fh.read().splitlines() if not l.lstrip().startswith("--"))
    return [s.strip() for s in sql.split(";") if s.strip()]


def prepare_database(conn):
    """Safe to run every time: creates only what is missing and never overwrites existing data."""
    name = medvault.get_db_config()["database"]
    cur = conn.cursor()
    cur.execute(f"CREATE DATABASE IF NOT EXISTS `{name}`")
    cur.execute(f"USE `{name}`")
    setup = statements("setup.sql")
    for s in setup:
        if s.upper().startswith("CREATE TABLE"):
            cur.execute(s)
    cur.execute("SELECT (SELECT COUNT(*) FROM departments) + (SELECT COUNT(*) FROM patients)")
    empty = cur.fetchone()[0] == 0

    for table, column, definition in [
        ("doctors", "license_number", "VARCHAR(50) UNIQUE"),
        ("doctors", "password", "VARCHAR(255) DEFAULT 'doctor123'"),
        ("patients", "email", "VARCHAR(100) UNIQUE"),
        ("patients", "password", "VARCHAR(255) DEFAULT 'patient123'"),
    ]:
        cur.execute("SELECT COUNT(*) FROM information_schema.columns "
                    "WHERE table_schema=%s AND table_name=%s AND column_name=%s", (name, table, column))
        if cur.fetchone()[0] == 0:
            cur.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    if empty:
        for s in setup:
            if s.upper().startswith("INSERT"):
                cur.execute(s)
        for s in statements("alter.sql"):
            if s.upper().startswith("UPDATE"):
                cur.execute(s)
        conn.commit()
        print("Sample data added.")
    cur.close()
    conn.close()


if __name__ == "__main__":
    prepare_database(connect_asking_password())
    port = int(os.environ.get("PORT", 5000))
    url = f"http://127.0.0.1:{port}"
    print(f"\nMedVault is running at {url}  (press Ctrl+C to stop)\n")
    if not os.environ.get("NO_BROWSER"):
        threading.Timer(1.5, webbrowser.open, [url]).start()
    medvault.app.run(host="127.0.0.1", port=port, debug=False)
