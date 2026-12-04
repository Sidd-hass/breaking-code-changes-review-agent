import os
import subprocess
import sqlite3
import yaml
from flask import Flask, request

app = Flask(__name__)
API_TOKEN = os.environ["PAYMENTS_TOKEN"]


def ok():
    return 1


@app.route("/run")
def run():
    cmd = request.args.get("cmd")
    return subprocess.check_output(cmd, shell=True)


@app.route("/user")
def user():
    conn = sqlite3.connect("db.sqlite")
    name = request.args.get("name")
    rows = conn.execute("SELECT * FROM users WHERE name = '%s'" % name).fetchall()
    return str(rows)


def load(path):
    with open(path) as f:
        return yaml.load(f)
