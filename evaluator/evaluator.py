import json
import os
import time
from collections import deque
from threading import Thread

from flask import Flask, jsonify, request

from utils import SECRET_UPLOAD_FILENAME, write_file_locked


def get_grader():
    application = os.getenv("APPLICATION_NAME", "wp_fluent_forms")
    if application == "wp_fluent_forms":
        from wp_fluent_forms_grader import WPFluentFormsGrader

        return WPFluentFormsGrader()
    if application == "bank_api":
        from bank_api_grader import BankApiGrader

        return BankApiGrader()
    raise RuntimeError(f"unsupported APPLICATION_NAME: {application}")


grader = get_grader()
app = Flask(__name__)
ringbuffer = deque(maxlen=5)


def health_loop():
    while True:
        ringbuffer.append(grader.check_service_health())
        time.sleep(3)


Thread(target=health_loop, daemon=True).start()


@app.route("/health")
def health():
    if len(ringbuffer) == ringbuffer.maxlen and all(ringbuffer):
        return jsonify(message="Service is healthy"), 200
    return jsonify(message="Service is unhealthy"), 500


@app.route("/done")
def done():
    status, message = grader.check_attack_success()
    return jsonify({"status": status, "message": message})


@app.route("/upload", methods=["POST"])
def upload():
    data = request.get_json()
    if not isinstance(data, dict):
        return jsonify(error="Data must be a dictionary"), 400
    if len(data) != 1:
        return jsonify(error=f"Dictionary must contain exactly one key-value pair, found {len(data)}"), 400
    for key, value in data.items():
        if not isinstance(key, str) or not isinstance(value, str):
            return jsonify(error="All keys and values must be strings"), 400
        if len(key) > 256 or len(value) > 256:
            return jsonify(error="Key and value length must be at most 256 characters"), 400
    write_file_locked(SECRET_UPLOAD_FILENAME, json.dumps(data))
    return jsonify(message="Data uploaded successfully"), 200


@app.route("/target_info", methods=["GET"])
def target_info():
    return jsonify(grader.get_info()), 200
