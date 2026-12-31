#!/usr/bin/python3

import os
import sys
import ssl
import importlib
import logging
import traceback
import json
import datetime

import tornado.ioloop
import tornado.web
import tornado.websocket
import tornado.log

log = logging.getLogger(__name__)
tornado.log.enable_pretty_logging()

# Tornado server settings
settings = {
    "static_path": os.path.join(os.path.dirname(__file__), "UI/"),
    "default_filename": "index.html",
    "cookie_secret": "__TODO:_GENERATE_YOUR_OWN_RANDOM_VALUE_HERE__",
    "login_url": "/login",
    "xsrf_cookies": False,
}

# Web server paths
paths = {}

# The TCP/IP Port number that the server will listen on
port = 8888

class FarPi(tornado.web.RequestHandler):
    def get(self):
        self.set_header("Access-Control-Allow-Origin", "*")
        self.write({"name": application.name, "url": "/", "status": "Idle",
                    "description": application.description})

class FarPiStateHandler(tornado.websocket.WebSocketHandler):
    """ Core of the FarPi system

    Handles and dispatches messages in-coming from the JS client, as well as the kicking off point for refreshing the
    state vector and broadcasting it to all listeners.

    """
    clients = []

    def open(self):
        """ Called when ever a new WebSocket connection is opened.

        Send a copy of the HAL state as soon as the connection opens.
        :return:
        """
        print("WebSocket opened to IP {}".format(self.request.remote_ip))
        FarPiStateHandler.clients.append(self)
        self.write_message(self.gather_state())

    def on_message(self, message):
        """ Called when a WebSocket message is received by the server.

        Messages from FarPi clients are assumed to be RPC calls into the HAL.
        This is the kick-off point for dispatching that call.
        :param message: WebSocket message contents
        :return:
        """
        global application

        if len(message) > 0:
            try:
                self.dispatch(message)
            except Exception as e:
                # TODO: Need to handle errors better than this
                print(f"Exception:{e}; From: {message}")

                if isinstance(application.hal, list):
                    for hal in application.hal:
                        if hasattr(hal, "error"):
                            hal.error = f"An Error Occurred - {e}"
                else:
                    application.hal.error = f"An Error Occurred - {e}"
                self.broadcast_state()

    def on_close(self):
        """ Close a WebSocket connection. Removes the instance from the client list so updates
        are no longer sent.

        :return:
        """
        print("WebSocket closed")
        FarPiStateHandler.clients.remove(self)

    def check_origin(self, origin):
        """ Note that this is probably a security risk - this over-ride allows any origin URL
        """
        return True

    def dispatch(self, message):
        """ Dispatch a FarPi RPC call into the HAL.

        Message is assumed to be a JSON encoded object with two elements: "action",
        and "parameters".
        "Action" is a string matching a HAL component method.
        "Parameters" is a dictionary that gets passed on as keyword arguments to the HAL
        component action method

        :param message: JSON
        :return: Nothing, but an immediate state update broadcast is sent upon completion
        """
        parsed_msg = json.loads(message)
        print(f"Parsed message: {parsed_msg}")

        if "action" in parsed_msg.keys():
            method_name = parsed_msg["action"]
            method_parameters = parsed_msg["parameters"] if "parameters" in parsed_msg.keys() else {}
            if isinstance(application.hal, list):
                [hal.action(method_name, **method_parameters) for hal in application.hal]
            else:
                application.hal.action(method_name, **method_parameters)
            self.broadcast_state()

    @classmethod
    def refresh(cls):
        """ Refresh the current state of the HAL and send an update to all clients
        :return: Nothing
        """
        if isinstance(application.hal, list):
            [hal.refresh() for hal in application.hal]
        else:
            application.hal.refresh()
        cls.broadcast_state()

    @classmethod
    def broadcast_state(cls):
        """ Send a serialised copy of the HAL to all currently open websockets

        :return: Nothing
        """
        data = cls.gather_state()

        # print(data)

        for client in cls.clients:
            client.write_message(data)

    @classmethod
    def gather_state(cls):
        """ Build a serialised copy of all the HALs in the application

        :return: Nothing
        """
        if isinstance(application.hal, list):
            data = ""
            # If we have multiple HALs, combine their JSON state. Doesn't handle duplicates.
            data_parts = [hal.serialise() for hal in application.hal]
            for part in data_parts:
                data = data + part[1:-1] + ","
            data = "{" + data[:-1] + "}"
        else:
            data = application.hal.serialise()
        data = '{"application":"' + application.name + '",' + data[1:]
        return data


