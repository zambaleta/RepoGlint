import os

bind = "0.0.0.0:8000"
workers = 1
threads = 4
timeout = 240
forwarded_allow_ips = ""
secure_scheme_headers = {}
accesslog = None
control_socket_disable = True


def on_starting(server):
    os.umask(0o077)


def post_worker_init(worker):
    worker.wsgi.extensions["repoglint_manager"].start()
