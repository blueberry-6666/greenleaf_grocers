"""GreenLeaf Grocers - inventory, billing and sales reporting (Flask + SQLite)."""
import os
import secrets
from datetime import date
from flask import Flask, abort, render_template, request, session
from database import close_db, init_db

BASE = os.path.dirname(os.path.abspath(__file__))


def create_app(config=None):
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=os.environ.get("SECRET_KEY", "dev-change-me"),
        DATABASE=os.environ.get("DATABASE", os.path.join(BASE, "greenleaf.db")),
        CSRF_ENABLED=True,
        MAX_CONTENT_LENGTH=2 * 1024 * 1024,
    )
    app.config.update(config or {})
    init_db(app.config["DATABASE"])   # creates tables if missing; upgrades older databases
    app.teardown_appcontext(close_db)

    from routes import bp
    app.register_blueprint(bp)

    @app.before_request
    def csrf_protect():
        if app.config["CSRF_ENABLED"] and request.method == "POST":
            if not session.get("_csrf") or request.form.get("csrf_token") != session["_csrf"]:
                abort(400)

    @app.context_processor
    def inject():
        def csrf_token():
            session.setdefault("_csrf", secrets.token_hex(16))
            return session["_csrf"]
        return {"csrf_token": csrf_token, "today": date.today().isoformat()}

    for code, msg in ((400, "The request was invalid or your session expired. Please go back and try again."),
                      (404, "That page could not be found."),
                      (413, "That file is too large (max 2 MB)."),
                      (500, "Something went wrong on our side. Please try again.")):
        app.register_error_handler(code, lambda e, c=code, m=msg: (render_template("error.html", code=c, message=m), c))
    return app


if __name__ == "__main__":
    create_app().run(debug=True)