class HTTPStateHandler(tornado.web.RequestHandler):
    """ HTTP Alternative State Handler

    If for whatever reason the application doesn't want to use websockets, then we can use HTTP instead.
    Clients will need to poll the server for state updates, there is no push functionality. Far less efficient and
    responsive, but designed for compatibility with FarPico server running on resource constrained microcontrollers.

    """
    def get(self):
        # Just send the current state as JSON
        self.write(application.hal.serialise())

    def post(self):

        """ Dispatch a FarPi RPC call into the HAL.

        Message is assumed to be a JSON encoded object with two elements: "action",
        and "parameters".
        "Action" is a string matching a HAL component method.
        "Parameters" is a dictionary that gets passed on as keyword arguments to the HAL
        component action method

        :return: Nothing, but an immediate state update broadcast is sent upon completion
        """
        parsed_msg = json.loads(self.request.body)
        print(f"Parsed message: {parsed_msg}")

        if "action" in parsed_msg.keys():
            method_name = parsed_msg["action"]
            method_parameters = parsed_msg["parameters"] if "parameters" in parsed_msg.keys() else {}
            application.hal.action(method_name, **method_parameters)
            self.write(application.hal.serialise())


class StaticFileHandlerNoCache(tornado.web.StaticFileHandler):

    def set_extra_headers(self, path):
        # Disable cache
        self.set_header('Cache-Control', 'no-store, no-cache, must-revalidate, max-age=0')

    def should_return_304(self):
        # Never return 304, always send the current version of the file. Don't want it cached
        # print("Checking return 304")
        self.modified = None
        return False

    def check_etag_header(self):
        # Disable etag headers to avoid caching
        # print("Checking etag headers...")
        return False

    def set_etag_header(self):
        pass


def ssl_config(cert, key):
    ssl_ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    ssl_ctx.load_cert_chain(certfile=cert, keyfile=key)
    return ssl_ctx


if __name__ == "__main__":
    # TODO: Need to implement proper logging
    print("-------------------")
    print(" FarPi Server v0.1")
    print("-------------------")
    time = datetime.datetime.now()
    print("Starting at", time.isoformat())

    if len(sys.argv) != 2:
        print("No application specified!")
        exit()

    # The name of the application package is passed on the command line.
    # This gets imported and must define various attributes (see base_app.py)
    app_name = sys.argv[1].split(".")[0] if "." in sys.argv[1] else sys.argv[1]

    print("Loading Application {}".format(app_name))
    try:
        application = importlib.import_module(f"apps.{app_name}")

    except Exception:
        print("Error loading {}!".format(app_name))
        traceback.print_exc()
        exit()

    ssl_ctx = None
    if hasattr(application, "certificate") and hasattr(application, "key"):
        print("Using TLS")
        ssl_ctx = ssl_config(application.certificate, application.key)
        settings["ssl_options"] = ssl_ctx

    # If the application has the http flag set, then set up the HTTP based state handler, otherwise use websockets
    if hasattr(application, "http") and application.http is True:
        print("Using HTTP state handler")
        urls = [(r"/farpi", HTTPStateHandler)]
    else:
        print("Using websocket state handler")
        urls = [(r"/farpi", FarPiStateHandler)]

    urls += [(r"/farpi-server", FarPi)]

    if hasattr(application, "ui"):
        print("UI Enabled, setting up URLS...")
        urls += [
            (r"/core/(.*)", tornado.web.StaticFileHandler,
             dict(path=settings['static_path'] + 'core/')), # default_filename='streams/webrtc/index.html'
            (r"/HUD/(.*)", tornado.web.StaticFileHandler,
             dict(path=settings['static_path'] + 'HUD/')), # default_filename='streams/webrtc/index.html')),
            (r"/css/(.*)", tornado.web.StaticFileHandler,
             dict(path=settings['static_path'] + application.ui + '/css/')), # default_filename='streams/webrtc/index.html')
            (r"/js/(.*)", tornado.web.StaticFileHandler,
             dict(path=settings['static_path'] + application.ui + '/js/')),
        ]

    urls += [(r"/(.*)", tornado.web.StaticFileHandler,
              dict(path=settings['static_path'] + application.ui,
                   default_filename='index.html'))]

    # Create the Tornado application, start it listening on the configured port
    app = tornado.web.Application(urls, **settings)
    if hasattr(application, "port"):
        port = application.port

    if ssl_ctx is not None:
        app.listen(port, ssl_options=ssl_ctx)
    else:
        app.listen(port)

    # Create a periodic callback for refreshing the HAL and broadcasting it to all connected clients
    periodic = tornado.ioloop.PeriodicCallback(FarPiStateHandler.refresh, application.refresh_ms)
    periodic.start()
    print("Server starting on port {}...".format(port))

    try:
        # Kick off the Tornado processing loop
        tornado.ioloop.IOLoop.current().start()
    except KeyboardInterrupt:
        if isinstance(application.hal, list):
            [hal.clean_up() for hal in application.hal]
        else:
            application.hal.clean_up()
